from __future__ import annotations

import itertools

from app.solver import cpsat, precheck
from app.solver.groups import RowDemand, propose
from app.solver.model import (
    EVENING,
    SLOTS,
    ClassRow,
    Placement,
    Problem,
    Room,
    Session,
    Weights,
    slot,
    slot_hour,
)
from app.solver.scoring import score
from app.solver.validate import check


def _room(code: str, cap: int = 100, building: str = "STB", kind: str = "lecture_hall", **kw) -> Room:
    return Room(id=code, code=code, building=building, capacity=cap, room_type=kind, **kw)


def _session(
    key: str,
    rows: tuple[str, ...],
    length: int = 2,
    students: int = 50,
    dept: int = 1,
    offering: str | None = None,
    group: str | None = None,
    index: int = 0,
    **kw,
) -> Session:
    return Session(
        key=key,
        offering_id=offering or key,
        group_id=group or key,
        index=index,
        label=key,
        department_id=dept,
        class_row_ids=rows,
        students=students,
        length=length,
        room_type=kw.pop("room_type", "lecture_hall"),
        **kw,
    )


def _problem(sessions, rooms=None, rows=("R1", "R2"), capacity=None, weights=None) -> Problem:
    return Problem(
        rooms=rooms or [_room("STB 1"), _room("STB 2")],
        class_rows=[ClassRow(id=r, label=r) for r in rows],
        sessions=sessions,
        department_capacity=capacity or {1: 10, 2: 10},
        weights=weights or Weights(),
    )


def test_feasible_small_timetable_has_no_hard_violations():
    sessions = [_session(f"U{i}", ("R1",) if i % 2 else ("R2",)) for i in range(8)]
    sessions.append(_session("SHARED", ("R1", "R2")))
    problem = _problem(sessions)
    result = cpsat.solve(problem, time_limit_s=20, workers=4)
    assert result.status in ("OPTIMAL", "FEASIBLE"), result.failure
    assert check(problem, result.placements) == []
    assert len(result.placements) == 9


def test_class_row_never_double_booked_and_rooms_respected():
    # 30 two-hour sessions for one row = all 60 hours: forces a dense, exact packing.
    sessions = [_session(f"U{i}", ("R1",)) for i in range(30)]
    problem = _problem(
        sessions, rooms=[_room("A")], rows=("R1",), weights=Weights(gaps=0, same_day=0, long_day=0, edge_hours=0)
    )
    result = cpsat.solve(problem, time_limit_s=30, workers=4)
    assert result.status in ("OPTIMAL", "FEASIBLE"), result.failure
    assert check(problem, result.placements) == []


def test_teaching_ignores_room_capacity_but_keeps_room_type():
    sessions = [
        _session("BIG", ("R1",), students=300),
        _session("LAB", ("R2",), students=20, room_type="lab"),
    ]
    rooms = [_room("HALL", 10), _room("LAB 1", 30, kind="lab")]
    problem = _problem(sessions, rooms=rooms)
    result = cpsat.solve(problem, time_limit_s=10, workers=2)
    assert result.placements["BIG"].room_id == "HALL"
    assert result.placements["LAB"].room_id == "LAB 1"


def test_units_shared_by_more_class_rows_prefer_larger_rooms():
    shared = _session("SHARED", ("R1", "R2", "R3"), audience_count=3)
    single = _session("SINGLE", ("R4",))
    rooms = [_room("SMALL", 50), _room("LARGE", 500)]
    result = cpsat.solve(_problem([shared, single], rooms=rooms, rows=("R1", "R2", "R3", "R4")), time_limit_s=10)
    assert result.placements["SHARED"].room_id == "LARGE"


def test_split_row_groups_rotate_through_one_lab():
    # One class row split into four lab groups of one unit, and a single lab:
    # the groups take turns, and the row's lecture keeps clear of all of them.
    labs = [_session(f"LAB-{g}", ("R1",), offering="SMED100", group=g, students=30, room_type="lab") for g in "ABCD"]
    lecture = _session("MATH", ("R1",))
    problem = _problem([*labs, lecture], rooms=[_room("STB 1"), _room("LAB 1", 40, kind="lab")])
    result = cpsat.solve(problem, time_limit_s=10, workers=2)
    assert result.status in ("OPTIMAL", "FEASIBLE"), result.failure
    assert check(problem, result.placements) == []
    lab_hours = {
        t for g in "ABCD" for t in range(result.placements[f"LAB-{g}"].start, result.placements[f"LAB-{g}"].start + 2)
    }
    math = result.placements["MATH"].start
    assert not lab_hours & {math, math + 1}


