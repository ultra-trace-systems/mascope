"""Whether a batch member's own target was read: batch_peak_occurrence.target_read

Since ``9c4e7a2b5d18`` a batch member keeps the target compound its own sample
matched (``target_compound_id``). NULL there read three ways: a member folded
before that column, a member folded since whose own peak matched no target,
and a member a batch stage, a pin or an import re-pointed. The readers took
all three off the member's registry entry, so a member that matched no target
still showed the compound another member brought, and counted as it in the
batch peak's consensus (MAS-1218).

- ``batch_peak_occurrence.target_read`` says the member's own target, None
  included, is what its sample matched: the fold writes it true on every
  member it writes. ``NOT NULL DEFAULT false``, which Postgres adds without
  rewriting the table, the batch ledger's largest.
- Nothing is backfilled and nothing re-folded: every member already there
  reads false, so the readers answer it off its registry entry as before,
  until its sample folds again.

Revision ID: d81f3a6c4e27
Revises: 7c4e1b9a3f62
Create Date: 2027-01-01 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "d81f3a6c4e27"
down_revision: Union[str, Sequence[str], None] = "7c4e1b9a3f62"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "batch_peak_occurrence",
        sa.Column(
            "target_read",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("batch_peak_occurrence", "target_read")
