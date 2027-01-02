"""The fixed exponent of a TOF's mass curve: instrument.tof_fixed_p3

A TOF file's m/z axis is fitted as ``i = p1 * sqrt(m) + p2`` on calibrants
that end far below the top of it, and on some instruments the true exponent is
a few hundred-thousandths off one half: nothing at the calibrants, tens of ppm
at 500 Th. The exponent is the instrument's, so it is kept with it, and every
calibration of its files holds it while p1 and p2 are fitted (MAS-2006).

- ``instrument.tof_fixed_p3``, double precision, nullable with no default.
  NULL is the square-root model, as every instrument has until an operator
  sets a value (``set_tof_mass_curve``). None is backfilled: a value comes
  from a measurement on that instrument.

Revision ID: b3d6f1a8e594
Revises: 7c4a9e2f6b13
Create Date: 2027-01-02 16:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "b3d6f1a8e594"
down_revision: Union[str, Sequence[str], None] = "7c4a9e2f6b13"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("instrument", sa.Column("tof_fixed_p3", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("instrument", "tof_fixed_p3")
