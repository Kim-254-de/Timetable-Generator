"""
"Import published departments": what departments entered and published in
Smart Attendance's department Teaching page becomes the term's class rows,
units and groups. (It used to come from the separate Timetable Allocator,
in the same shape; `allocator_ref`, `source == "allocator"` and this
module's name are kept from then, so rows imported before keep matching.)

Each department's course becomes a class row, each unit an offering, and
each group a group with its courses' students and its lecturer (by staff
number). Rows imported carry `allocator_ref`, Attendance's id, so
importing again updates them in place and says what changed; a department's
unit or group it no longer has is removed (with its classes in the drafts).
A row entered here with the same label or unit code is taken over.

Departments that haven't published are listed and left as they are: the
Director can generate without them, import them later, and re-solve
keeping the published classes where they are.
"""

from __future__ import annotations

import copy
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import Identity
from app.clients.teaching import TeachingClient
from app.errors import ApiError
from app.models import (
    ClassRow,
    Department,
    DepartmentImport,
    Group,
    GroupClassRow,
    OfferingClassRow,
    Term,
    UnitOffering,
)
from app.services.grouping import remove_group
from app.services.master import FIRST_LOCAL_DEPARTMENT_ID, department_dict
from app.services.problem import EVENING_MODES, lecturer_name_key
from app.services.setup import audit, compact, row_label

ROOM_TYPES = {"lecture_hall", "lab", "seminar"}


def _when(value: str | None) -> datetime | None:
    if not value:
        return None
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _imports(db: Session, term: Term) -> dict[str, DepartmentImport]:
    return {
        i.department_code: i for i in db.scalars(select(DepartmentImport).where(DepartmentImport.term_id == term.id))
    }


def status(db: Session, teaching: TeachingClient, term: Term) -> dict[str, Any]:
    """Each department: published or not yet, when, and whether its latest publish is imported."""
    data = teaching.submissions(str(term.id))
    imported = _imports(db, term)
    rows: list[dict[str, Any]] = []
    for d in data.get("published") or []:
        last = imported.get(d["code"])
        published_at = _when(d["published_at"])
        rows.append(
            {
                "code": d["code"],
                "name": d["name"],
                "published": True,
                "published_at": d["published_at"],
                "published_by": d.get("published_by"),
                "units": len(d.get("units") or []),
                "imported_at": last.imported_at.isoformat() if last else None,
                "needs_import": last is None or (published_at is not None and _aware(last.published_at) < published_at),
            }
        )
    for d in data.get("not_published") or []:
        last = imported.get(d["code"])
        rows.append(
            {
                "code": d["code"],
                "name": d["name"],
                "published": False,
                "reopened_at": d.get("reopened_at"),
                "last_published_at": d.get("last_published_at"),
                "changed_units": d.get("changed_units") or [],
                "imported_at": last.imported_at.isoformat() if last else None,
                "needs_import": False,
            }
        )
    rows.sort(key=lambda r: (not r["published"], r["name"]))
    return {
        "departments": rows,
        "published": sum(1 for r in rows if r["published"]),
        "not_published": sum(1 for r in rows if not r["published"]),
        "needs_import": sum(1 for r in rows if r["needs_import"]),
    }


def _department(db: Session, identity: Identity, code: str, name: str) -> Department:
    """The department with this code (spacing and case ignored), added to the Departments list if new."""
    found = next((d for d in db.scalars(select(Department)) if compact(d.code) == compact(code)), None)
    if found is not None:
        return found
    next_id = max(int(db.scalar(select(func.max(Department.id))) or 0) + 1, FIRST_LOCAL_DEPARTMENT_ID)
    d = Department(id=next_id, code=code, name=name or code)
    db.add(d)
    db.flush()
    audit(db, identity, "department.create", "department", str(d.id), None, department_dict(d))
    return d


class _Changes:
    def __init__(self) -> None:
        self.by_department: dict[str, dict[str, list[str]]] = {}
        self.class_rows: dict[str, list[str]] = {"added": [], "changed": [], "removed": []}

    def note(self, department: str, kind: str, what: str) -> None:
        self.by_department.setdefault(department, {"added": [], "changed": [], "removed": []})[kind].append(what)


def _set(obj: Any, values: dict[str, Any]) -> bool:
    """Sets the attributes that differ; True when anything did."""
    changed = False
    for key, value in values.items():
        if getattr(obj, key) != value:
            setattr(obj, key, value)
            changed = True
    return changed


