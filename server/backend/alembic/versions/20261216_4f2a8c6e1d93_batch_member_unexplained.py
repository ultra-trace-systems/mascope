"""Why a batch member reads no formula: batch_peak_occurrence.unexplained

A run's row without a formula records one reason from a closed list
(``unexplained``, MAS-1651). A batch peak states the same record from its
samples, and its consensus reads members alone, never the ledger rows they
were folded from. So the member keeps its row's reason, as a code:

- ``unexplained``: the reason's code (``unexplained.REASON_CODES``), NULL where
  the row it was folded from read a formula or a role, or records no reason (a
  run from before this revision, or a fold of one). It is the folded row's: a
  batch stage that later gives the member a reading leaves it as it was, so a
  reader checks the member's own reading first.

Nullable with no default, so the column is added without rewriting the table,
the batch ledger's largest. Nothing is backfilled: a member folded before
this revision states no reason until its sample is folded again.

Revision ID: 4f2a8c6e1d93
Revises: 7c4e1b9a3f62
Create Date: 2026-12-16 21:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "4f2a8c6e1d93"
down_revision: Union[str, Sequence[str], None] = "7c4e1b9a3f62"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "batch_peak_occurrence",
        sa.Column("unexplained", sa.SmallInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("batch_peak_occurrence", "unexplained")
