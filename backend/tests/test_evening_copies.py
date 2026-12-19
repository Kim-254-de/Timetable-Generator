"""
Two copies of the teaching timetable from one run (user's rules, 2026-12-19): postgraduate classes
(unit number 500 and up), classes a department marked evening, and units shared with postgraduate
classes go on weekday evenings and Saturday; every other class Monday-Friday in the day's hours.
The Director sets the hours; one publish sends both; each copy is viewed and downloaded alone.
"""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from typing import Any

import pytest

from app.services.problem import is_postgraduate_unit
from app.solver import cpsat
from app.solver.model import (
    DAYS,
    EVENING,
    REGULAR,
    SATURDAYS,
    WEEKNIGHTS,
    ClassRow,
    Hours,
    Problem,
    Room,
    Session,
    covered,
    slot,
    slot_day,
    slot_hour,
)
from app.solver.validate import check
from tests.conftest import sign_in
from tests.fake_teaching import FakeTeaching, course, group, unit
from tests.test_department_import import new_term, ok


@pytest.mark.parametrize(
    ("code", "postgraduate"),
    [
        ("MBAD 861", True),
        ("EDUC 501", True),
        ("EDUC 5101", True),
        ("COSC 103", False),
        ("COSC 499", False),
        ("DIIT 0275", False),
        ("ENGL 103A", False),
        ("GS 12", False),
    ],
)
def test_postgraduate_units_are_numbered_500_and_up(code: str, postgraduate: bool) -> None:
    assert is_postgraduate_unit(code) is postgraduate


def test_each_schedule_has_its_own_hours() -> None:
    hours = Hours(day=(7, 19), evening=(17, 21), saturday=(8, 17))
    regular, evening = hours.window(REGULAR), hours.window(EVENING)
    assert len(regular) == 5 * 12
    assert all(slot_day(t) < 5 and 7 <= slot_hour(t) < 19 for t in regular)
    assert len(evening) == 5 * 4 + 9
    assert slot(5, 8) in evening and slot(5, 17) not in evening and slot(0, 16) not in evening
    assert hours.days(REGULAR) == DAYS[:5] and hours.days(EVENING) == DAYS
    assert hours.span(EVENING) == (8, 21)


def _session(key: str, row: str, schedule: str, lecturer: str | None = None) -> Session:
    return Session(
        key=key,
        offering_id=key,
        group_id=key,
        index=0,
        label=key,
        department_id=1,
        class_row_ids=(row,),
        students=30,
        length=3,
        room_type="lecture_hall",
        lecturer_id=lecturer,
        schedule=schedule,
    )


def test_the_solver_keeps_each_class_to_its_schedule() -> None:
    hours = Hours(day=(8, 17), evening=(18, 21), saturday=(9, 15))
    # One lecturer with day and evening classes; the evening row has more classes than evenings,
    # so some must go on Saturday.
    sessions = [_session(f"D{i}", "UG", REGULAR, "L1") for i in range(4)]
    sessions += [_session(f"E{i}", "PG", EVENING, "L1") for i in range(7)]
    problem = Problem(
        rooms=[Room("A", "A", "A", 100, "lecture_hall")],
        class_rows=[ClassRow("UG", "UG"), ClassRow("PG", "PG")],
        sessions=sessions,
        department_capacity={},
        hours=hours,
    )
    result = cpsat.solve(problem, time_limit_s=20, workers=2)
    assert result.status in ("OPTIMAL", "FEASIBLE"), result.failure
    assert check(problem, result.placements) == []
    for s in sessions:
        hours_used = set(covered(result.placements[s.key].start, s.length))
        assert hours_used <= problem.window(s.schedule), s.key
    assert any(slot_day(result.placements[f"E{i}"].start) == 5 for i in range(7))
    assert all(slot_day(result.placements[f"D{i}"].start) < 5 for i in range(4))


def test_an_evening_row_with_no_room_in_its_hours_is_named() -> None:
    hours = Hours(evening=(18, 21), saturday=(9, 12))
    problem = Problem(
        rooms=[Room("A", "A", "A", 100, "lecture_hall")],
        class_rows=[ClassRow("PG", "PG")],
        sessions=[_session(f"E{i}", "PG", EVENING) for i in range(7)],  # 21 h; evenings + Saturday give 18
        department_capacity={},
        hours=hours,
    )
    result = cpsat.solve(problem, time_limit_s=5, workers=1)
    assert result.status == "INFEASIBLE"
    assert any("needs 21 teaching hours; it has 18" in r["message"] for r in result.failure["reasons"])