def upsert_class_rows(
    db: Session,
    identity: Identity,
    term: Term,
    courses: list[dict[str, Any]],
    departments: dict[str, Department],
    changes: dict[str, list[str]],
) -> dict[str, ClassRow]:
    """
    Attendance's courses as the term's class rows, by course id. Departments may list the
    same class for their own units (BCOM Y1S2 on Business's list and on Computer Science's):
    a label is one class row, with the higher of the numbers they give, owned by the
    department giving it (by Attendance's id, else the label, so importing again matches it).
    """
    term_rows = list(db.scalars(select(ClassRow).where(ClassRow.term_id == term.id)))
    by_ref = {r.allocator_ref: r for r in term_rows if r.allocator_ref}
    by_label = {compact(r.label): r for r in term_rows}
    same: dict[str, list[dict[str, Any]]] = {}
    for c in courses:
        label = row_label(c["programme"], int(c["year"]), int(c["semester"]), c.get("sub_class") or "")
        same.setdefault(compact(label), []).append({**c, "_label": label})
    rows: dict[str, ClassRow] = {}
    for listed in same.values():
        # The department giving the most students owns the row; ties go by department code.
        c = sorted(listed, key=lambda x: (-int(x["students"]), x["department_code"], x["id"]))[0]
        owner = departments.get(c["department_code"]) or _department(
            db, identity, c["department_code"], c["department_code"]
        )
        label = c["_label"]
        row = next((by_ref[x["id"]] for x in listed if x["id"] in by_ref), None) or by_label.get(compact(label))
        values = {
            "program_code": c["programme"],
            "study_year": int(c["year"]),
            "study_semester": int(c["semester"]),
            "sub_class": c.get("sub_class") or "",
            "label": label,
            "student_count": max(int(x["students"]) for x in listed),
            "department_id": owner.id,
            "allocator_ref": c["id"],
            # Marked evening (or weekend) by any department listing it: its classes go in the evening copy.
            "mode": next((x["mode"] for x in listed if x.get("mode") in EVENING_MODES), c.get("mode") or "regular"),
        }
        # Another row holding this course's id (a label changed since) gives it up.
        holder = by_ref.get(c["id"])
        if holder is not None and holder is not row:
            holder.allocator_ref = None
            db.flush()
        # A class known from the master timetable with no number yet doesn't wipe the number the row has.
        if row is not None and not values["student_count"]:
            values["student_count"] = row.student_count
        if row is None:
            row = ClassRow(term_id=term.id, unavailable=[], **values)
            db.add(row)
            changes["added"].append(label)
        elif _set(row, values):
            changes["changed"].append(label)
        by_label[compact(label)] = row
        by_ref[c["id"]] = row
        for x in listed:
            rows[x["id"]] = row
    db.flush()
    return rows


def _lecturer_keys(g: dict[str, Any]) -> list[str]:
    """How a group's lecturer is known: by staff number, and by name without title or (FT)/(PT)."""
    lecturer = g.get("lecturer") or {}
    keys = []
    staff = (lecturer.get("staff_number") or "").strip().upper()
    if staff:
        keys.append(f"staff:{staff}")
    name = lecturer_name_key(lecturer.get("name"))
    if name:
        keys.append(f"name:{name}")
    return keys


def _title_words(title: str) -> set[str]:
    words = (w.removesuffix("s") for w in re.split(r"[^a-z]+", title.lower()))
    return {w for w in words if len(w) > 2 and w not in ("and", "the")}


def same_title(a: str, b: str) -> bool:
    """Close enough to be one unit: 'System analysis and design' is 'Systems Analysis and Design'."""
    x, y = _title_words(a), _title_words(b)
    if not x or not y:
        return True
    return len(x & y) / min(len(x), len(y)) >= 0.6


