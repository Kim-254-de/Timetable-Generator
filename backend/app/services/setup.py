"""
Opening a term and the data the solver reads.

The Directorate enters lecture halls, departments, class rows and units in
the Generator (app.services.master). Optionally, a snapshot of SMARTTT's
master data can be imported to pre-fill them; importing only ever adds what
is missing, so the Director's edits are never overwritten.

Everything downstream (runs, drafts, grouping, readiness) reads one
*snapshot*: `latest_snapshot()`. Once any lecture hall exists in the
Generator, that is a snapshot of the Generator's own data, rebuilt whenever
the data changes; before that, the latest SMARTTT snapshot.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import Identity
from app.clients.smarttt import SmartttClient
from app.errors import ApiError
from app.models import (
    AuditLog,
    ClassRow,
    Department,
    DraftSession,
    Group,
    OfferingClassRow,
    Publication,
    Room,
    Snapshot,
    Term,
    UnitOffering,
)
from app.services.problem import room_type_for, times

ROOM_TYPES = ("lecture_hall", "lab", "seminar")


def audit(
    db: Session,
    identity: Identity,
    action: str,
    entity: str,
    entity_id: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    db.add(
        AuditLog(
            actor_account_id=identity.account_id,
            actor_name=identity.actor,
            action=action,
            entity=entity,
            entity_id=entity_id,
            before=before,
            after=after,
        )
    )


def get_term(db: Session, term_id: str) -> Term:
    try:
        term = db.get(Term, uuid.UUID(str(term_id)))
    except ValueError:
        term = None
    if term is None:
        raise ApiError(404, "NOT_FOUND", "No such term.")
    return term


def term_dict(term: Term) -> dict[str, Any]:
    return {
        "id": str(term.id),
        "smarttt_term_id": term.smarttt_term_id,
        "academic_year": term.academic_year,
        "semester": term.semester,
        "name": term.name,
        "start_date": term.start_date.isoformat() if term.start_date else None,
        "end_date": term.end_date.isoformat() if term.end_date else None,
        "version_label": term.version_label,
        "use_from": term.use_from.isoformat() if term.use_from else None,
        "prepared_by": term.prepared_by,
        "prepared_by_title": term.prepared_by_title,
        "default_session_length": term.default_session_length,
        **{name: getattr(term, name) for name in HOUR_FIELDS},
    }


# The Director's teaching hours (see app.solver.model.Hours), as (start, end) pairs.
HOUR_PAIRS = (
    ("day_start", "day_end", "Weekday teaching hours"),
    ("evening_start", "evening_end", "Evening hours"),
    ("saturday_start", "saturday_end", "Saturday hours"),
)
HOUR_FIELDS = tuple(name for start, end, _ in HOUR_PAIRS for name in (start, end))


def _check_hours(term: Term) -> None:
    for start, end, what in HOUR_PAIRS:
        lo, hi = getattr(term, start), getattr(term, end)
        if lo is not None and hi is not None and lo >= hi:
            raise ApiError(422, "VALIDATION_ERROR", f"{what} must start before they end ({lo:02d}:00-{hi:02d}:00).")


TERM_FIELDS = (
    "academic_year",
    "semester",
    "name",
    "start_date",
    "end_date",
    "version_label",
    "use_from",
    "prepared_by",
    "prepared_by_title",
    "default_session_length",
    *HOUR_FIELDS,
)


def create_term(db: Session, identity: Identity, fields: dict[str, Any]) -> Term:
    """A term created in the Generator, with no SMARTTT term behind it."""
    duplicate = db.scalar(
        select(Term).where(Term.academic_year == fields["academic_year"], Term.semester == fields["semester"])
    )
    if duplicate is not None:
        raise ApiError(409, "TERM_EXISTS", f"{fields['academic_year']} semester {fields['semester']} already exists.")
    term = Term(smarttt_term_id=None, **{k: v for k, v in fields.items() if k in TERM_FIELDS and v is not None})
    _check_hours(term)
    db.add(term)
    db.flush()
    audit(db, identity, "term.create", "term", str(term.id), None, term_dict(term))
    db.commit()
    return term


def update_term(db: Session, identity: Identity, term: Term, fields: dict[str, Any]) -> Term:
    before = term_dict(term)
    for key, value in fields.items():
        if key in TERM_FIELDS and not (key in HOUR_FIELDS and value is None):
            setattr(term, key, value)
    _check_hours(term)
    clash = db.scalar(
        select(Term).where(Term.academic_year == term.academic_year, Term.semester == term.semester, Term.id != term.id)
    )
    if clash is not None:
        raise ApiError(409, "TERM_EXISTS", f"{term.academic_year} semester {term.semester} already exists.")
    audit(db, identity, "term.update", "term", str(term.id), before, term_dict(term))
    db.commit()
    return term


def open_term(db: Session, smarttt: SmartttClient, identity: Identity, smarttt_term_id: str) -> Term:
    existing = db.scalar(select(Term).where(Term.smarttt_term_id == smarttt_term_id))
    if existing is not None:
        return existing
    term_data = next((t for t in smarttt.terms() if t["id"] == smarttt_term_id), None)
    if term_data is None:
        raise ApiError(404, "NOT_FOUND", "SMARTTT has no such term.")
    term = Term(
        smarttt_term_id=smarttt_term_id, academic_year=term_data["academic_year"], semester=int(term_data["semester"])
    )
    db.add(term)
    db.flush()
    audit(db, identity, "term.open", "term", str(term.id), None, {"smarttt_term_id": smarttt_term_id})
    db.commit()
    return term


LOCAL = "local"


def set_current(db: Session, smarttt: SmartttClient, identity: Identity, term: Term) -> dict[str, Any]:
    """Makes the term SMARTTT's current one, and links it to SMARTTT's term so exams can be sent there."""
    response = smarttt.set_current(
        {
            "term_id": term.smarttt_term_id,
            "academic_year": term.academic_year,
            "semester": term.semester,
            "term_start": term.start_date.isoformat() if term.start_date else None,
            "term_end": term.end_date.isoformat() if term.end_date else None,
            "by": identity.actor,
        }
    )
    linked = str(response.get("id") or "")
    if linked and term.smarttt_term_id != linked:
        taken = db.scalar(select(Term).where(Term.smarttt_term_id == linked, Term.id != term.id))
        if taken is not None:
            raise ApiError(
                409,
                "TERM_TAKEN",
                f"Another term here is already linked to SMARTTT's {response.get('academic_year')} "
                f"semester {response.get('semester')}.",
            )
        term.smarttt_term_id = linked
    audit(db, identity, "term.set_current", "term", str(term.id), None, {"smarttt_term_id": linked})
    db.commit()
    return {**term_dict(term), "is_current": bool(response.get("is_current"))}


def latest_smarttt_snapshot(db: Session, term: Term) -> Snapshot | None:
    """The latest snapshot read from SMARTTT (not one built from the Generator's own data)."""
    for snapshot in db.scalars(
        select(Snapshot).where(Snapshot.term_id == term.id).order_by(Snapshot.created_at.desc())
    ):
        if snapshot.data.get("source") != LOCAL:
            return snapshot
    return None


def uses_local_data(db: Session) -> bool:
    return bool(db.scalar(select(func.count()).select_from(Room)))


def _sha(data: dict[str, Any]) -> str:
    canonical = json.dumps({k: v for k, v in data.items() if k != "taken_at"}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _local_published(db: Session, term: Term) -> dict[str, Any]:
    """
    The published timetable, for repair re-solves. SMARTTT's copy wins when
    there is one (it carries the lecturers departments allocated); otherwise
    the Generator's latest publication.
    """
    smarttt = latest_smarttt_snapshot(db, term)
    if smarttt is not None and (smarttt.data.get("published") or {}).get("version"):
        return dict(smarttt.data["published"])
    publication = db.scalar(
        select(Publication).where(Publication.term_id == term.id).order_by(Publication.version.desc()).limit(1)
    )
    if publication is None:
        return {"version": None, "sessions": []}
    sessions = db.scalars(select(DraftSession).where(DraftSession.draft_id == publication.draft_id))
    return {
        "version": publication.version,
        "sessions": [
            {
                "key": s.key,
                "day_of_week": times(s.start_slot, s.length)[0],
                "start_time": times(s.start_slot, s.length)[1],
                "end_time": times(s.start_slot, s.length)[2],
                "room_id": s.smarttt_room_id,
                "lecturer_id": None,
                "class_rows": [],
            }
            for s in sessions
        ],
    }


def local_snapshot_data(db: Session, term: Term) -> dict[str, Any]:
    """The Generator's own master data in the shape of a SMARTTT snapshot, so the solver reads it unchanged."""
    rooms = db.scalars(select(Room).order_by(Room.code))
    departments = db.scalars(select(Department).order_by(Department.code))
    return {
        "source": LOCAL,
        "taken_at": datetime.now(UTC).isoformat(),
        "rooms": [
            {
                "id": r.id,
                "code": r.code,
                "name": r.code,
                "building": r.building or r.code,
                "capacity": r.capacity,
                "capacity_confirmed": True,
                "room_type": r.room_type,
                "status": "active" if r.active else "inactive",
                "unavailable": sorted(r.unavailable or []),
            }
            for r in rooms
        ],
        "departments": [
            {
                "id": d.id,
                "code": d.code,
                "name": d.name,
                # No count entered = no cap (H9 is skipped for the department).
                "lecturers": {"full_time": d.lecturer_count, "part_time": 0} if d.lecturer_count else {},
            }
            for d in departments
        ],
        "lecturers": [],
        "programs": [],
        "units": [],
        "curricula": [],
        "class_sizes": [],
        "published": _local_published(db, term),
        "warnings": [],
    }


def latest_snapshot(db: Session, term: Term) -> Snapshot | None:
    """
    The data the solver and the draft views read. With lecture halls entered
    in the Generator: a snapshot of the Generator's own data, stored again
    only when it changed (so each run keeps the exact data it was solved
    with). Otherwise the latest SMARTTT snapshot, or None.
    """
    if not uses_local_data(db):
        return latest_smarttt_snapshot(db, term)
    data = local_snapshot_data(db, term)
    sha = _sha(data)
    latest_local = next(
        (
            s
            for s in db.scalars(
                select(Snapshot).where(Snapshot.term_id == term.id).order_by(Snapshot.created_at.desc())
            )
            if s.data.get("source") == LOCAL
        ),
        None,
    )
    if latest_local is not None and latest_local.sha256 == sha:
        return latest_local
    snapshot = Snapshot(term_id=term.id, data=data, sha256=sha, created_by="Generator data")
    db.add(snapshot)
    db.flush()
    return snapshot


def take_snapshot(db: Session, smarttt: SmartttClient, identity: Identity, term: Term) -> Snapshot:
    if not term.smarttt_term_id:
        raise ApiError(
            409, "NOT_A_SMARTTT_TERM", "This term was created in the Generator; there is no SMARTTT term to read."
        )
    data = smarttt.snapshot(term.smarttt_term_id)
    snapshot = Snapshot(term_id=term.id, data=data, sha256=_sha(data), created_by=identity.actor)
    db.add(snapshot)
    db.flush()
    audit(
        db,
        identity,
        "snapshot.take",
        "term",
        str(term.id),
        None,
        {"snapshot_id": str(snapshot.id), "sha256": snapshot.sha256},
    )
    db.commit()
    return snapshot


def snapshot_summary(snapshot: Snapshot) -> dict[str, Any]:
    d = snapshot.data
    return {
        "id": str(snapshot.id),
        "sha256": snapshot.sha256,
        "taken_at": snapshot.created_at.isoformat(),
        "taken_by": snapshot.created_by,
        "counts": {
            k: len(d.get(k) or [])
            for k in ("rooms", "departments", "lecturers", "programs", "units", "curricula", "class_sizes")
        },
        "source": d.get("source") or "smarttt",
        "published_version": (d.get("published") or {}).get("version"),
        "published_sessions": len((d.get("published") or {}).get("sessions") or []),
        "warnings": d.get("warnings") or [],
    }


def require_local(obj: Any) -> None:
    """Class rows, units and groups imported from a department's Teaching page are edited there, by the department."""
    if getattr(obj, "allocator_ref", None):
        raise ApiError(
            409,
            "FROM_ALLOCATOR",
            "This comes from the department's Teaching page in Smart Attendance; the department edits it there.",
        )


def row_label(program_code: str, year: int, semester: int, sub_class: str) -> str:
    return f"{program_code} Y{year}S{semester}" + (f" ({sub_class})" if sub_class else "")


def compact(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def import_setup(db: Session, identity: Identity, term: Term) -> dict[str, Any]:
    """
    Adds the class rows and unit offerings the latest snapshot implies:
    - class rows from class sizes (programme/year/semester); where the
      published timetable splits a cohort into sub-classes, one row per
      sub-class instead, with its size left for the Director to enter;
    - offerings from the curricula of those class rows, then any unit taught
      in the published timetable that no curriculum covers;
    - weekly hours, session length and room type prefilled from the
      published timetable when the unit is in it, otherwise left to set.
    """
    snapshot = latest_smarttt_snapshot(db, term)
    if snapshot is None:
        raise ApiError(409, "NO_SNAPSHOT", "Take a snapshot of SMARTTT first.")
    data = snapshot.data
    rooms_added = _import_master_data(db, data)
    programs = {p["id"]: p for p in data["programs"]}
    units = {u["id"]: u for u in data["units"]}
    rooms = {r["id"]: r for r in data["rooms"]}
    published = (data.get("published") or {}).get("sessions") or []

    rows: dict[tuple[int | None, int, int, str], ClassRow] = {
        (r.smarttt_program_id, r.study_year, r.study_semester, r.sub_class): r
        for r in db.scalars(select(ClassRow).where(ClassRow.term_id == term.id))
    }
    unresolved: list[str] = []
    created_rows = 0

    sizes: dict[tuple[int, int], dict[int, int]] = defaultdict(dict)
    for size in data["class_sizes"]:
        sizes[(size["program_id"], size["study_year"])][size["study_semester"]] = size["students"]

    streams: dict[tuple[int, int], set[str]] = defaultdict(set)
    for session in published:
        for row in session["class_rows"]:
            if row.get("program_id") and row.get("stream"):
                streams[(row["program_id"], row["year_of_study"])].add(row["stream"])

    def add_row(program_id: int, year: int, semester: int, sub: str, students: int | None) -> None:
        nonlocal created_rows
        key = (program_id, year, semester, sub)
        if key in rows or program_id not in programs:
            return
        code = programs[program_id]["code"]
        row = ClassRow(
            term_id=term.id,
            smarttt_program_id=program_id,
            program_code=code,
            study_year=year,
            study_semester=semester,
            sub_class=sub,
            label=row_label(code, year, semester, sub),
            student_count=students,
            unavailable=[],
        )
        db.add(row)
        rows[key] = row
        created_rows += 1

    for (program_id, year), by_semester in sizes.items():
        for semester, students in by_semester.items():
            subs = streams.get((program_id, year))
            if subs:
                for sub in sorted(subs):
                    add_row(program_id, year, semester, sub, None)
            else:
                add_row(program_id, year, semester, "", students)
    db.flush()

    def semester_for(program_id: int, year: int, given: int | None) -> int | None:
        if given:
            return given
        known = sizes.get((program_id, year), {})
        if len(known) == 1:
            return next(iter(known))
        return None

    offerings = {o.smarttt_unit_id: o for o in db.scalars(select(UnitOffering).where(UnitOffering.term_id == term.id))}
    created_offerings = 0

    def offering_for(unit_id: int, source: str) -> UnitOffering | None:
        nonlocal created_offerings
        if unit_id in offerings:
            return offerings[unit_id]
        unit = units.get(unit_id)
        if unit is None:
            return None
        offering = UnitOffering(
            term_id=term.id,
            smarttt_unit_id=unit_id,
            unit_code=unit["code"],
            unit_name=unit["name"],
            owning_department_id=unit["department_id"],
            room_type="lecture_hall",
            source=source,
        )
        db.add(offering)
        offerings[unit_id] = offering
        created_offerings += 1
        return offering

    def link(offering: UnitOffering, row: ClassRow) -> None:
        if all(link.class_row_id != row.id for link in offering.class_rows):
            offering.class_rows.append(OfferingClassRow(class_row_id=row.id))

    for curriculum in data["curricula"]:
        matching = [
            r
            for (p, y, s, _sub), r in rows.items()
            if p == curriculum["program_id"] and y == curriculum["study_year"] and s == curriculum["study_semester"]
        ]
        for entry in curriculum["units"]:
            if not matching:
                continue
            offering = offering_for(entry["unit_id"], "curriculum")
            if offering is not None:
                for row in matching:
                    link(offering, row)

    # Units taught in the published timetable: prefill their weekly pattern and
    # offer those no curriculum covers.
    by_unit: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for session in published:
        by_unit[session["unit_id"]].append(session)
    for unit_id, sessions in by_unit.items():
        offering = offering_for(unit_id, "published")
        if offering is None:
            continue
        for session in sessions:
            for r in session["class_rows"]:
                if not r.get("program_id"):
                    continue
                row_semester = semester_for(r["program_id"], r["year_of_study"], r.get("study_semester"))
                if row_semester is None:
                    unresolved.append(
                        f"{units[unit_id]['code']}: can't tell the study semester of programme "
                        f"{programs.get(r['program_id'], {}).get('code', r['program_id'])} "
                        f"year {r['year_of_study']}"
                    )
                    continue
                row = rows.get((r["program_id"], r["year_of_study"], row_semester, r.get("stream") or ""))
                if row is None:
                    add_row(r["program_id"], r["year_of_study"], row_semester, r.get("stream") or "", None)
                    db.flush()
                    row = rows.get((r["program_id"], r["year_of_study"], row_semester, r.get("stream") or ""))
                if row is not None:
                    link(offering, row)
        if offering.weekly_hours is None:
            per_section: dict[str, int] = defaultdict(int)
            lengths: Counter[int] = Counter()
            types: Counter[str] = Counter()
            for session in sessions:
                length = _hours(session["start_time"], session["end_time"])
                per_section[session["section_key"]] += length
                lengths[length] += 1
                types[(rooms.get(session["room_id"]) or {}).get("room_type", "lecture_hall")] += 1
            offering.weekly_hours = max(per_section.values())
            offering.session_length = lengths.most_common(1)[0][0]
            offering.room_type = types.most_common(1)[0][0]

    audit(
        db,
        identity,
        "setup.import",
        "term",
        str(term.id),
        None,
        {
            "class_rows": created_rows,
            "offerings": created_offerings,
            "rooms": rooms_added,
            "snapshot_id": str(snapshot.id),
        },
    )
    db.commit()
    return {
        "class_rows_created": created_rows,
        "offerings_created": created_offerings,
        "rooms_created": rooms_added,
        "unresolved": sorted(set(unresolved))[:200],
    }


def _import_master_data(db: Session, data: dict[str, Any]) -> int:
    """
    Adds SMARTTT's lecture halls the Generator doesn't have yet (by code).
    Departments are not imported: they come from Smart Attendance
    (app.services.departments), keyed by SMARTTT's id like the snapshot's;
    a department's lecturer count, when not yet set, is taken from SMARTTT's
    full- and part-time lecturers.
    """
    room_codes = {code.upper() for code in db.scalars(select(Room.code))}
    rooms_added = 0
    for r in data.get("rooms") or []:
        code = str(r.get("code") or "").strip()
        if not code or code.upper() in room_codes or db.get(Room, str(r["id"])) is not None:
            continue
        db.add(
            Room(
                id=str(r["id"]),
                code=code,
                building=r.get("building") or "",
                capacity=int(r.get("capacity") or 0),
                room_type=r.get("room_type") if r.get("room_type") in ROOM_TYPES else "lecture_hall",
                active=r.get("status", "active") == "active",
                unavailable=[],
            )
        )
        room_codes.add(code.upper())
        rooms_added += 1
    # Departments themselves come from Attendance; SMARTTT's lecturer numbers
    # fill in a count the Director hasn't set (rule H9).
    for d in data.get("departments") or []:
        local = db.scalar(select(Department).where(Department.smarttt_department_id == int(d["id"]))) or db.get(
            Department, int(d["id"])
        )
        lecturers = d.get("lecturers") or {}
        count = int(lecturers.get("full_time", 0)) + int(lecturers.get("part_time", 0))
        if local is not None and local.lecturer_count is None and count:
            local.lecturer_count = count
    db.flush()
    return rooms_added


def _hours(start: str, end: str) -> int:
    sh, sm = map(int, start.split(":"))
    eh, em = map(int, end.split(":"))
    return max(1, round(((eh * 60 + em) - (sh * 60 + sm)) / 60))


def readiness(db: Session, term: Term) -> dict[str, Any]:
    """What still has to be set before a run, in the Director's terms."""
    snapshot = latest_snapshot(db, term)
    problems: list[dict[str, str]] = []
    if snapshot is None:
        return {
            "ready": False,
            "problems": [
                {
                    "code": "no_rooms",
                    "message": "Add the lecture halls (Lecture halls tab), or import them from SMARTTT.",
                }
            ],
        }
    rows = {r.id: r for r in db.scalars(select(ClassRow).where(ClassRow.term_id == term.id))}
    offerings = list(db.scalars(select(UnitOffering).where(UnitOffering.term_id == term.id)))
    biggest: dict[str, int] = defaultdict(int)
    for room in snapshot.data["rooms"]:
        if room["status"] == "active":
            biggest[room["room_type"]] = max(biggest[room["room_type"]], room["capacity"])

    for o in offerings:
        if not o.weekly_hours or not o.session_length:
            problems.append(
                {
                    "code": "offering_hours",
                    "entity": o.unit_code,
                    "message": f"{o.unit_code}: set weekly hours and session length.",
                }
            )
        if not o.groups:
            problems.append(
                {
                    "code": "offering_groups",
                    "entity": o.unit_code,
                    "message": f"{o.unit_code}: no groups yet; propose or add them.",
                }
            )
        for g in o.groups:
            if not g.members:
                problems.append(
                    {
                        "code": "group_empty",
                        "entity": o.unit_code,
                        "message": f"{o.unit_code} {g.label or '(whole class)'} has no class rows.",
                    }
                )
            kind = room_type_for(o.unit_code, o.room_type, g.student_count, biggest)
            if g.student_count > biggest.get(kind, 0):
                problems.append(
                    {
                        "code": "group_too_big",
                        "entity": o.unit_code,
                        "message": f"{o.unit_code} {g.label or ''} has {g.student_count} students; the "
                        f"largest {kind.replace('_', ' ')} seats "
                        f"{biggest.get(kind, 0)}.",
                    }
                )
    known_departments = {int(d["id"]) for d in snapshot.data.get("departments") or []}
    for o in offerings:
        if known_departments and o.owning_department_id not in known_departments:
            problems.append(
                {
                    "code": "offering_department",
                    "entity": o.unit_code,
                    "message": f"{o.unit_code}: its department isn't in the Departments list.",
                }
            )
    if not offerings:
        problems.append({"code": "no_units", "message": "Add the units taught this term (Units tab)."})
    used_rows = {link.class_row_id for o in offerings for link in o.class_rows}
    for row_id in used_rows:
        row = rows.get(row_id)
        if row is not None and row.student_count is None:
            problems.append(
                {"code": "row_size", "entity": row.label, "message": f"{row.label}: enter the number of students."}
            )
    return {
        "ready": not problems,
        "problems": problems[:500],
        "problem_count": len(problems),
        "snapshot": snapshot_summary(snapshot),
    }


def class_row_dict(row: ClassRow) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "label": row.label,
        "program_id": row.smarttt_program_id,
        "program_code": row.program_code,
        "department_id": row.department_id,
        "study_year": row.study_year,
        "study_semester": row.study_semester,
        "sub_class": row.sub_class,
        "student_count": row.student_count,
        "unavailable": row.unavailable,
        "mode": row.mode or "regular",
        "from_allocator": row.allocator_ref is not None,
    }


def offering_dict(o: UnitOffering, rows: dict[Any, ClassRow]) -> dict[str, Any]:
    return {
        "id": str(o.id),
        "unit_id": o.smarttt_unit_id,
        "unit_code": o.unit_code,
        "unit_name": o.unit_name,
        "department_id": o.owning_department_id,
        "weekly_hours": o.weekly_hours,
        "session_length": o.session_length,
        "room_type": o.room_type,
        "source": o.source,
        "from_allocator": o.allocator_ref is not None,
        "class_row_ids": [str(link.class_row_id) for link in o.class_rows],
        "class_rows": sorted(rows[link.class_row_id].label for link in o.class_rows if link.class_row_id in rows),
        "groups": [group_dict(g, rows) for g in o.groups],
    }


def group_dict(g: Group, rows: dict[Any, ClassRow]) -> dict[str, Any]:
    return {
        "id": str(g.id),
        "label": g.label,
        "student_count": g.student_count,
        "lecturer_staff_number": g.lecturer_staff_number,
        "lecturer_name": g.lecturer_name,
        "members": [
            {
                "class_row_id": str(m.class_row_id),
                "label": rows[m.class_row_id].label if m.class_row_id in rows else None,
                "students": m.students,
            }
            for m in g.members
        ],
    }
