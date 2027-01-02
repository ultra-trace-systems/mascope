"""Index the target ion's compound and the membership's collection

Two foreign keys on the path from a collection to its ions had no index that
leads with them:

- ``target_ion.target_compound_id``: deleting a compound cascades to its ions,
  and scanned the ion table to find them.
- ``target_compound_in_target_collection.target_collection_id``: the primary
  key leads with the compound, so a collection's compounds, and the cascade
  from a deleted collection, had nothing to be read off.

The index builds are plain, not CONCURRENTLY: migrations run before the stack
serves, so the share lock they take blocks nothing.

Revision ID: 7c4a9e2f6b13
Revises: 5e8b2d7a4c19
Create Date: 2027-01-02 09:00:00.000000

"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "7c4a9e2f6b13"
down_revision: Union[str, Sequence[str], None] = "5e8b2d7a4c19"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        op.f("ix_target_ion_target_compound_id"),
        "target_ion",
        ["target_compound_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_target_compound_in_target_collection_target_collection_id"),
        "target_compound_in_target_collection",
        ["target_collection_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_target_compound_in_target_collection_target_collection_id"),
        table_name="target_compound_in_target_collection",
    )
    op.drop_index(op.f("ix_target_ion_target_compound_id"), table_name="target_ion")
