"""The vote's runners-up in the run snapshot: one column

The batch vote ranks the formulas after the consensus and the live anchor
stores them as ``batch_peak.alternatives`` (at most three, each ``{formula,
evidence_share, n}``); the batch peak's card names the first as the runner-up
of a consensus that is not settled.

- ``batch_peak_run_anchor.alternatives`` keeps them as a run left them, so the
  ledger read at an earlier run names both formulas too. Nullable with no
  backfill: an earlier run's runners-up were not kept, and its rows serve
  none.

Revision ID: 5d8f3a1c7e42
Revises: c41e7a9b2d36
Create Date: 2026-12-11 16:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "5d8f3a1c7e42"
down_revision: Union[str, Sequence[str], None] = "c41e7a9b2d36"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "batch_peak_run_anchor",
        sa.Column("alternatives", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("batch_peak_run_anchor", "alternatives")
