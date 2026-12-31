"""The level on peaky's scale: peak_assignment.level widened, a claim's letter on 2c and 4c

The identification level is derived by peaky's rules on its scale 0.13
(MAS-1634, decision 40): the codes, and the scale's two buckets, ``reagent``
(a neutral made of the reagent's own molecules, on a reagent channel) and
``NA`` (not assessed on the instrument class), which are no level but are what
a committed row's level column states. ``reagent`` is seven characters, and
the column held four, the width of a level code.

- ``peak_assignment.level`` widens from ``VARCHAR(4)`` to ``VARCHAR(16)``, the
  width of ``engine_level`` (``9b3e5f1a7c20``). Widening a ``VARCHAR`` rewrites
  no row in Postgres, and no stored value changes.

- A verdict's claim takes the scale's letters (the claims' mapping, version
  3): ``level_letter`` may be ``c`` at levels 2 and 4 as well, so a pattern
  confirmation with its split open states 4c. The CHECK
  ``level_letter_valid`` of ``assignment_verification`` and
  ``batch_peak_verification`` is made again with them; no stored value
  changes.

The downgrade narrows both back. A value longer than four characters, a
bucket word, has no place in the narrower column and is set to NULL first:
the row reads as one that states no level. A claim at 2c or 4c has no letter
in the narrower CHECK: its letter is set to NULL first, as a claim recorded
before the letters reads.

Revision ID: 6a1d3e9b5c72
Revises: 4f2a8c6e1d93
Create Date: 2026-12-31 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "6a1d3e9b5c72"
down_revision: Union[str, Sequence[str], None] = "4f2a8c6e1d93"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TABLES = ("assignment_verification", "batch_peak_verification")

#: The letter's CHECK, before and after, as ``models._claim_checks`` declares it.
_LETTER_CHECK = "level_letter_valid"
_LETTER_BEFORE = (
    "level_letter IS NULL "
    "OR (level = 2 AND level_letter IN ('a', 'b')) "
    "OR (level = 3 AND level_letter IN ('a', 'b', 'c', 'd')) "
    "OR (level IN (4, 5) AND level_letter IN ('a', 'b'))"
)
_LETTER_AFTER = (
    "level_letter IS NULL "
    "OR (level IN (2, 3, 4) AND level_letter IN ('a', 'b', 'c')) "
    "OR (level = 3 AND level_letter = 'd') "
    "OR (level = 5 AND level_letter IN ('a', 'b'))"
)


def upgrade() -> None:
    op.alter_column(
        "peak_assignment",
        "level",
        existing_type=sa.String(length=4),
        type_=sa.String(length=16),
        existing_nullable=True,
    )
    for table in _TABLES:
        op.drop_constraint(op.f(f"ck_{table}_{_LETTER_CHECK}"), table, type_="check")
        op.create_check_constraint(
            op.f(f"ck_{table}_{_LETTER_CHECK}"), table, _LETTER_AFTER
        )


def downgrade() -> None:
    for table in _TABLES:
        op.drop_constraint(op.f(f"ck_{table}_{_LETTER_CHECK}"), table, type_="check")
        op.execute(
            sa.text(
                f"UPDATE {table} SET level_letter = NULL "
                "WHERE level IN (2, 4) AND level_letter = 'c'"
            )
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_{_LETTER_CHECK}"), table, _LETTER_BEFORE
        )
    op.execute(
        sa.text("UPDATE peak_assignment SET level = NULL WHERE length(level) > 4")
    )
    op.alter_column(
        "peak_assignment",
        "level",
        existing_type=sa.String(length=16),
        type_=sa.String(length=4),
        existing_nullable=True,
    )
