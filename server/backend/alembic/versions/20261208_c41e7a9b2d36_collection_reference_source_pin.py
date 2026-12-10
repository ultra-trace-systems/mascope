"""A target collection names the reference source and version it was built from

Phase 1 of ``docs/dev/reference_lists_as_target_collections.md`` (section 4.1):
a list-backed collection says which reference source it was materialized from,
and which version. The pair is the source row's natural key
(``reference_source.name``, ``.version``) carried as text, not a foreign key,
so ``reference sync --prune`` deleting an old version's row cannot lose the
pin.

Both columns are nullable and every existing collection keeps null in both:
none was built from a list. The downgrade drops them.

Revision ID: c41e7a9b2d36
Revises: d94c6b2f7e18
Create Date: 2026-12-08 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "c41e7a9b2d36"
down_revision: Union[str, Sequence[str], None] = "d94c6b2f7e18"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "target_collection",
        sa.Column("reference_source_name", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "target_collection",
        sa.Column("reference_source_version", sa.String(length=128), nullable=True),
    )
    op.create_index(
        op.f("ix_target_collection_reference_source_name"),
        "target_collection",
        ["reference_source_name"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_target_collection_reference_source_name"),
        table_name="target_collection",
    )
    op.drop_column("target_collection", "reference_source_version")
    op.drop_column("target_collection", "reference_source_name")
