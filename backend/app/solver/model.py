"""
The timetabling problem as the solver sees it: plain data, no database.

The grid is Monday-Saturday, 07:00-22:00: 6 days x 15 one-hour slots = 90
slots. Slot t is day t // 15, hour 7 + t % 15. Which of those hours a class
may use is its schedule's (H7, set by the Director per term): a regular class
Monday-Friday in the day's teaching hours; an evening class (postgraduate, or
marked evening by its department) weekday evenings and Saturday.

A *session* is one weekly meeting of a group (e.g. COSC 103 GR A, 2 hours).
A group of a unit offering serves one or more class rows; a proposed group
contains every class row taking the unit. The Director may split it into
separate groups (GR A, GR B ...) when needed; each class row then attends only
its own group, so those groups may meet together in different rooms or at
different times (e.g. rotating labs). A group serving more class rows prefers
larger rooms, regardless of recorded student counts.
"""

from __future__ import annotations

from dataclasses import dataclass, field

DAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT")
WEEKDAYS = 5  # MON-FRI; SAT is day 5
SATURDAY = 5
FIRST_HOUR = 7
LAST_HOUR = 22  # the latest any class may end
HOURS_PER_DAY = LAST_HOUR - FIRST_HOUR
SLOTS = len(DAYS) * HOURS_PER_DAY

# A session's schedule: which copy of the timetable it is in, and the hours it may use.
REGULAR = "regular"
EVENING = "evening"
SCHEDULES = (REGULAR, EVENING)
# Within the evening copy, the part of it a class may use: both (""), or only what its department
# marked (user's rule, 2026-12-19): a class marked evening on weekday evenings, one marked weekend
# on Saturday. Postgraduate classes with no mark use both.
WEEKNIGHTS = "weeknights"
SATURDAYS = "saturdays"


def slot(day: int, hour: int) -> int:
    """Slot index for day 0-5 (MON-SAT) and clock hour 7-21."""
    return day * HOURS_PER_DAY + (hour - FIRST_HOUR)


def slot_day(t: int) -> int:
    return t // HOURS_PER_DAY


def slot_hour(t: int) -> int:
    return FIRST_HOUR + t % HOURS_PER_DAY


def covered(start: int, length: int) -> range:
    return range(start, start + length)


def valid_start(start: int, length: int) -> bool:
    """A session starts and ends on the same day, inside teaching hours (H6, H7)."""
    if start < 0 or length < 1 or start + length > SLOTS:
        return False
    return slot_day(start) == slot_day(start + length - 1)


@dataclass(frozen=True)
class Hours:
    """The Director's teaching hours for a term: [start, end) clock hours of each part of the week."""

    day: tuple[int, int] = (7, 19)  # regular classes, Monday-Friday
    evening: tuple[int, int] = (17, 21)  # evening classes, Monday-Friday
    saturday: tuple[int, int] = (8, 17)  # evening classes, Saturday

    def window(self, schedule: str, part: str = "") -> frozenset[int]:
        """The slots a class of this schedule (and, for an evening class, part of the week) may use."""

        def hours(days: range, span: tuple[int, int]) -> set[int]:
            lo, hi = max(span[0], FIRST_HOUR), min(span[1], LAST_HOUR)
            return {slot(d, h) for d in days for h in range(lo, hi)}

        if schedule == EVENING:
            nights = hours(range(WEEKDAYS), self.evening) if part != SATURDAYS else set()
            saturday = hours(range(SATURDAY, SATURDAY + 1), self.saturday) if part != WEEKNIGHTS else set()
            return frozenset(nights | saturday)
        return frozenset(hours(range(WEEKDAYS), self.day))

    def days(self, schedule: str) -> tuple[str, ...]:
        return DAYS if schedule == EVENING else DAYS[:WEEKDAYS]

    def span(self, schedule: str) -> tuple[int, int]:
        """The first and last (exclusive) hour a printed copy of this schedule shows."""
        if schedule == EVENING:
            return min(self.evening[0], self.saturday[0]), max(self.evening[1], self.saturday[1])
        return self.day

    def as_dict(self) -> dict[str, list[int]]:
        return {"day": list(self.day), "evening": list(self.evening), "saturday": list(self.saturday)}


@dataclass(frozen=True)
class Room:
    id: str
    code: str
    building: str
    capacity: int
    room_type: str
    unavailable: frozenset[int] = frozenset()


@dataclass(frozen=True)
class ClassRow:
    id: str
    label: str
    unavailable: frozenset[int] = frozenset()


@dataclass(frozen=True)
class Placement:
    start: int
    room_id: str