def test_split_row_groups_may_share_an_hour():
    a = _session("COSC103-A", ("R1",), offering="COSC103", group="A", students=80)
    b = _session("COSC103-B", ("R1",), offering="COSC103", group="B", students=80)
    problem = _problem([a, b])
    together = {"COSC103-A": Placement(slot(1, 10), "STB 1"), "COSC103-B": Placement(slot(1, 10), "STB 2")}
    assert check(problem, together) == []
    same_group = _problem([a, _session("COSC103-A2", ("R1",), offering="COSC103", group="A", index=1)])
    clash = {"COSC103-A": Placement(slot(1, 10), "STB 1"), "COSC103-A2": Placement(slot(1, 10), "STB 2")}
    assert {v.rule for v in check(same_group, clash)} == {"H2"}


def test_a_rows_choose_one_electives_may_share_its_only_free_hours():
    # R1 has two free hours in the week and two electives of one "choose one" list (each student
    # takes one): they meet together then. Without the list they couldn't both be placed.
    free = {slot(1, 10), slot(1, 11)}
    rows = [ClassRow(id="R1", label="R1", unavailable=frozenset(t for t in range(SLOTS) if t not in free))]
    listed = (("R1", "BED-Y3S2|PHYS|1"),)
    electives = [_session(code, ("R1",), offering=code, electives=listed) for code in ("PHYS372", "PHYS362")]
    problem = Problem(
        rooms=[_room("STB 1"), _room("STB 2")],
        class_rows=rows,
        sessions=electives,
        department_capacity={1: 10},
        weights=Weights(),
    )
    assert [f for f in precheck.run(problem) if f.rule == "H2"] == []
    result = cpsat.solve(problem, time_limit_s=10, workers=2)
    assert result.status in ("OPTIMAL", "FEASIBLE"), result.failure
    assert {p.start for p in result.placements.values()} == {slot(1, 10)}
    assert check(problem, result.placements) == []

    plain = [_session(code, ("R1",), offering=code) for code in ("PHYS372", "PHYS362")]
    without = Problem(
        rooms=problem.rooms, class_rows=rows, sessions=plain, department_capacity={1: 10}, weights=Weights()
    )
    assert {f.rule for f in precheck.run(without)} == {"H2"}


def test_a_rows_other_classes_keep_clear_of_its_electives():
    listed = (("R1", "L1"),)
    a = _session("PHYS372", ("R1",), offering="PHYS372", electives=listed)
    b = _session("PHYS362", ("R1",), offering="PHYS362", electives=listed)
    core = _session("EDCI321", ("R1",))
    problem = _problem([a, b, core])
    at = slot(2, 8)
    together = {"PHYS372": Placement(at, "STB 1"), "PHYS362": Placement(at, "STB 2")}
    assert check(_problem([a, b]), together) == []
    clash = {**together, "EDCI321": Placement(at, "STB 1"), "PHYS362": Placement(slot(3, 8), "STB 2")}
    assert {v.rule for v in check(problem, clash)} >= {"H2"}
    # Another row taking one of them as a plain unit still keeps it clear of its own classes.
    other = _session("PHYS362", ("R1", "R2"), offering="PHYS362", electives=listed)
    r2_core = _session("PHYS326", ("R2",))
    both = {"PHYS362": Placement(at, "STB 1"), "PHYS326": Placement(at, "STB 2")}
    assert {v.rule for v in check(_problem([other, r2_core]), both)} == {"H2"}