def _departments(teaching: FakeTeaching) -> None:
    """
    Computer Science: BSC.CS (regular), MSC.CS (postgraduate: takes COSC 801), and COSC 110 taught
    to both (a mixed unit). Business: MBA (MBAD 861), BCOM marked evening by the department, and
    BBM marked weekend.
    One lecturer teaches day and evening classes.
    """
    bcom = {**course("c-bcom", "DBUS", "BCOM", 40), "mode": "evening"}
    teaching.courses = [
        course("c-bsc", "DCOMP", "BSC.CS", 100),
        course("c-msc", "DCOMP", "MSC.CS", 15),
        course("c-mba", "DBUS", "MBA", 20),
        bcom,
        {**course("c-bbm", "DBUS", "BBM", 30), "mode": "weekend"},
    ]
    teaching.publish(
        "DCOMP",
        "Computer Science",
        [
            unit("u-103", "COSC 103", ["c-bsc"], [group("g-103", "", [("c-bsc", 100)], "STF/1")]),
            unit("u-801", "COSC 801", ["c-msc"], [group("g-801", "", [("c-msc", 15)], "STF/1")]),
            unit(
                "u-110",
                "COSC 110",
                ["c-bsc", "c-msc"],
                [group("g-110", "", [("c-bsc", 100), ("c-msc", 15)], "STF/2")],
            ),
        ],
    )
    teaching.publish(
        "DBUS",
        "Business",
        [
            unit("u-861", "MBAD 861", ["c-mba"], [group("g-861", "", [("c-mba", 20)], "STF/1")]),
            unit("u-101", "BCOM 101", ["c-bcom"], [group("g-101", "", [("c-bcom", 40)], "STF/3")]),
            unit("u-bbm", "BBM 110", ["c-bbm"], [group("g-bbm", "", [("c-bbm", 30)], "STF/4")]),
        ],
    )


def _codes(grid: dict[str, Any]) -> set[str]:
    return {c["unit_code"] for e in grid["entities"] for c in e["cells"]}


def _hour(text: str) -> int:
    return int(text[:2])


def test_one_run_makes_a_regular_and_an_evening_copy(client, teaching):
    sign_in(client)
    term_id = new_term(client)
    hours = {
        "day_start": 8,
        "day_end": 18,
        "evening_start": 17,
        "evening_end": 21,
        "saturday_start": 8,
        "saturday_end": 17,
    }
    term = ok(client.patch(f"/api/terms/{term_id}", json=hours))
    assert {k: term[k] for k in hours} == hours
    _departments(teaching)
    ok(client.post(f"/api/terms/{term_id}/departments/import"))
    modes = {r["label"]: r["mode"] for r in ok(client.get(f"/api/terms/{term_id}/class-rows"))}
    assert modes["BCOM Y1S1"] == "evening" and modes["BSC.CS Y1S1"] == "regular"

    run = ok(client.post("/api/runs", json={"term_id": term_id, "time_limit_s": 30}))
    assert run["status"] == "succeeded", run
    draft = run["draft_id"]

    regular = ok(client.get(f"/api/drafts/{draft}?view=row&copy=regular"))
    evening = ok(client.get(f"/api/drafts/{draft}?view=row&copy=evening"))
    everything = ok(client.get(f"/api/drafts/{draft}?view=row"))
    assert _codes(regular) == {"COSC 103"}
    assert _codes(evening) == {"COSC 801", "COSC 110", "MBAD 861", "BCOM 101", "BBM 110"}
    assert everything["copies"] == {"regular": 1, "evening": 5}
    # The department's mark holds: evening on weekday evenings, weekend on Saturday.
    days = {c["unit_code"]: c["day"] for e in evening["entities"] for c in e["cells"]}
    assert days["BCOM 101"] != "SAT"
    assert days["BBM 110"] == "SAT"
    assert everything["draft"]["violation_count"] == 0
    assert regular["days"] == ["MON", "TUE", "WED", "THU", "FRI"]
    assert (regular["first_hour"], regular["hours"]) == (8, 10)
    assert evening["days"] == ["MON", "TUE", "WED", "THU", "FRI", "SAT"]
    assert (evening["first_hour"], evening["hours"]) == (8, 13)
    for c in (c for e in regular["entities"] for c in e["cells"]):
        assert c["day"] != "SAT" and _hour(c["start_time"]) >= 8 and _hour(c["end_time"]) <= 18
    for c in (c for e in evening["entities"] for c in e["cells"]):
        if c["day"] == "SAT":
            assert _hour(c["start_time"]) >= 8 and _hour(c["end_time"]) <= 17
        else:
            assert _hour(c["start_time"]) >= 17 and _hour(c["end_time"]) <= 21
    # The mixed unit's undergraduates are in the evening copy for it, under their own row.
    bsc_evening = next(e for e in evening["entities"] if e["label"] == "BSC.CS Y1S1")
    assert [c["unit_code"] for c in bsc_evening["cells"]] == ["COSC 110"]

    # A regular class can't be moved to Saturday; an evening one can't go into the day.
    key_103 = regular["entities"][0]["cells"][0]["key"]
    moved = client.patch(f"/api/drafts/{draft}/sessions/{key_103}", json={"day": "SAT", "start_time": "09:00"})
    assert moved.status_code == 409
    assert "H7" in {v["rule"] for v in moved.json()["error"]["details"]["violations"]}
    key_861 = next(c["key"] for e in evening["entities"] for c in e["cells"] if c["unit_code"] == "MBAD 861")
    moved = client.patch(f"/api/drafts/{draft}/sessions/{key_861}", json={"day": "MON", "start_time": "10:00"})
    assert moved.status_code == 409

    # Each copy downloads on its own: the evening one has Saturday.
    from docx import Document

    word = client.get(f"/api/drafts/{draft}/export.docx?view=row&copy=evening")
    assert word.status_code == 200
    assert "-evening-row.docx" in word.headers["content-disposition"]
    document = Document(BytesIO(word.content))
    text = "\n".join(p.text for p in document.paragraphs)
    assert "POSTGRADUATE AND EVENING CLASSES" in text
    table = document.tables[1]
    assert len(table.columns) == 1 + 6 * 13
    assert any("Saturday" in c.text for c in table.rows[0].cells)
    excel = client.get(f"/api/drafts/{draft}/export.xlsx?view=room&copy=regular")
    assert excel.status_code == 200
    assert client.get(f"/api/drafts/{draft}?copy=weekend").status_code == 422

    # One publish sends both copies; the approved version still shows each apart.
    ok(client.post(f"/api/drafts/{draft}/publish", json={}))
    approved = ok(client.get(f"/api/drafts/{draft}?view=row&copy=evening"))
    assert approved["as_approved"] is True and _codes(approved) == _codes(evening)
    times = ok(
        client.get(f"/api/integrations/attendance/terms/{term_id}/times", headers={"X-API-Key": "test-attendance-key"})
    )
    assert len(times["classes"]) == 6


