"""Proposes one whole-class group per offering; the Director may split it."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RowDemand:
    class_row_id: str
    label: str
    students: int


@dataclass
class ProposedGroup:
    label: str
    members: list[tuple[str, int]]  # (class_row_id, students from that row)

    @property
    def students(self) -> int:
        return sum(n for _row, n in self.members)


def propose(rows: list[RowDemand]) -> list[ProposedGroup]:
    """Keep all class rows taking a unit together, regardless of enrollment."""
    if not rows:
        return []
    return [
        ProposedGroup(label="", members=[(row.class_row_id, row.students) for row in rows]),
    ]
