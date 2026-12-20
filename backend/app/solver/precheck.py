"""
Quick counting checks run before the solver, so an impossible problem is
explained in the Director's terms ("BED.BIO/AGR Y1S1 (3) needs 64 hours; the
week has 60") instead of a bare INFEASIBLE.
"""

from __future__ import annotations

import itertools
from collections import defaultdict
from dataclasses import dataclass

from app.solver.model import EVENING, REGULAR, SATURDAYS, WEEKNIGHTS, Problem, Session, covered, valid_start


@dataclass(frozen=True)
class Finding:
    rule: str
    entity: str
    message: str


def reach(problem: Problem, sessions: list[Session] | set[tuple[str, str]]) -> frozenset[int]:
    """The hours these sessions (or (schedule, part) pairs) may use between them."""
    kinds = sessions if isinstance(sessions, set) else {(s.schedule, s.part) for s in sessions}
    out: frozenset[int] = frozenset()
    for schedule, part in kinds:
        out |= problem.window(schedule, part)
    return out


def _hours_of(problem: Problem, kinds: set[tuple[str, str]]) -> str:
    """'the weekday teaching hours (07:00-19:00)', or several joined: the hours these kinds of class may use."""
    h = problem.hours
    names = {
        (REGULAR, ""): f"the weekday teaching hours ({h.day[0]:02d}:00-{h.day[1]:02d}:00)",
        (EVENING, WEEKNIGHTS): f"weekday evenings ({h.evening[0]:02d}:00-{h.evening[1]:02d}:00)",
        (EVENING, SATURDAYS): f"Saturday ({h.saturday[0]:02d}:00-{h.saturday[1]:02d}:00)",
    }
    parts: list[str] = []
    for schedule, part in sorted(kinds, key=lambda k: (k[0] != REGULAR, k)):
        if (schedule, part) == (EVENING, ""):
            parts += [names[(EVENING, WEEKNIGHTS)], names[(EVENING, SATURDAYS)]]
        else:
            parts.append(names.get((schedule, part), f"{schedule} hours"))
    unique = list(dict.fromkeys(parts))
    return unique[0] if len(unique) == 1 else ", ".join(unique[:-1]) + " and " + unique[-1]


def hours_in_words(problem: Problem, s: Session) -> str:
    """The hours a session may use: 'weekday evenings (17:00-21:00)', 'Saturday (08:00-17:00)'..."""
    h = problem.hours
    nights = f"weekday evenings ({h.evening[0]:02d}:00-{h.evening[1]:02d}:00)"
    saturday = f"Saturday ({h.saturday[0]:02d}:00-{h.saturday[1]:02d}:00)"
    if s.schedule != EVENING:
        return f"the weekday teaching hours ({h.day[0]:02d}:00-{h.day[1]:02d}:00)"
    if s.part == WEEKNIGHTS:
        return nights
    if s.part == SATURDAYS:
        return saturday
    return f"{nights} and {saturday}"


def feasible_starts(s: Session, problem: Problem) -> list[int]:
    """
    Starts that keep the session inside one day and its schedule's hours (H6, H7: a regular class
    Monday-Friday in the day's hours, an evening class weekday evenings and Saturday), and off its
    class rows' unavailable hours. A pinned session stays where the Director put it.
    """
    if s.pinned is not None:
        return [s.pinned.start] if valid_start(s.pinned.start, s.length) else []
    window = problem.window_of(s)
    blocked: set[int] = set()
    rows = problem.rows_by_id()
    for row_id in s.class_row_ids:
        row = rows.get(row_id)
        if row is not None:
            blocked |= row.unavailable
    return [
        p
        for p in sorted(window)
        if valid_start(p, s.length)
        and window.issuperset(covered(p, s.length))
        and not blocked.intersection(covered(p, s.length))
    ]


def suitable_rooms(s: Session, problem: Problem) -> list[str]:
    if s.pinned is not None:
        return [s.pinned.room_id]
    return [r.id for r in problem.rooms if r.room_type == s.room_type and r.capacity >= s.students]


