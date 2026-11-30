"""A batch member's identification level: batch_peak_occurrence.level

The ingest fold and a pass of the batch stages both state an identification
level of every reading they judge. A sample with no run of its own has no
``peak_assignment`` row to keep it on, so it was dropped (MAS-1343). The plan
owner's call (MAS-1353): it lives on the member row, and no per-sample rows
are written for such a sample.

- ``level``: the level's code (``member_levels.LEVEL_CODES``).
- ``level_by``: what stated it, the fold or a pass
  (``member_levels.BY_CODES``).
- ``level_evidence`` and ``level_lift``: its two lines, NULL on an isotope
  line, which holds its main peak's level.

All four are nullable with no default, so the columns are added without
rewriting the table, the batch ledger's largest. Nothing is backfilled: a
member written before this revision states no level until its sample is folded
or judged again. A member linked to a run's row keeps NULL: the run's row
states its level.

Revision ID: a3d7f1c85b20
Revises: b81e376e5236
Create Date: 2026-11-30 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "a3d7f1c85b20"
down_revision: Union[str, Sequence[str], None] = "b81e376e5236"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = (
    ("level", sa.SmallInteger()),
    ("level_by", sa.SmallInteger()),
    ("level_evidence", sa.Text()),
    ("level_lift", sa.Text()),
)


def upgrade() -> None:
    for name, type_ in _COLUMNS:
        op.add_column("batch_peak_occurrence", sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    for name, _ in reversed(_COLUMNS):
        op.drop_column("batch_peak_occurrence", name)
