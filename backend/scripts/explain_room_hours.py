"""
Read-only: where a run's room hours come from (precheck H1).

Rebuilds the solver problem of a run exactly as the worker does and prints the
hours it needs against the hours the rooms offer, split by timetable copy,
department, kind of class, recorded student count (informational), unit and
class row. Writes nothing.

On the server, from the folder of vm-app's compose.yml (nothing to copy into the image):

    docker compose exec -T generator-api python - < explain_room_hours.py              # latest failed full run
    docker compose exec -T generator-api python - <run-id> < explain_room_hours.py
    docker compose exec -T generator-api python - <run-id> --room-type lab < explain_room_hours.py
"""

from __future__ import annotations

import argparse
import sys
import uuid
from collections import Counter, defaultdict

from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Department, Room, Run, RunMode, RunStatus, Snapshot, Term
from app.services.problem import build_problem
from app.solver.model import EVENING, Weights


def table(title: str, rows: list[tuple[str, int]], total: int, limit: int = 25) -> None:
    print(f"\n== {title}")
    for name, hours in rows[:limit]:
        share = 100 * hours / total if total else 0
        print(f"  {hours:6d} h  {share:5.1f}%  {name}")
    if len(rows) > limit:
        rest = sum(h for _, h in rows[limit:])
        print(f"  {rest:6d} h  {100 * rest / total if total else 0:5.1f}%  ({len(rows) - limit} more)")


