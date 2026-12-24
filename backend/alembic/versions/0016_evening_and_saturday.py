"""Evening and Saturday teaching: the Director's teaching hours per term, each class row's mode,
and the slot grid widened from Monday-Friday 07:00-19:00 (5 x 12 = 60 slots) to Monday-Saturday
07:00-22:00 (6 x 15 = 90 slots). Stored slots are renumbered: a slot keeps its day and hour.

Revision ID: 0016
Revises: 0015
"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa

from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_HOURS, NEW_HOURS, OLD_SLOTS = 12, 15, 60

HOURS = (
    ("day_start", 7),
    ("day_end", 19),
    ("evening_start", 17),
    ("evening_end", 21),
    ("saturday_start", 8),
    ("saturday_end", 17),
)


def _up(t: int) -> int:
    return (t // OLD_HOURS) * NEW_HOURS + t % OLD_HOURS


def _down(t: int) -> int | None:
    day, hour = divmod(t, NEW_HOURS)
    return day * OLD_HOURS + hour if day < 5 and hour < OLD_HOURS else None


def _load(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _renumber(convert: Any) -> None:
    bind = op.get_bind()

    def slots(values: Any) -> list[int]:
        out = [convert(int(t)) for t in (_load(values) or [])]
        return sorted(t for t in out if t is not None)

    blocked = (
        ("SELECT id, unavailable FROM rooms", "UPDATE rooms SET unavailable = :u WHERE id = :id"),
        ("SELECT id, unavailable FROM class_rows", "UPDATE class_rows SET unavailable = :u WHERE id = :id"),
    )
    for read, write in blocked:
        for row_id, unavailable in bind.execute(sa.text(read)).all():
            if _load(unavailable):
                bind.execute(sa.text(write), {"u": json.dumps(slots(unavailable)), "id": row_id})
    for row_id, start in bind.execute(sa.text("SELECT id, start_slot FROM draft_sessions")).all():
        new = convert(start)
        bind.execute(
            sa.text("UPDATE draft_sessions SET start_slot = :s WHERE id = :id"),
            {"s": new if new is not None else start, "id": row_id},
        )
    for row_id, data in bind.execute(sa.text("SELECT id, data FROM snapshots")).all():
        data = _load(data)
        rooms = (data or {}).get("rooms") or []
        if any(r.get("unavailable") for r in rooms):
            for r in rooms:
                r["unavailable"] = slots(r.get("unavailable"))
            bind.execute(
                sa.text("UPDATE snapshots SET data = :d WHERE id = :id"), {"d": json.dumps(data), "id": row_id}
            )
    for row_id, record in bind.execute(sa.text("SELECT id, record FROM publications WHERE record IS NOT NULL")).all():
        cells = _load(record) or []
        for c in cells:
            if isinstance(c.get("start_slot"), int):
                new = convert(c["start_slot"])
                c["start_slot"] = new if new is not None else c["start_slot"]
        bind.execute(
            sa.text("UPDATE publications SET record = :r WHERE id = :id"), {"r": json.dumps(cells), "id": row_id}
        )


def upgrade() -> None:
    with op.batch_alter_table("terms") as batch:
        for name, default in HOURS:
            batch.add_column(sa.Column(name, sa.Integer(), nullable=False, server_default=str(default)))
    with op.batch_alter_table("class_rows") as batch:
        batch.add_column(sa.Column("mode", sa.String(20), nullable=False, server_default="regular"))
    _renumber(lambda t: _up(t) if 0 <= t < OLD_SLOTS else t)


def downgrade() -> None:
    _renumber(_down)
    with op.batch_alter_table("class_rows") as batch:
        batch.drop_column("mode")
    with op.batch_alter_table("terms") as batch:
        for name, _default in HOURS:
            batch.drop_column(name)
