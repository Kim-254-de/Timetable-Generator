"""
Lecturers named after the timetable (user's decision, 2026-12-19): the timetable is generated
with classes whose lecturer isn't known yet, and when a department names one in Smart
Attendance the Generator takes it in on its own, without the Director importing or solving again.

Smart Attendance calls `POST /api/integrations/attendance/terms/{id}/lecturers` after a
department publishes or names a group's lecturer. Each imported group's lecturer is set from
what the departments have published (staff number and name; a group whose department's copy
was merged into another department's common class takes that one's). When the term has a
published version and a class in it got a different lecturer, a new version is recorded and sent
to SMARTTT: the same days, times and rooms, with the new lecturers, so students and lecturers see
them in the app and Smart Attendance lets the lecturer open the class. Nothing moves.

A lecturer now named for two classes at the same time is reported (`clashes`), not fixed: the
Director re-solves when convenient, and the solver keeps a lecturer to one class at a time (H13).
"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import Identity
from app.clients.smarttt import SmartttClient, SmartttMisconfigured, SmartttRefused, SmartttUnavailable
from app.clients.teaching import TeachingClient
from app.models import Draft, Group, Publication, Term, UnitOffering
from app.services.allocator_import import merge_common_groups
from app.services.drafts import NO_TERM_DATES, _built, _send, _smarttt_can_place
from app.services.setup import audit

ACTOR = "Smart Attendance (lecturers named by departments)"
# Who the audit log names: the departments, through Smart Attendance, not a signed-in person.
SYSTEM = Identity(
    account_id="smart-attendance",
    full_name=ACTOR,
    email="",
    university_id=None,
    timetabling_office=False,
    session_id="",
)


def _who(staff: str | None, name: str | None) -> str:
    return f"staff:{staff.strip().upper()}" if staff and staff.strip() else f"name:{(name or '').strip().lower()}"


def _clashes(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Classes one lecturer would teach at the same time in this version."""
    by_lecturer: dict[str, list[dict[str, Any]]] = {}
    for s in sessions:
        if not (s.get("lecturer_staff_number") or s.get("lecturer_name")):
            continue
        by_lecturer.setdefault(_who(s.get("lecturer_staff_number"), s.get("lecturer_name")), []).append(s)
    found = []
    for classes in by_lecturer.values():
        for i, a in enumerate(classes):
            for b in classes[i + 1 :]:
                if (
                    a["day_of_week"] == b["day_of_week"]
                    and a["start_time"] < b["end_time"]
                    and b["start_time"] < a["end_time"]
                ):
                    found.append(
                        {
                            "lecturer": a.get("lecturer_name") or a.get("lecturer_staff_number") or "",
                            "day_of_week": a["day_of_week"],
                            "classes": sorted(
                                f"{x['unit_code']}{' ' + x['group_label'] if x.get('group_label') else ''} "
                                f"{x['start_time']}-{x['end_time']}"
                                for x in (a, b)
                            ),
                        }
                    )
    return found


def refresh(db: Session, teaching: TeachingClient, smarttt: SmartttClient, term: Term) -> dict[str, Any]:
    published = copy.deepcopy(list(teaching.submissions(str(term.id)).get("published") or []))
    merge_common_groups(published)
    groups = {
        g.allocator_ref: g
        for g in db.scalars(
            select(Group)
            .join(UnitOffering, Group.offering_id == UnitOffering.id)
            .where(UnitOffering.term_id == term.id)
        )
        if g.allocator_ref
    }
    named: list[str] = []
    for d in published:
        for u in d.get("units") or []:
            for g in u.get("groups") or []:
                group = groups.get(g["id"])
                if group is None:
                    continue
                lecturer = g.get("lecturer") or {}
                staff = (lecturer.get("staff_number") or "").strip().upper() or None
                name = lecturer.get("name") or ""
                if (group.lecturer_staff_number, group.lecturer_name or "") != (staff, name):
                    group.lecturer_staff_number = staff
                    group.lecturer_name = name
                    named.append(f"{u['code']}{' ' + g['label'] if g.get('label') else ''}")
    db.flush()
    result: dict[str, Any] = {"updated": sorted(named), "version": None, "smarttt": None, "clashes": []}
    if not named:
        db.commit()
        return result

    latest = db.scalar(
        select(Publication).where(Publication.term_id == term.id).order_by(Publication.version.desc()).limit(1)
    )
    if latest is not None and latest.payload is not None:
        draft = db.get(Draft, latest.draft_id)
        # The published draft's session keys, to its groups as they are now.
        built = _built(db, draft) if draft is not None else None
        payload = copy.deepcopy(latest.payload)
        changed = False
        for s in payload.get("sessions") or []:
            group = built.groups.get(s["key"]) if built is not None else None
            if group is None:
                continue
            staff, name = group.lecturer_staff_number, group.lecturer_name or None
            if (s.get("lecturer_staff_number"), s.get("lecturer_name")) != (staff, name):
                s["lecturer_staff_number"], s["lecturer_name"] = staff, name
                changed = True
        if changed:
            version = latest.version + 1
            payload["version"] = version
            payload["published_by"] = ACTOR
            payload["replace_unpublished"] = False
            record = copy.deepcopy(latest.record) if latest.record is not None else None
            lecturer_of = {s["key"]: s.get("lecturer_name") or "" for s in payload["sessions"]}
            for cell in record or []:
                if cell.get("key") in lecturer_of:
                    cell["lecturer"] = lecturer_of[cell["key"]]
            try:
                response = (
                    _send(db, smarttt, term, payload)
                    if _smarttt_can_place(term)
                    else {"sent": False, "reason": NO_TERM_DATES}
                )
            except (SmartttUnavailable, SmartttMisconfigured) as down:
                response = {
                    "sent": False,
                    "reason": getattr(down, "message", None) or str(down) or "SMARTTT unavailable.",
                }
            except SmartttRefused as refused:
                response = None
                result["smarttt"] = {"sent": False, "refused": refused.code}
            if response is not None:
                db.add(
                    Publication(
                        term_id=term.id,
                        version=version,
                        draft_id=latest.draft_id,
                        published_by=ACTOR,
                        smarttt_response=response,
                        payload=payload,
                        record=record,
                    )
                )
                result["version"] = version
                result["smarttt"] = {"sent": bool(response.get("sent", True)), "reason": response.get("reason")}
            result["clashes"] = _clashes(payload["sessions"])
    audit(db, SYSTEM, "lecturers.refresh", "term", str(term.id), None, result)
    db.commit()
    return result
