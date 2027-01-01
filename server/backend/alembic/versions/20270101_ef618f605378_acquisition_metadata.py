"""Acquisition metadata keyed to the raw file: acquisition_metadata

Phase 2 of ``docs/dev/sample_filters_and_metadata.md`` (section 4.4, MAS-335).
What was physically measured (site, environment, inlet, campaign) is written
on the raw file, not on a sample row, so it survives re-processing, a file
acquired in two polarities carries it once, and writing it leaves the locked
acquisition samples alone. Every copy of the file reads it through.

- ``acquisition_metadata``: one row per (``sample_file_id``, ``part_key``),
  the empty part key meaning the whole file; a JSONB object of registry field
  key -> value; who wrote it last and when. Unique on the pair, a GIN index on
  the values. The rows go with their file.

Nothing is backfilled: the free-form ``sample_item_attributes`` stay batch
annotations and are not migrated.

Revision ID: ef618f605378
Revises: 7c4e1b9a3f62
Create Date: 2027-01-01 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "ef618f605378"
down_revision: Union[str, Sequence[str], None] = "7c4e1b9a3f62"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "acquisition_metadata",
        sa.Column("acquisition_metadata_id", sa.String(length=16), nullable=False),
        sa.Column("sample_file_id", sa.String(length=16), nullable=False),
        sa.Column(
            "part_key",
            sa.String(length=128),
            server_default=sa.text("''"),
            nullable=False,
        ),
        sa.Column(
            "values",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_utc", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_utc", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_by_user_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["sample_file_id"],
            ["sample_file.sample_file_id"],
            name="fk_acquisition_metadata_sample_file_id_sample_file",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["modified_by_user_id"],
            ["user.id"],
            name="fk_acquisition_metadata_modified_by_user_id_user",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint(
            "acquisition_metadata_id", name="pk_acquisition_metadata"
        ),
        sa.UniqueConstraint(
            "sample_file_id",
            "part_key",
            name="uq_acquisition_metadata_sample_file_id",
        ),
    )
    op.create_index(
        "ix_acquisition_metadata_values",
        "acquisition_metadata",
        ["values"],
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index(
        "ix_acquisition_metadata_values",
        table_name="acquisition_metadata",
    )
    op.drop_table("acquisition_metadata")
