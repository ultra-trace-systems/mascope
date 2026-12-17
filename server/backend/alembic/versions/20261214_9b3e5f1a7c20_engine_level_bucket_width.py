"""An importing engine's level takes the shared scale's buckets: engine_level widened

The import contract takes an engine's ``engine_level`` on the reference
engine's scale 0.13 verbatim (MAS-1631): Mascope's levels, the two codes it
lacks (2c and 4c), and the scale's two buckets, ``reagent`` and ``NA``, which
are no level. ``reagent`` is seven characters, and the three columns that store
an engine's level held four, the width of a level code.

- ``peak_assignment.engine_level``, ``batch_peak.engine_level`` and
  ``batch_peak_run_anchor.engine_level`` widen from ``VARCHAR(4)`` to
  ``VARCHAR(16)``. Widening a ``VARCHAR`` rewrites no row in Postgres, and no
  stored value changes.

The downgrade narrows them back. A value longer than four characters, a
bucket word, has no place in the narrower column and is set to NULL first:
the row reads as one whose engine stated no level, as before this revision.

Revision ID: 9b3e5f1a7c20
Revises: 5d8f3a1c7e42
Create Date: 2026-12-14 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "9b3e5f1a7c20"
down_revision: Union[str, Sequence[str], None] = "5d8f3a1c7e42"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("peak_assignment", "batch_peak", "batch_peak_run_anchor")


def upgrade() -> None:
    for table in TABLES:
        op.alter_column(
            table,
            "engine_level",
            existing_type=sa.String(length=4),
            type_=sa.String(length=16),
            existing_nullable=True,
        )


def downgrade() -> None:
    for table in TABLES:
        op.execute(
            sa.text(
                f"UPDATE {table} SET engine_level = NULL WHERE length(engine_level) > 4"
            )
        )
        op.alter_column(
            table,
            "engine_level",
            existing_type=sa.String(length=16),
            type_=sa.String(length=4),
            existing_nullable=True,
        )