@dataclass(frozen=True)
class Session:
    key: str
    offering_id: str
    group_id: str
    index: int  # k-th weekly session of the group (0-based)
    label: str  # "COSC 103 GR A #1", for messages
    department_id: int
    class_row_ids: tuple[str, ...]
    students: int
    length: int
    room_type: str
    pinned: Placement | None = None  # H10: keeps slot and room
    previous: Placement | None = None  # repair re-solves: where it was (S8), and a hint
    # The group's lecturer (staff number), so H13 keeps them to one class at a time;
    # a session without one counts against its department's lecturers instead (H9).
    lecturer_id: str | None = None
    lecturer_name: str = ""  # for messages
    # REGULAR or EVENING: the copy of the timetable it is in, and so the hours it may use (H7).
    schedule: str = REGULAR
    # For an evening class: WEEKNIGHTS or SATURDAYS when its department marked it evening or
    # weekend; "" for both (postgraduate classes with no mark).
    part: str = ""
    # Number of distinct class rows in this group; broader units prefer larger rooms.
    audience_count: int = 1
    # (class row, list) for each row taking this unit from a "choose one" elective list: each of the
    # row's students takes one unit of the list, so the list's units may meet at one time (H2).
    electives: tuple[tuple[str, str], ...] = ()

    def row_part(self, row_id: str) -> str:
        """
        What this session is, for one of its class rows (H2): its unit, whose groups a student sits
        only one of, or the row's elective list, whose units a student takes only one of. Sessions of
        one part may meet together for the row; the row's other classes keep clear of all of them.
        """
        for row, listed in self.electives:
            if row == row_id:
                return f"elective:{listed}"
        return self.offering_id


@dataclass(frozen=True)
class Weights:
    """Soft-constraint weights (penalty per unit). 0 turns a preference off."""

    gaps: int = 100  # S1 one-hour gap in a class row's day
    same_day: int = 80  # S2 two sessions of one group on the same day
    long_day: int = 30  # S3 per hour over 5 teaching hours in a class row's day
    edge_hours: int = 20  # S4 per session-hour at 07:00 or from 17:00
    department_peak: int = 5  # S5 per unit of a department's busiest hour
    building_changes: int = 5  # S6 per extra building a class row uses in a day
    room_fit: int = 1  # S7: reserve larger rooms for units shared by more class rows
    keep_previous: int = 1000  # S8 per session moved from where it was (repair only)

    @classmethod
    def from_dict(cls, data: dict[str, int] | None) -> Weights:
        if not data:
            return cls()
        known = {f for f in cls.__dataclass_fields__}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"Unknown weights: {', '.join(sorted(unknown))}")
        if any(not isinstance(v, int) or v < 0 for v in data.values()):
            raise ValueError("Weights must be whole numbers from 0.")
        return cls(**data)

    def as_dict(self) -> dict[str, int]:
        return {f: getattr(self, f) for f in self.__dataclass_fields__}


@dataclass
class Problem:
    rooms: list[Room]
    class_rows: list[ClassRow]
    sessions: list[Session]
    # H9: lecturers (full-time + part-time) per department = classes it can run at once.
    department_capacity: dict[int, int]
    weights: Weights = field(default_factory=Weights)
    # H9 is skipped for departments not listed; True makes a missing one an error instead.
    # True only for a snapshot that must give every department its lecturer count. Departments
    # imported from Smart Attendance have none: they are not capped (H9 skipped), so the
    # timetable can be generated before every class has its lecturer.
    require_department_capacity: bool = False
    # H7: the hours each schedule may use (the Director's, per term).
    hours: Hours = field(default_factory=Hours)

    def window(self, schedule: str, part: str = "") -> frozenset[int]:
        return self.hours.window(schedule, part)

    def window_of(self, s: Session) -> frozenset[int]:
        """The hours this session may use (H7)."""
        return self.hours.window(s.schedule, s.part)

    def rooms_by_id(self) -> dict[str, Room]:
        return {r.id: r for r in self.rooms}

    def rows_by_id(self) -> dict[str, ClassRow]:
        return {r.id: r for r in self.class_rows}


@dataclass(frozen=True)
class Violation:
    rule: str
    message: str
    session_keys: tuple[str, ...] = ()


@dataclass
class Solution:
    placements: dict[str, Placement]
    status: str  # OPTIMAL | FEASIBLE | INFEASIBLE | UNKNOWN | MODEL_INVALID
    objective: float | None = None
    soft_scores: dict[str, float] = field(default_factory=dict)
    solve_seconds: float = 0.0
    failure: dict[str, object] | None = None