def run(problem: Problem) -> list[Finding]:
    findings: list[Finding] = []
    rows = problem.rows_by_id()
    # Each count below is against the hours its classes may use: a regular class row's week is
    # Monday-Friday in the day's hours, an evening one's weekday evenings and Saturday.
    row_schedules: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for s in problem.sessions:
        for row_id in s.class_row_ids:
            row_schedules[row_id].add((s.schedule, s.part))

    for s in problem.sessions:
        if not feasible_starts(s, problem):
            when = hours_in_words(problem, s)
            findings.append(Finding("H8", s.label, f"{s.label} ({s.length} h) has no free time left in {when}."))
        if not suitable_rooms(s, problem):
            findings.append(
                Finding(
                    "H3",
                    s.label,
                    f"No {s.room_type.replace('_', ' ')} seats {s.students} students for {s.label}; "
                    "split the group or add a room.",
                )
            )
        if (
            not s.lecturer_id
            and problem.require_department_capacity
            and s.department_id not in problem.department_capacity
        ):
            findings.append(
                Finding(
                    "H9",
                    f"department {s.department_id}",
                    f"Department {s.department_id} has no lecturer count in the snapshot.",
                )
            )

    # H2: a class row's hours must fit in its free hours of the week. A row
    # split across groups of one unit needs at least its busiest group's hours.
    group_hours: dict[tuple[str, str, str], int] = defaultdict(int)
    for s in problem.sessions:
        for row_id in s.class_row_ids:
            group_hours[(row_id, s.offering_id, s.group_id)] += s.length
    per_offering: dict[tuple[str, str], int] = defaultdict(int)
    for (row_id, offering_id, _group), hours in group_hours.items():
        per_offering[(row_id, offering_id)] = max(per_offering[(row_id, offering_id)], hours)
    row_hours: dict[str, int] = defaultdict(int)
    for (row_id, _offering), hours in per_offering.items():
        row_hours[row_id] += hours
    for row_id, hours in row_hours.items():
        row = rows.get(row_id)
        week = reach(problem, row_schedules[row_id])
        free = len(week - row.unavailable) if row else len(week)
        if hours > free:
            label = row.label if row else row_id
            findings.append(Finding("H2", label, f"{label} needs {hours} teaching hours; it has {free} free hours."))

    # H1/H3/H4: per room type and size, the session-hours must fit in the room-hours.
    by_type: dict[str, list[Session]] = defaultdict(list)
    for s in problem.sessions:
        by_type[s.room_type].append(s)
    # Checked for every combination of the term's hours (the day, weekday evenings, Saturday): day
    # classes can only use the day's room-hours, however many the evenings leave free.
    for room_type, sessions in by_type.items():
        kinds = sorted({(s.schedule, s.part) for s in sessions})
        combos = [c for n in range(1, len(kinds) + 1) for c in itertools.combinations(kinds, n)]
        for threshold in sorted({s.students for s in sessions}):
            sized = [s for s in sessions if s.students >= threshold]
            rooms = [r for r in problem.rooms if r.room_type == room_type and r.capacity >= threshold]
            short = None
            for combo in combos:
                week = reach(problem, set(combo))
                inside = [s for s in sized if problem.window_of(s) <= week]
                need = sum(s.length for s in inside)
                have = sum(len(week - r.unavailable) for r in rooms)
                if need > have and (short is None or need - have > short[0] - short[1]):
                    short = (need, have, combo)
            if short is not None:
                need, have, combo = short
                kind = room_type.replace("_", " ")
                when = f" in {_hours_of(problem, set(combo))}"
                findings.append(
                    Finding(
                        "H1",
                        f"{room_type} >= {threshold}",
                        f"Classes of {threshold}+ students need {need} {kind}-hours{when}; "
                        f"rooms that size offer {have}.",
                    )
                )
                break

    # H13: a lecturer's classes must fit in the teaching week.
    lecturer_hours: dict[str, int] = defaultdict(int)
    lecturer_schedules: dict[str, set[tuple[str, str]]] = defaultdict(set)
    names: dict[str, str] = {}
    for s in problem.sessions:
        if s.lecturer_id:
            lecturer_hours[s.lecturer_id] += s.length
            lecturer_schedules[s.lecturer_id].add((s.schedule, s.part))
            names[s.lecturer_id] = s.lecturer_name or s.lecturer_id
    for lecturer, hours in lecturer_hours.items():
        week_hours = len(reach(problem, lecturer_schedules[lecturer]))
        if hours > week_hours:
            findings.append(
                Finding(
                    "H13",
                    names[lecturer],
                    f"{names[lecturer]} is given {hours} teaching hours a week; the week has {week_hours}.",
                )
            )

    # H9: a department's teaching hours with no lecturer named must fit its lecturers x 60.
    dept_hours: dict[int, int] = defaultdict(int)
    dept_schedules: dict[int, set[tuple[str, str]]] = defaultdict(set)
    for s in problem.sessions:
        if not s.lecturer_id:
            dept_hours[s.department_id] += s.length
            dept_schedules[s.department_id].add((s.schedule, s.part))
    for dept, hours in dept_hours.items():
        week_hours = len(reach(problem, dept_schedules[dept]))
        cap = problem.department_capacity.get(dept)
        if cap is not None and hours > cap * week_hours:
            findings.append(
                Finding(
                    "H9",
                    f"department {dept}",
                    f"Department {dept} teaches {hours} hours a week with {cap} lecturers "
                    f"(at most {cap * week_hours}).",
                )
            )
    return findings