def test_the_director_sets_the_hours(client):
    sign_in(client)
    term_id = new_term(client)
    term = ok(client.get(f"/api/terms/{term_id}"))
    assert (term["day_start"], term["day_end"], term["evening_start"], term["evening_end"]) == (7, 19, 17, 21)
    assert (term["saturday_start"], term["saturday_end"]) == (8, 17)
    bad = client.patch(f"/api/terms/{term_id}", json={"saturday_start": 17, "saturday_end": 9})
    assert bad.status_code == 422
    assert "Saturday hours must start before they end" in bad.json()["error"]["message"]
    assert client.patch(f"/api/terms/{term_id}", json={"evening_end": 23}).status_code == 422
    term = ok(client.patch(f"/api/terms/{term_id}", json={"saturday_end": 18, "evening_end": 22}))
    assert (term["saturday_end"], term["evening_end"]) == (18, 22)


def test_a_department_mark_keeps_its_part_of_the_evening_copy() -> None:
    """Evening-marked classes keep to weekday evenings, weekend-marked ones to Saturday, both in one solve."""
    sessions = [_session(f"W{i}", "WEEKEND", EVENING) for i in range(2)]
    sessions = [Session(**{**s.__dict__, "part": SATURDAYS}) for s in sessions]
    sessions += [Session(**{**_session(f"N{i}", "NIGHT", EVENING).__dict__, "part": WEEKNIGHTS}) for i in range(3)]
    problem = Problem(
        rooms=[Room("A", "A", "A", 100, "lecture_hall")],
        class_rows=[ClassRow("WEEKEND", "WEEKEND"), ClassRow("NIGHT", "NIGHT")],
        sessions=sessions,
        department_capacity={},
    )
    result = cpsat.solve(problem, time_limit_s=20, workers=2)
    assert check(problem, result.placements) == []
    assert all(slot_day(result.placements[f"W{i}"].start) == 5 for i in range(2))
    assert all(slot_day(result.placements[f"N{i}"].start) < 5 for i in range(3))
    # A weekend class moved to a weekday evening breaks H7.
    moved = {**result.placements, "W0": replace(result.placements["W0"], start=slot(0, 17))}
    assert any(v.rule == "H7" and "Saturday (08:00-17:00)" in v.message for v in check(problem, moved))


def test_which_part_of_the_week_a_class_keeps_to() -> None:
    from types import SimpleNamespace

    from app.services.problem import schedule_of

    night, weekend, pg, ug = (SimpleNamespace(class_row_id=n) for n in ("night", "weekend", "pg", "ug"))
    marks = {
        "night": frozenset({WEEKNIGHTS}),
        "weekend": frozenset({SATURDAYS}),
        "pg": frozenset({WEEKNIGHTS, SATURDAYS}),
    }

    def of(code: str, *members: SimpleNamespace) -> tuple[str, str]:
        return schedule_of(SimpleNamespace(unit_code=code), SimpleNamespace(members=list(members)), marks)  # type: ignore[arg-type]

    assert of("COSC 103", ug) == (REGULAR, "")
    assert of("BCOM 101", night) == (EVENING, WEEKNIGHTS)
    assert of("BBM 110", weekend) == (EVENING, SATURDAYS)
    assert of("MBAD 861", pg) == (EVENING, "")
    assert of("MBAD 861") == (EVENING, "")
    # Taught with an unmarked postgraduate row, a marked row's part still holds.
    assert of("COSC 110", weekend, pg, ug) == (EVENING, SATURDAYS)
    # Rows marked evening and weekend in one class: no part fits both, so either.
    assert of("COSC 110", night, weekend) == (EVENING, "")
