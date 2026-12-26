"""A class row's "choose one" elective list on its place in a group: the department's allocation
lists the electives ("PHYSICS OPTION ... ELECTIVES: CHOOSE ONE") and each student takes one, so the
list's units may meet at one time for that class row (rule H2).

Revision ID: 0017
Revises: 0016
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("group_class_rows", sa.Column("elective", sa.String(200), nullable=True))


def downgrade() -> None:
    op.drop_column("group_class_rows", "elective")
