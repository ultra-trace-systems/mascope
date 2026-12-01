"""A promoted isotope line stores its own ion

``b81e376e5236`` put the peaks assigned by hand as an isotope in the shape the
batch fold reads, and left out a runner-up promoted at an isotope
(``promote_alternative``): it named no isotope formula, and curation still
wrote it with the monoisotopic ion (mascope#3682). A refold of such a row that
names no owner, on a batch peak where no other sample's row names one, reads
it as the compound at the isotope's m/z. Curation now stores the isotope's
formula as the ion, or no ion where none was recorded
(``curation._committed_ion``).

The rows already written get the same rule: a ``manual`` ``iso_child`` row
with no owner, written by ``promote_alternative``, whose ion names no isotope
in brackets takes its ``isotope_formula`` as its ion, null where it has none.
Its formula, adduct and label stay. At the next rebuild the fold reads a row
that now names its isotope as one. A row left with no ion, on a batch peak no
other sample links, can still be listed under the compound (mascope#3780).

Downgrade leaves the rows as they are: the monoisotopic ion they stored is
not kept anywhere, and the old code reads either shape.

Revision ID: d94c6b2f7e18
Revises: a3d7f1c85b20
Create Date: 2026-12-01 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "d94c6b2f7e18"
down_revision: Union[str, Sequence[str], None] = "a3d7f1c85b20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE peak_assignment SET ion_formula = isotope_formula "
            "WHERE source = 'manual' AND role = 'iso_child' "
            "AND owner_peak_assignment_id IS NULL "
            "AND provenance #>> '{manual,action}' = 'promote_alternative' "
            "AND strpos(ion_formula, '[') = 0"
        )
    )


def downgrade() -> None:
    pass