def band(n: int) -> str:
    for hi, name in ((0, "0 students"), (9, "1-9"), (29, "10-29"), (59, "30-59"), (119, "60-119"), (249, "120-249")):
        if n <= hi:
            return name
    return "250+"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id", nargs="?")
    ap.add_argument("--room-type", default="lecture_hall")
    ap.add_argument("--rooms", action="store_true", help="list the Rooms page: type, size, active")
    ap.add_argument("--unit", action="append", default=[], help="list this unit's groups and members")
    args = ap.parse_args()

    db = get_sessionmaker()()
    if args.rooms:
        rooms = list(db.scalars(select(Room).order_by(Room.room_type, Room.capacity)))
        print(f"== Rooms page: {len(rooms)} rooms")
        kinds: Counter[str] = Counter()
        for r in rooms:
            kinds[f"{r.room_type:14s} {'active' if r.active else 'INACTIVE'}  {band(r.capacity)} seats"] += 1
        for k, n in sorted(kinds.items()):
            print(f"  {n:4d}  {k}")
        print("== Every room (type, seats, active, building, hours blocked)")
        for r in rooms:
            print(
                f"  {r.code:16s} {r.room_type:14s} {r.capacity:5d}  {'active' if r.active else 'INACTIVE':8s} "
                f"{r.building[:30]:30s} {len(r.unavailable or [])}"
            )
        return 0
    if args.run_id:
        run = db.get(Run, uuid.UUID(args.run_id))
    else:
        run = db.scalars(
            select(Run)
            .where(Run.mode == RunMode.FULL, Run.status == RunStatus.FAILED)
            .order_by(Run.created_at.desc())
            .limit(1)
        ).first()
    if run is None:
        print("No such run.")
        return 1
    term = db.get(Term, run.term_id)
    snapshot = db.get(Snapshot, run.snapshot_id)
    built = build_problem(db, term, snapshot, Weights.from_dict(run.weights), run.mode, None)
    problem = built.problem
    print(f"Run {run.id}  {run.mode}  {run.status}  created {run.created_at:%Y-%m-%d %H:%M}  snapshot {snapshot.id}")
    print(
        f"Sessions in the problem: {len(problem.sessions)} "
        f"({sum(s.length for s in problem.sessions)} h, all room types)"
    )

    rt = args.room_type
    sessions = [s for s in problem.sessions if s.room_type == rt]
    need = sum(s.length for s in sessions)
    rooms = [r for r in problem.rooms if r.room_type == rt]

    # Supply, per copy of the timetable: a regular class can only use the day hours,
    # an evening one only evenings and Saturday.
    kinds = {(s.schedule, s.part) for s in sessions}
    day = problem.window("regular")
    eve: frozenset[int] = frozenset()
    for sched, part in kinds:
        if sched == EVENING:
            eve |= problem.window(sched, part)
    print(f"\n== Supply: {len(rooms)} rooms of type {rt}")
    print(f"  day hours a week per room: {len(day)}, evening/Saturday hours: {len(eve)}")
    day_have = sum(len(day - r.unavailable) for r in rooms)
    eve_have = sum(len(eve - r.unavailable) for r in rooms)
    blocked = sum(len((day | eve) & r.unavailable) for r in rooms)
    print(
        f"  offered: day {day_have} h, evening {eve_have} h, total {day_have + eve_have} h "
        f"({blocked} h taken away by rooms' unavailable hours)"
    )
    other = Counter(r.room_type for r in problem.rooms if r.room_type != rt)
    if other:
        print(f"  other room types: {dict(other)}")
    no_rooms = [r for r in rooms if len(day - r.unavailable) == 0]
    if no_rooms:
        print(f"  {len(no_rooms)} {rt} rooms have NO free day hours: {', '.join(r.code for r in no_rooms[:15])}")

    day_need = sum(s.length for s in sessions if s.schedule != EVENING)
    eve_need = need - day_need
    print("\n== Need against supply, per copy")
    print(
        f"  regular (day): need {day_need} h, have {day_have} h  -> "
        f"{'SHORT ' + str(day_need - day_have) if day_need > day_have else 'fits'}"
    )
    print(
        f"  evening/Sat:   need {eve_need} h, have {eve_have} h  -> "
        f"{'SHORT ' + str(eve_need - eve_have) if eve_need > eve_have else 'fits'}"
    )

    depts = {d["id"]: d.get("name") or d.get("code") or str(d["id"]) for d in snapshot.data.get("departments", [])}
    depts.update({d.id: f"{d.code} {d.name}" for d in db.scalars(select(Department))})
    by_dept: Counter[str] = Counter()
    by_kind: Counter[str] = Counter()
    by_band: Counter[str] = Counter()
    by_unit: Counter[str] = Counter()
    by_row: Counter[str] = Counter()
    by_source: Counter[str] = Counter()
    unit_offerings: dict[str, set[str]] = defaultdict(set)
    for s in sessions:
        off = built.offerings[s.key]
        grp = built.groups[s.key]
        rows = [built.rows[uuid.UUID(r)] for r in s.class_row_ids if uuid.UUID(r) in built.rows]
        by_dept[f"[{s.department_id}] " + depts.get(s.department_id, "?")] += s.length
        sub = any(r.sub_class for r in rows)
        kind = ("evening " if s.schedule == EVENING else "regular ") + (
            "sub-class (option/elective)" if sub else "whole class"
        )
        if s.students == 0:
            kind += ", 0 students"
        by_kind[kind] += s.length
        by_band[band(s.students)] += s.length
        by_unit[f"{off.unit_code} {off.unit_name[:40]} ({off.weekly_hours} h/wk x {len(off.groups)} groups)"] += (
            s.length
        )
        by_source[off.source] += s.length
        unit_offerings[off.unit_code.replace(" ", "").upper()].add(str(off.id))
        for r in rows:
            by_row[r.label] += s.length
        _ = grp

    table("By kind of class", by_kind.most_common(), need)
    table("By recorded student count (informational)", sorted(by_band.items(), key=lambda kv: -kv[1]), need)
    table("By department", by_dept.most_common(), need, 40)
    table("By where the unit came from", by_source.most_common(), need)
    table("Units taking the most hours", by_unit.most_common(), need, 30)
    table("Class rows with the most hours (a session shared by rows counts for each)", by_row.most_common(), need, 20)

    dupes = {code: ids for code, ids in unit_offerings.items() if len(ids) > 1}
    print(f"\n== Unit codes appearing as more than one offering: {len(dupes)}")
    for code, ids in sorted(dupes.items())[:30]:
        print(f"  {code}: {len(ids)} offerings")

    for want in args.unit:
        key = want.replace(" ", "").upper()
        print(f"\n== Unit {want}")
        seen: set[str] = set()
        for s in sessions:
            off = built.offerings[s.key]
            if off.unit_code.replace(" ", "").upper() != key:
                continue
            grp = built.groups[s.key]
            if str(grp.id) in seen:
                continue
            seen.add(str(grp.id))
            members = ", ".join(
                f"{built.rows[m.class_row_id].label if m.class_row_id in built.rows else m.class_row_id}={m.students}"
                for m in grp.members
            )
            print(
                f"  [{off.unit_name[:30]} / {depts.get(off.owning_department_id, off.owning_department_id)}] "
                f"group '{grp.label}' {s.students} st, lecturer '{grp.lecturer_name}': {members}"
            )
        print(f"  {len(seen)} groups")

    weird = [s for s in sessions if s.length > 3]
    if weird:
        print(f"\n== {len(weird)} sessions longer than 3 h, e.g. {', '.join(s.label for s in weird[:10])}")
    db.rollback()
    return 0


if __name__ == "__main__":
    sys.exit(main())