def merge_common_groups(published: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    The same unit with the same lecturer in several departments' lists is one class (a common
    unit, e.g. COSC 103 for Computer Science's and Business's students): the groups become one,
    kept in the department whose group has the most students (ties by department code), with all
    their courses, so it is timetabled once, in one room for all of them. A department whose unit
    has no group left doesn't import that unit. Groups without a lecturer are never merged; nor
    are two groups of one department (it split them on purpose). Changes `published` in place;
    returns what was merged.
    """
    entries: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for d in published:
        for u in d.get("units") or []:
            for g in u.get("groups") or []:
                if _lecturer_keys(g):
                    entries.append((d["code"], u, g))
    # Entries of one unit whose lecturers share a staff number or a name are one lecturer.
    parent = list(range(len(entries)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    # One code can stand for two units ("DIIT 0275" for two titles): only the same unit merges.
    seen: dict[tuple[str, str], list[int]] = {}
    for i, (_code, u, g) in enumerate(entries):
        for key in _lecturer_keys(g):
            k = (compact(u["code"]), key)
            for j in seen.get(k, []):
                if same_title(entries[j][1].get("title") or "", u.get("title") or ""):
                    parent[find(i)] = find(j)
            seen.setdefault(k, []).append(i)
    sets: dict[int, list[int]] = {}
    for i in range(len(entries)):
        sets.setdefault(find(i), []).append(i)

    merged: list[dict[str, Any]] = []
    gone: set[int] = set()
    for members in sets.values():
        if len({entries[i][0] for i in members}) < 2:
            continue

        def size(i: int) -> int:
            return sum(int(m["students"]) for m in entries[i][2]["members"])

        host_i = sorted(members, key=lambda i: (-size(i), entries[i][0]))[0]
        host_code, host_unit, host_group = entries[host_i]
        departments = [host_code]
        for i in members:
            code, u, g = entries[i]
            if code == host_code:
                continue
            have = {m["course_id"] for m in host_group["members"]}
            host_group["members"] = host_group["members"] + [m for m in g["members"] if m["course_id"] not in have]
            host_unit["course_ids"] = list(dict.fromkeys([*host_unit.get("course_ids", []), *u.get("course_ids", [])]))
            gone.add(id(g))
            # The lecturer as the department knowing their staff number names them.
            if not ((host_group.get("lecturer") or {}).get("staff_number")) and (g.get("lecturer") or {}).get(
                "staff_number"
            ):
                host_group["lecturer"] = g["lecturer"]
            if code not in departments:
                departments.append(code)
        merged.append(
            {
                "unit": host_unit["code"],
                "lecturer": (host_group.get("lecturer") or {}).get("name") or "",
                "kept_in": host_code,
                "departments": sorted(departments),
            }
        )
    if gone:
        for d in published:
            for u in d.get("units") or []:
                u["groups"] = [g for g in u.get("groups") or [] if id(g) not in gone]
            d["units"] = [u for u in d.get("units") or [] if u["groups"]]
    return sorted(merged, key=lambda m: (m["unit"], m["kept_in"]))


# How a subject is spelled in combination programme codes (BED.GEOG/HIST), and the unit-code letters
# that name one (MATH 242 is a Mathematics unit, BOTA 322 a Biology one).
_SUBJECT = {
    "GEO": "GEOG",
    "ENGL": "ENG",
    "LITT": "LIT",
    "PHY": "PHYS",
    "PHYC": "PHYS",
    "AGR": "AGRI",
    "BIOL": "BIO",
    "HOSC": "HMSC",
}
_UNIT_SUBJECT = {
    "MATH": "MATH",
    "STAT": "MATH",
    "GEOG": "GEOG",
    "HIST": "HIST",
    "RELI": "RELI",
    "KISW": "KISW",
    "ENGL": "ENG",
    "LITT": "LIT",
    "PESP": "PE",
    "BCOM": "BUST",
    "BUST": "BUST",
    "HOSC": "HMSC",
    "COSC": "COMP",
    "GERM": "GERM",
    "FREN": "FREN",
    "MUSC": "MUSC",
    "BOTA": "BIO",
    "ZOOL": "BIO",
    "BIOL": "BIO",
    "CHEM": "CHEM",
    "PHYS": "PHYS",
    "AGEC": "AGRI",
    "AGEN": "AGRI",
    "AGSC": "AGRI",
    "ANSC": "AGRI",
    "HORT": "AGRI",
    "CRPS": "AGRI",
}
_COMBINATION = re.compile(r"^\s*BED\s*\.\s*([A-Z]+)\s*/\s*([A-Z]+)\s*$", re.I)
_BED_GROUP = re.compile(r"BACHELOR\s+OF\s+EDUCATION\s*\(?\s*(ARTS|SCIENCE)|^\s*BED\s*\.?\s*(ARTS|SCI)", re.I)


def _combination_subjects(row: ClassRow) -> set[str] | None:
    m = _COMBINATION.match(row.program_code or "")
    return {_SUBJECT.get(x.upper(), x.upper()) for x in m.groups()} if m else None


def combination_rows(rows: dict[str, ClassRow]) -> dict[uuid.UUID, list[ClassRow]]:
    """
    A B.Ed group a department lists by its letter only ("BACHELOR OF EDUCATION (SCIENCE) Y3S2 (C)",
    as a servicing department does) stands for the subject-combination classes Education lists for
    that letter (BED.MATH/PHYS Y3S2 (C), BED.MATH/CHEM Y3S2 (C)): the same students. By the
    letter-only row's id, those rows; rows with no combination class are left out.
    """
    combos: dict[tuple[int, int, str], list[ClassRow]] = {}
    for row in {r.id: r for r in rows.values()}.values():
        if row.sub_class and _combination_subjects(row) is not None:
            combos.setdefault((row.study_year, row.study_semester, compact(row.sub_class)), []).append(row)
    out: dict[uuid.UUID, list[ClassRow]] = {}
    for row in rows.values():
        if not row.sub_class or "/" in (row.program_code or "") or not _BED_GROUP.search(row.program_code or ""):
            continue
        found = combos.get((row.study_year, row.study_semester, compact(row.sub_class)))
        if found:
            out[row.id] = sorted(found, key=lambda r: r.label)
    return out


def _for_unit(found: list[ClassRow], unit_code: str) -> list[ClassRow]:
    """
    Of a group's combination classes, those taking the unit's subject. None when the unit names no
    subject, or none of them takes it: Arts and Science may use the same letter, so the group is
    then left as its own class rather than given to students who may not be its own.
    """
    subject = _UNIT_SUBJECT.get(compact(unit_code)[:4])
    return [r for r in found if subject in (_combination_subjects(r) or set())] if subject else []


def import_departments(db: Session, teaching: TeachingClient, identity: Identity, term: Term) -> dict[str, Any]:
    data = teaching.submissions(str(term.id))
    published = copy.deepcopy(list(data.get("published") or []))
    if not published:
        raise ApiError(409, "NOTHING_PUBLISHED", "No department has published its teaching for this term yet.")
    changes = _Changes()
    departments: dict[str, Department] = {}
    for d in published:
        departments[d["code"]] = _department(db, identity, d["code"], d["name"])

    # Class rows, from every course the published units take (any department's).
    rows = upsert_class_rows(db, identity, term, data.get("courses") or [], departments, changes.class_rows)
    combinations = combination_rows(rows)
    # A common unit (same unit, same lecturer) listed by several departments is one class.
    merged = merge_common_groups(published)

    offerings = list(db.scalars(select(UnitOffering).where(UnitOffering.term_id == term.id)))
    offering_by_ref = {o.allocator_ref: o for o in offerings if o.allocator_ref}
    # Only a unit entered here by hand is taken over by code: two departments may each list COSC 103.
    offering_by_code = {compact(o.unit_code): o for o in offerings if not o.allocator_ref}
    for d in published:
        dept = departments[d["code"]]
        kept: set[uuid.UUID] = set()
        for u in d.get("units") or []:
            offering, what = _import_unit(db, term, dept, u, rows, offering_by_ref, offering_by_code, combinations)
            kept.add(offering.id)
            if what:
                changes.note(d["code"], what, u["code"])
        for o in offerings:
            if o.allocator_ref and o.owning_department_id == dept.id and o.id not in kept:
                for group in list(o.groups):
                    remove_group(db, o, group)
                db.delete(o)
                changes.note(d["code"], "removed", o.unit_code)
        db.flush()
        record = db.scalar(
            select(DepartmentImport).where(
                DepartmentImport.term_id == term.id, DepartmentImport.department_code == d["code"]
            )
        )
        if record is None:
            record = DepartmentImport(term_id=term.id, department_code=d["code"])
            db.add(record)
        record.published_at = _when(d["published_at"]) or datetime.now(UTC)
        record.imported_at = datetime.now(UTC)
        record.imported_by = identity.actor
        record.changes = changes.by_department.get(d["code"], {"added": [], "changed": [], "removed": []})

    # A published department's course it no longer has, and no unit takes, goes.
    published_ids = {dept.id for dept in departments.values()}
    used = set(db.scalars(select(OfferingClassRow.class_row_id)))
    for row in db.scalars(select(ClassRow).where(ClassRow.term_id == term.id, ClassRow.allocator_ref.is_not(None))):
        if row.department_id in published_ids and row.allocator_ref not in rows and row.id not in used:
            changes.class_rows["removed"].append(row.label)
            db.delete(row)
    summary = {
        "departments": [d["code"] for d in published],
        "class_rows": changes.class_rows,
        "units": changes.by_department,
        "merged": merged,
    }
    audit(db, identity, "allocator.import", "term", str(term.id), None, summary)
    db.commit()
    return {
        **summary,
        "not_published": [{"code": d["code"], "name": d["name"]} for d in data.get("not_published") or []],
    }


def _import_unit(
    db: Session,
    term: Term,
    dept: Department,
    u: dict[str, Any],
    rows: dict[str, ClassRow],
    by_ref: dict[str, UnitOffering],
    by_code: dict[str, UnitOffering],
    combinations: dict[uuid.UUID, list[ClassRow]] | None = None,
) -> tuple[UnitOffering, str | None]:
    """Creates or updates one offering and its groups; says whether it was 'added', 'changed' or neither."""
    offering = by_ref.get(u["id"]) or by_code.get(compact(u["code"]))
    room_type = u["room_type"] if u["room_type"] in ROOM_TYPES else "lecture_hall"
    values = {
        "unit_code": u["code"],
        "unit_name": u["title"],
        "owning_department_id": dept.id,
        # Teaching hours are the same for every unit, whatever its credit factor (user's rule,
        # 2026-12-19): one class a week of the term's class length (3 hours by default).
        "weekly_hours": term.default_session_length,
        "session_length": term.default_session_length,
        "room_type": room_type,
        "source": "allocator",
        "allocator_ref": u["id"],
    }
    what: str | None = None
    if offering is None:
        offering = UnitOffering(term_id=term.id, **values)
        db.add(offering)
        what = "added"
    elif _set(offering, values):
        what = "changed"
    by_ref[u["id"]] = offering
    by_code.pop(compact(u["code"]), None)

    combinations = combinations or {}

    def as_rows(course_id: str) -> list[ClassRow]:
        # A letter-only B.Ed group is its combination classes taking this unit's subject.
        row = rows[course_id]
        taking = _for_unit(combinations.get(row.id) or [], u["code"])
        return taking or [row]

    row_ids = list(dict.fromkeys(r.id for c in u.get("course_ids") or [] if c in rows for r in as_rows(c)))
    if sorted(link.class_row_id for link in offering.class_rows) != sorted(row_ids):
        offering.class_rows = [OfferingClassRow(class_row_id=i) for i in row_ids]
        what = what or "changed"
    db.flush()

    existing_by_ref = {g.allocator_ref: g for g in offering.groups if g.allocator_ref}
    existing_by_label = {g.label: g for g in offering.groups}
    kept: set[uuid.UUID] = set()
    for g in u.get("groups") or []:
        group = existing_by_ref.get(g["id"]) or existing_by_label.get(g["label"])
        lecturer = g.get("lecturer") or {}
        staff = (lecturer.get("staff_number") or "").strip().upper() or None
        values = {
            "label": g["label"],
            "allocator_ref": g["id"],
            "lecturer_staff_number": staff,
            "lecturer_name": lecturer.get("name") or "",
            "lecture_hours": g.get("lecture_hours"),
            "practical_hours": g.get("practical_hours"),
            "cf_hours": g.get("cf_hours"),
        }
        # Two departments' courses of one class are one class row: it sits once, with the larger number.
        by_row: dict[uuid.UUID, int] = {}
        # A class's "choose one" elective list for this unit (its units may meet at one time for it).
        elective: dict[uuid.UUID, str | None] = {}
        for m in g["members"]:
            if m["course_id"] in rows:
                targets = as_rows(m["course_id"])
                n = int(m["students"])
                # The group's students shared evenly over its combination classes, adding up.
                for i, row in enumerate(targets):
                    share = n // len(targets) + (1 if i < n % len(targets) else 0)
                    by_row[row.id] = max(by_row.get(row.id, 0), share)
                    # A row two departments' classes share takes the unit from a list only when both say so.
                    listed = (m.get("elective") or None) and str(m["elective"])[:200]
                    elective[row.id] = listed if elective.get(row.id, listed) == listed else None
        members = sorted((row_id, n, elective.get(row_id)) for row_id, n in by_row.items())
        if group is None:
            group = Group(**values)
            offering.groups.append(group)
            what = what or "changed"
        elif _set(group, values):
            what = what or "changed"
        if sorted((m.class_row_id, m.students, m.elective) for m in group.members) != members:
            group.members = [GroupClassRow(class_row_id=row_id, students=n, elective=e) for row_id, n, e in members]
            what = what or "changed"
        db.flush()
        kept.add(group.id)
    for group in list(offering.groups):
        if group.id not in kept:
            remove_group(db, offering, group)
            what = what or "changed"
    return offering, what
