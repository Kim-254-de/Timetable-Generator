"""
Turns the term's data (snapshot, class rows, offerings, groups, and a base
draft or the published timetable) into the solver's Problem, and back.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ClassRow, Department, Draft, Group, RunMode, Snapshot, Term, UnitOffering
from app.solver.model import (
    DAYS,
    EVENING,
    REGULAR,
    SATURDAYS,
    WEEKNIGHTS,
    Hours,
    Placement,
    Problem,
    Room,
    Weights,
    slot,
    slot_day,
    slot_hour,
)
from app.solver.model import (
    ClassRow as SolverRow,
)
from app.solver.model import (
    Session as SolverSession,
)

# Units taught in the computer labs when lab hours are available.
LAB_FIRST_PREFIXES = ("COSC",)


# Of the labs' free hours, what lab-first classes may take: the rest is slack, so the solver can
# still give every class a room. 85% left one lab too full to fit 3-hour classes into (2026-12-19).
LAB_SHARE = 0.75


def _lab_first(unit_code: str) -> bool:
    return re.sub(r"[^A-Za-z0-9]", "", unit_code).upper().startswith(LAB_FIRST_PREFIXES)


def room_type_for(unit_code: str, own_type: str, lab_first: bool = True) -> str:
    """
    The room type a group of this unit is placed in; room capacity is not a
    teaching-time constraint.
    `lab_first` False: the labs are taken by other classes (`lab_groups`), so it goes to its own type.
    """
    if not _lab_first(unit_code):
        return own_type
    if lab_first:
        return "lab"
    return own_type if own_type != "lab" else "lecture_hall"


def lab_groups(offerings: list[UnitOffering], rooms: list[Room], week: frozenset[int] | None = None) -> set[uuid.UUID]:
    """
    The computing classes (COSC) that go to a lab, while the labs' hours last: first those with
    practical hours, then those taken by more class rows, the most practical hours first. The rest
    go to their unit's own room type (a lecture hall), so the
    timetable can always be made, however many computing classes the departments publish.
    Units whose own type is lab (not lab-first ones) keep the labs they need first.
    """
    # The labs' hours in the regular teaching week (where computing classes mostly are).
    week_slots = week if week is not None else Hours().window(REGULAR)
    supply = int(sum(len(week_slots - r.unavailable) for r in rooms if r.room_type == "lab") * LAB_SHARE)
    wanted: list[tuple[tuple[int, int, float, str, str], uuid.UUID, int]] = []
    for o in offerings:
        hours = sum(o.session_lengths())
        for g in o.groups:
            if not g.members:
                continue
            if not _lab_first(o.unit_code):
                if o.room_type == "lab":
                    supply -= hours
                continue
            practical = float(g.practical_hours or 0)
            rank = (0 if practical > 0 else 1, -len(g.members), -practical, o.unit_code, g.label)
            wanted.append((rank, g.id, hours))
    chosen: set[uuid.UUID] = set()
    for _rank, group_id, hours in sorted(wanted, key=lambda w: w[0]):
        if hours <= supply:
            chosen.add(group_id)
            supply -= hours
    return chosen


# Class modes (a department's, in Attendance) whose classes are in the evening copy, and the part
# of it each keeps to: an evening class weekday evenings, a weekend class Saturday.
MODE_PARTS = {"evening": WEEKNIGHTS, "weekend": SATURDAYS}
EVENING_MODES = frozenset(MODE_PARTS)
BOTH_PARTS = frozenset({WEEKNIGHTS, SATURDAYS})


def is_postgraduate_unit(unit_code: str) -> bool:
    """
    A postgraduate unit (Masters, postgraduate diploma, PhD): its number is 500 or more (user's rule,
    2026-12-19). 'MBAD 861', 'EDUC 5101' yes; 'COSC 103', 'DIIT 0275' (a diploma's 275) no.
    """
    m = re.search(r"\d{3,4}", unit_code)
    if m is None:
        return False
    digits = m.group(0).lstrip("0")
    return len(digits) >= 3 and digits[0] >= "5"


def term_hours(term: Term) -> Hours:
    """The Director's teaching hours for the term (H7)."""

    def pair(start: int | None, end: int | None, default: tuple[int, int]) -> tuple[int, int]:
        return (start if start is not None else default[0], end if end is not None else default[1])

    base = Hours()
    return Hours(
        day=pair(term.day_start, term.day_end, base.day),
        evening=pair(term.evening_start, term.evening_end, base.evening),
        saturday=pair(term.saturday_start, term.saturday_end, base.saturday),
    )


def evening_rows(offerings: list[UnitOffering], rows: dict[uuid.UUID, ClassRow]) -> dict[uuid.UUID, frozenset[str]]:
    """
    Class rows taught in the evening copy, with the parts of it each may use: a row its department
    marked evening only weekday evenings, one marked weekend only Saturday (user's rule,
    2026-12-19: the department's mark holds); an unmarked postgraduate row (one taking a
    postgraduate unit) both.
    """
    out: dict[uuid.UUID, frozenset[str]] = {}
    for o in offerings:
        if is_postgraduate_unit(o.unit_code):
            for g in o.groups:
                for m in g.members:
                    out[m.class_row_id] = BOTH_PARTS
    for r in rows.values():
        mode = r.mode or "regular"
        if mode in EVENING_MODES:
            out[r.id] = frozenset({MODE_PARTS[mode]})
    return out


def schedule_of(offering: UnitOffering, group: Group, evening: dict[uuid.UUID, frozenset[str]]) -> tuple[str, str]:
    """
    (EVENING, part) for a postgraduate unit and for a class with any evening row in it: a unit
    shared by undergraduate and postgraduate classes is taught in the evening (user's rule,
    2026-12-19). The part is what all its evening rows may use: weekday evenings only when they
    are all marked evening, Saturday only when they are all marked weekend; else both.
    Everything else is (REGULAR, "").
    """
    parts = [evening[m.class_row_id] for m in group.members if m.class_row_id in evening]
    if not parts and not is_postgraduate_unit(offering.unit_code):
        return REGULAR, ""
    common = frozenset.intersection(*parts) if parts else BOTH_PARTS
    return EVENING, (next(iter(common)) if len(common) == 1 else "")


def session_key(unit_code: str, group_label: str, index: int, tag: str = "") -> str:
    """
    Stable across drafts and versions: 'COSC 103', 'GR A', 0 -> 'COSC103-GRA-1'. `tag` tells apart a
    second unit with the same code in the term (another department's COSC 103, or one code a
    department uses for two units): 'COSC103.DBUS-MAIN-1'.
    """
    unit = re.sub(r"[^A-Za-z0-9]", "", unit_code).upper()
    if tag:
        unit = f"{unit}.{tag}"
    group = re.sub(r"[^A-Za-z0-9]", "", group_label).upper() or "MAIN"
    return f"{unit}-{group}-{index + 1}"


def _plain(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", text).upper()


_TITLES = re.compile(r"^(dr|mr|mrs|ms|miss|prof|sister|sr|rev)\b\.?\s*")


def lecturer_name_key(name: str | None) -> str | None:
    """
    A lecturer's name as it is compared: lower case, without a title or (FT)/(PT), letters only
    ("Dr. Jane Otieno (FT)" -> "janeotieno"). None for a name of a few letters, which says nothing
    about who it is ("Dr. STF/1").
    """
    text = re.sub(r"\((?:ft|pt)\)", " ", (name or "").lower()).strip()
    text = re.sub(r"[^a-z]", "", _TITLES.sub("", text))
    return text if len(text) >= 4 else None


def lecturer_identity(staff_number: str | None, name: str | None, staff_by_name: dict[str, str]) -> str | None:
    """
    Who teaches a group, for H13 (one class at a time): the staff number; else the staff number
    another group gives the same name; else the name. Lecturers read from allocation documents
    have no staff number, and the same person may be listed by several departments.
    """
    staff = (staff_number or "").strip().upper()
    if staff:
        return staff
    key = lecturer_name_key(name)
    if key is None:
        return None
    return staff_by_name.get(key) or f"name:{key}"


def staff_numbers_by_name(offerings: list[UnitOffering]) -> dict[str, str]:
    """The staff number each lecturer's name is known by in the term, where any group gives one."""
    found: dict[str, str] = {}
    for offering in offerings:
        for group in offering.groups:
            staff = (group.lecturer_staff_number or "").strip().upper()
            key = lecturer_name_key(group.lecturer_name)
            if staff and key:
                found.setdefault(key, staff)
    return found


def offering_tags(offerings: list[UnitOffering], department_codes: dict[int, str]) -> dict[uuid.UUID, str]:
    """
    Units sharing a code in one term each need their own session keys: the first (by department
    code, then title) keeps the plain code; another is tagged with its department's code, and with
    its title when its department has two units under the code.
    """
    by_code: dict[str, list[UnitOffering]] = {}
    for o in offerings:
        by_code.setdefault(_plain(o.unit_code), []).append(o)
    tags: dict[uuid.UUID, str] = {}
    for same in by_code.values():
        if len(same) < 2:
            continue
        ordered = sorted(
            same, key=lambda o: (department_codes.get(o.owning_department_id, ""), o.unit_name or "", str(o.id))
        )
        used: set[str] = set()
        for o in ordered[1:]:
            tag = _plain(department_codes.get(o.owning_department_id, ""))
            if sum(1 for x in same if x.owning_department_id == o.owning_department_id) > 1:
                tag += _plain(o.unit_name or "")[:12]
            base, n = tag or "X", 2
            tag = base
            while tag in used:
                tag, n = f"{base}{n}", n + 1
            used.add(tag)
            tags[o.id] = tag
    return tags


def start_slot(day: str, start_time: str) -> int:
    return slot(DAYS.index(day), int(start_time.split(":")[0]))


def times(start: int, length: int) -> tuple[str, str, str]:
    """(day, start HH:MM, end HH:MM) of a slot range."""
    return DAYS[slot_day(start)], f"{slot_hour(start):02d}:00", f"{slot_hour(start) + length:02d}:00"


@dataclass
class Built:
    problem: Problem
    groups: dict[str, Group]  # session key -> group
    offerings: dict[str, UnitOffering]  # session key -> offering
    rows: dict[uuid.UUID, ClassRow]
    rooms: dict[str, dict[str, Any]]  # SMARTTT room id -> snapshot room


def build_problem(
    db: Session,
    term: Term,
    snapshot: Snapshot,
    weights: Weights,
    mode: RunMode,
    base: Draft | None,
    keep_published: bool = False,
) -> Built:
    """
    The solver's problem. Every session carries its group's lecturer (staff
    number, or the name when there is none: `lecturer_identity`), so no
    lecturer is put in two classes at once. A re-solve keeps
    the Director's pinned sessions, and with `keep_published` every class of
    the published timetable, where they are.
    """
    data = snapshot.data
    rooms = {r["id"]: r for r in data["rooms"]}
    solver_rooms = [
        Room(
            id=r["id"],
            code=r["code"],
            building=r["building"] or r["code"],
            capacity=r["capacity"],
            room_type=r["room_type"],
            unavailable=frozenset(r.get("unavailable") or ()),
        )
        for r in data["rooms"]
        if r["status"] == "active"
    ]
    # A department with no lecturer count (entered in the Generator but left
    # empty) has no cap: H9 is skipped for it rather than forbidding every class.
    capacity = {
        d["id"]: int(d["lecturers"].get("full_time") or 0) + int(d["lecturers"].get("part_time") or 0)
        for d in data["departments"]
        if d.get("lecturers")
    }

    rows = {r.id: r for r in db.scalars(select(ClassRow).where(ClassRow.term_id == term.id))}
    solver_rows = [
        SolverRow(id=str(r.id), label=r.label, unavailable=frozenset(r.unavailable or ())) for r in rows.values()
    ]

    base_sessions = {s.key: s for s in base.sessions} if base is not None else {}
    published = {s["key"]: s for s in (data.get("published") or {}).get("sessions") or [] if s.get("key")}

    sessions: list[SolverSession] = []
    groups: dict[str, Group] = {}
    offerings: dict[str, UnitOffering] = {}
    term_offerings = list(
        db.scalars(select(UnitOffering).where(UnitOffering.term_id == term.id).order_by(UnitOffering.unit_code))
    )
    tags = offering_tags(term_offerings, {d.id: d.code for d in db.scalars(select(Department))})
    hours = term_hours(term)
    in_lab = lab_groups(term_offerings, solver_rooms, hours.window(REGULAR))
    evening = evening_rows(term_offerings, rows)
    staff_by_name = staff_numbers_by_name(term_offerings)
    for offering in term_offerings:
        lengths = offering.session_lengths()
        for group in offering.groups:
            if not group.members:
                continue
            for index, length in enumerate(lengths):
                key = session_key(offering.unit_code, group.label, index, tags.get(offering.id, ""))
                pinned = previous = None
                lecturer = (group.lecturer_staff_number or "").strip().upper() or None
                if mode == RunMode.RESOLVE and keep_published and key in published:
                    p = published[key]
                    pinned = previous = Placement(
                        start=start_slot(p["day_of_week"], p["start_time"]), room_id=p["room_id"]
                    )
                elif mode == RunMode.RESOLVE and key in base_sessions:
                    b = base_sessions[key]
                    placement = Placement(start=b.start_slot, room_id=b.smarttt_room_id)
                    if b.pinned:
                        pinned = placement
                    previous = placement
                elif mode == RunMode.REPAIR and key in published:
                    p = published[key]
                    previous = Placement(start=start_slot(p["day_of_week"], p["start_time"]), room_id=p["room_id"])
                    lecturer = lecturer or p.get("lecturer_id")
                    if key in base_sessions and base_sessions[key].pinned:
                        b = base_sessions[key]
                        pinned = Placement(start=b.start_slot, room_id=b.smarttt_room_id)
                lecturer = lecturer or lecturer_identity(None, group.lecturer_name, staff_by_name)
                schedule, part = schedule_of(offering, group, evening)
                label = f"{offering.unit_code}{' ' + group.label if group.label else ''} #{index + 1}"
                sessions.append(
                    SolverSession(
                        key=key,
                        offering_id=str(offering.id),
                        group_id=str(group.id),
                        index=index,
                        label=label,
                        department_id=offering.owning_department_id,
                        class_row_ids=tuple(str(m.class_row_id) for m in group.members),
                        students=group.student_count,
                        length=length,
                        room_type=room_type_for(offering.unit_code, offering.room_type, group.id in in_lab),
                        audience_count=max(1, len(group.members)),
                        electives=tuple(sorted((str(m.class_row_id), m.elective) for m in group.members if m.elective)),
                        pinned=pinned,
                        previous=previous,
                        lecturer_id=lecturer,
                        lecturer_name=group.lecturer_name,
                        schedule=schedule,
                        part=part,
                    )
                )
                groups[key] = group
                offerings[key] = offering

    problem = Problem(
        rooms=solver_rooms,
        class_rows=solver_rows,
        sessions=sessions,
        department_capacity=capacity,
        weights=weights,
        hours=hours,
    )
    return Built(problem=problem, groups=groups, offerings=offerings, rows=rows, rooms=rooms)


def placements_of(draft: Draft) -> dict[str, Placement]:
    return {s.key: Placement(start=s.start_slot, room_id=s.smarttt_room_id) for s in draft.sessions}
