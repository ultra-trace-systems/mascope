"""Where a borrowed instrument function came from: one column

A TOF file whose own spectrum cannot carry a fit of its peak width and shape
(an ambient file, mostly) takes them from the nearest file of its instrument
and polarity in a mode with calibrants. Its instrument function row is a copy
of the lender's, and says so:

- ``instrument_function.borrowed_from`` names the lender (its sample file id,
  file name and instrument function id), the time between the two files'
  centres, and why the file's own fit was not used. NULL for a row fitted on
  its own file, which is every row before this one.

Revision ID: 7c4e1b9a3f62
Revises: e6a2c9d4b1f8
Create Date: 2026-12-14 19:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "7c4e1b9a3f62"
down_revision: Union[str, Sequence[str], None] = "e6a2c9d4b1f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "instrument_function",
        sa.Column("borrowed_from", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("instrument_function", "borrowed_from")