def test_department_capacity_limits_parallel_classes():
    sessions = [_session(f"U{i}", (f"R{i}",), dept=1) for i in range(3)]
    problem = _problem(sessions, rooms=[_room(f"X{i}") for i in range(3)], rows=("R0", "R1", "R2"), capacity={1: 1})
    result = cpsat.solve(problem, time_limit_s=10, workers=2)
    starts = sorted(p.start for p in result.placements.values())
    assert all(b - a >= 2 or (b // 12 != a // 12) for a, b in itertools.pairwise(starts))
    assert check(problem, result.placements) == []


def test_pinned_session_stays_put():
    pin = Placement(start=slot(2, 10), room_id="STB 2")
    sessions = [_session("PINNED", ("R1",), pinned=pin), _session("OTHER", ("R1",))]
    result = cpsat.solve(_problem(sessions), time_limit_s=10, workers=2)
    assert result.placements["PINNED"] == pin


def test_unavailable_hours_are_avoided():
    blocked = frozenset(t for t in range(SLOTS) if slot_hour(t) < 17)  # only 17:00-19:00 free
    rows = [ClassRow(id="R1", label="R1", unavailable=blocked)]
    problem = Problem(
        rooms=[_room("A")], class_rows=rows, sessions=[_session("U", ("R1",))], department_capacity={1: 5}
    )
    result = cpsat.solve(problem, time_limit_s=10, workers=2)
    assert slot_hour(result.placements["U"].start) == 17


def test_soft_constraints_prefer_mid_day_and_spread():
    a = _session("G#1", ("R1",), offering="G", group="G", index=0)
    b = _session("G#2", ("R1",), offering="G", group="G", index=1)
    result = cpsat.solve(_problem([a, b]), time_limit_s=10, workers=2)
    pa, pb = result.placements["G#1"], result.placements["G#2"]
    assert pa.start // 12 != pb.start // 12  # S2 different days
    assert slot_hour(pa.start) >= 8 and slot_hour(pa.start) + 2 <= 17  # S4 avoids 07:00 and late
    assert result.soft_scores["edge_hours"] == 0


def test_repair_keeps_sessions_and_lecturers_clear():
    prev_a = Placement(start=slot(0, 10), room_id="STB 1")
    prev_b = Placement(start=slot(1, 10), room_id="STB 1")
    a = _session("A", ("R1",), previous=prev_a, lecturer_id="L1")
    b = _session("B", ("R2",), previous=prev_b, lecturer_id="L1")
    c = _session("C", ("R2",), pinned=Placement(start=slot(1, 10), room_id="STB 2"))  # takes B's slot for R2
    problem = _problem([a, b, c])
    result = cpsat.solve(problem, time_limit_s=10, workers=2)
    assert result.placements["A"] == prev_a  # unaffected, kept (S8)
    assert result.placements["B"] != prev_b  # had to move
    assert check(problem, result.placements) == []  # and lecturer L1 isn't double-booked (H13)
    assert result.soft_scores["moved"] == 1


def test_precheck_names_the_overloaded_class_row():
    sessions = [_session(f"U{i}", ("R1",), length=3) for i in range(21)]  # 63 h > 60
    result = cpsat.solve(_problem(sessions, rows=("R1",)), time_limit_s=5, workers=1)
    assert result.status == "INFEASIBLE"
    assert result.failure["stage"] == "precheck"
    assert any(r["rule"] == "H2" and r["entity"] == "R1" for r in result.failure["reasons"])


def test_precheck_does_not_reject_enrollment_larger_than_every_room():
    problem = _problem([_session("HUGE", ("R1",), students=900)], rooms=[_room("SMALL", 10)])
    result = cpsat.solve(problem, time_limit_s=5, workers=1)
    assert result.status in ("OPTIMAL", "FEASIBLE"), result.failure
    assert result.placements["HUGE"].room_id == "SMALL"


def test_precheck_counts_day_classes_against_the_day_hours_only():
    # One room: 60 day hours, 79 in the whole week (evenings from 17:00 and Saturday). 63 hours of
    # day classes fit the week but not the day, which is the only part of it they may use.
    sessions = [_session(f"D{i}", (f"R{i % 3}",), length=3) for i in range(21)]
    problem = _problem(sessions, rooms=[_room("ONLY", 100)], rows=("R0", "R1", "R2"))
    findings = [f for f in precheck.run(problem) if f.rule == "H1"]
    assert findings and "in the weekday teaching hours (07:00-19:00)" in findings[0].message
    assert "need 63" in findings[0].message and "offer 60" in findings[0].message


def test_precheck_lets_day_classes_fit_when_evening_classes_use_the_evening():
    sessions = [_session(f"D{i}", (f"R{i % 3}",), length=3) for i in range(20)]  # 60 day hours
    sessions += [_session(f"E{i}", ("R3",), length=3, schedule=EVENING) for i in range(6)]  # 18 of the 19 left
    problem = _problem(sessions, rooms=[_room("ONLY", 100)], rows=("R0", "R1", "R2", "R3"))
    assert [f for f in precheck.run(problem) if f.rule == "H1"] == []


def test_solver_infeasibility_is_explained():
    # Two class rows need 63 hours of a room that has 60.
    rooms = [_room("ONLY", 100)]
    sessions = [_session(f"A{i}", ("R1",), length=3) for i in range(10)]
    sessions += [_session(f"B{i}", ("R2",), length=3) for i in range(11)]
    problem = _problem(sessions, rooms=rooms)
    findings = precheck.run(problem)
    assert any(f.rule == "H1" for f in findings)  # caught early, by the room-hours count
    result = cpsat.solve(problem, time_limit_s=10, workers=2)
    assert result.status == "INFEASIBLE"


def test_core_explanation_from_assumptions():
    # Pre-checks pass (enough hours overall), but the pins make R1 impossible.
    pins = [Placement(start=slot(0, 8), room_id="STB 1"), Placement(start=slot(0, 9), room_id="STB 2")]
    sessions = [_session("P1", ("R1",), pinned=pins[0]), _session("P2", ("R1",), pinned=pins[1])]
    result = cpsat.solve(_problem(sessions), time_limit_s=10, workers=2)
    assert result.status == "INFEASIBLE"
    assert result.failure["stage"] == "time"
    assert any(r["rule"] == "H2" and r["entity"] == "R1" for r in result.failure["reasons"])


def test_validator_catches_each_rule():
    rooms = [_room("A", 30), _room("LAB", 30, kind="lab")]
    sessions = [
        _session("X", ("R1",), students=50),
        _session("W", ("R3",)),
        _session("Y", ("R1",), lecturer_id="L"),
        _session("Z", ("R2",), lecturer_id="L", room_type="lab"),
    ]
    problem = _problem(sessions, rooms=rooms, capacity={1: 1})
    placements = {
        "X": Placement(slot(0, 8), "A"),
        "W": Placement(slot(0, 8), "LAB"),
        "Y": Placement(slot(0, 8), "A"),
        "Z": Placement(slot(0, 8), "A"),
    }
    rules = {v.rule for v in check(problem, placements)}
    assert {"H1", "H2", "H4", "H9", "H13"} <= rules
    assert {v.rule for v in check(problem, {})} == {"H5"}
    # 21:00-23:00 runs past the day's last hour; 18:00-20:00 is a real hour, but not a regular class's.
    assert "H6" in {v.rule for v in check(problem, {**placements, "X": Placement(slot(0, 21), "A")})}
    assert "H7" in {v.rule for v in check(problem, {**placements, "X": Placement(slot(0, 18), "A")})}


def test_scoring_counts_gaps_and_edges():
    sessions = [_session("A", ("R1",), length=1), _session("B", ("R1",), length=1)]
    problem = _problem(sessions)
    placements = {"A": Placement(slot(0, 7), "STB 1"), "B": Placement(slot(0, 9), "STB 1")}
    scores = score(problem, placements)
    assert scores["gaps"] == 1
    assert scores["early_starts"] == 1
    assert scores["edge_hours"] == 1


def test_group_proposal():
    rows = [RowDemand("a", "BED Y1S1", 300), RowDemand("b", "BSC Y1S1", 90), RowDemand("c", "BA Y1S1", 60)]
    groups = propose(rows)
    assert len(groups) == 1
    assert groups[0].label == ""
    assert groups[0].students == 450
    assert {row_id for row_id, _ in groups[0].members} == {"a", "b", "c"}


def test_rooms_that_cant_be_given_are_retried_with_rooms_kept_free(monkeypatch):
    """Classes of several hours must keep one room throughout: when the first times found can't all be
    given rooms, the times are found again keeping some of each room type free every hour."""
    sessions = [_session(f"S{i}", length=3, rows=(f"R{i}",)) for i in range(6)]
    problem = _problem(sessions, rooms=[_room("H1"), _room("H2"), _room("H3")], rows=tuple(f"R{i}" for i in range(6)))
    slacks: list[float] = []
    real_times, real_rooms = cpsat.solve_times, cpsat.solve_rooms

    def times(*args, **kwargs):
        slacks.append(args[6] if len(args) > 6 else kwargs.get("room_slack", 0.0))
        return real_times(*args, **kwargs)

    def rooms(problem, starts, *args, **kwargs):
        # The first attempt's times "can't" be given rooms.
        return ("INFEASIBLE", {}) if len(slacks) == 1 else real_rooms(problem, starts, *args, **kwargs)

    monkeypatch.setattr(cpsat, "solve_times", times)
    monkeypatch.setattr(cpsat, "solve_rooms", rooms)
    monkeypatch.setattr(cpsat, "greedy_rooms", lambda problem, starts: None)
    solution = cpsat.solve(problem, time_limit_s=20, workers=1)
    assert solution.placements and not check(problem, solution.placements)
    assert slacks == [0.0, 0.1]


def test_a_failed_room_stage_names_the_class_the_room_type_and_the_time():
    sessions = [
        _session("A", ("R1",), length=3, students=40, room_type="lab"),
        _session("B", ("R2",), length=3, students=30, room_type="lab"),
    ]
    problem = _problem(sessions, rooms=[_room("LAB 1", cap=60, kind="lab")])
    stuck = cpsat.unroomable(problem, {"A": 0, "B": 1})
    assert [r["message"] for r in stuck] == ["No lab free for B on MON 08:00-11:00 for all its hours."]


def test_a_big_term_solved_in_parts_keeps_every_hard_rule():
    # 12 class rows of 4 sessions each, some shared by two rows, one lecturer across rows; parts of 10.
    sessions = []
    for r in range(12):
        for i in range(4):
            sessions.append(
                _session(
                    f"R{r}-{i}",
                    (f"R{r}",),
                    length=2,
                    students=40 + 10 * r,
                    lecturer_id="L1" if i == 0 and r < 6 else None,
                )
            )
    sessions += [_session(f"SH{r}", (f"R{r}", f"R{r + 1}"), length=2, students=90) for r in range(0, 12, 2)]
    rooms = [_room("A", 100), _room("B", 150), _room("D", 150), _room("E", 100), _room("C", 60)]
    problem = _problem(sessions, rooms=rooms, rows=tuple(f"R{r}" for r in range(12)), capacity={1: 50})
    result = cpsat.solve(problem, time_limit_s=60, workers=2, part_size=10)
    assert result.status in ("OPTIMAL", "FEASIBLE"), result.failure
    assert len(result.placements) == len(sessions)
    assert check(problem, result.placements) == []


def test_parts_keep_a_class_rows_sessions_together_and_put_the_broadest_first():
    sessions = [_session(f"S{r}-{i}", (f"R{r}",), students=30 + r) for r in range(6) for i in range(3)]
    sessions.append(_session("BROAD", ("R2",), audience_count=5))
    units = cpsat.build_units(_problem(sessions, rows=tuple(f"R{r}" for r in range(6))))
    parts = cpsat.plan_parts(units, 6)
    assert sum(len(p) for p in parts) == len(units)
    assert parts[0][0].label == "BROAD"
    for part in parts:
        rows = {r for u in part for r in u.row_ids}
        assert len(rows) <= 2  # whole rows, not scattered sessions


def test_a_part_that_cannot_be_placed_is_named():
    # Counts pass, but one lecturer is pinned to two classes at the same hour.
    at = Placement(start=slot(1, 9), room_id="A")
    sessions = [
        _session("P1", ("R1",), lecturer_id="L", pinned=at),
        _session("P2", ("R2",), lecturer_id="L", pinned=Placement(start=slot(1, 9), room_id="B")),
    ]
    sessions += [_session(f"F{i}", (f"R{3 + i % 4}",)) for i in range(16)]
    rooms = [_room("A", 100), _room("B", 100), _room("C", 100)]
    problem = _problem(sessions, rooms=rooms, rows=tuple(f"R{r}" for r in range(1, 7)))
    assert precheck.run(problem) == []
    result = cpsat.solve(problem, time_limit_s=30, workers=1, part_size=4)
    assert not result.placements
    assert result.failure is not None and result.failure["stage"] == "time"
    assert "couldn't be placed" in result.failure["reasons"][0]["message"]
