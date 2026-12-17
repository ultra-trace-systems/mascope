"""The mode version a batch's collections stand at: one column

An acquisition batch keeps a copy of its mode's calibrant and diagnostic
collections, and a rematch swaps the ones an earlier version gave it for the
current version's. It could not attach a collection the mode gained where it
had none: a batch made before that edit looked the same as one a person took
the collection off.

- ``sample_batch.collections_mode_id`` names the version the batch's
  collections stand at. Set when an acquisition batch is made and each time
  ``align_batch_collections`` brings the batch current; SET NULL when the
  version is deleted.
- Backfill: an acquisition batch whose items are all bound under one mode
  lineage stands at the lowest version among the rows they point at. A batch
  with items of several lineages, or with no item bound under a mode, and
  every analysis batch, stays NULL, which a rematch aligns by replacing alone.
  What it misses: a batch whose samples had all moved onto a newer version
  by then (re-matched or re-calibrated, as a batch or one by one) reads as
  standing at that version and gains nothing it added, and a batch a person
  gave the new collection by hand and took it off again gets it back once.

Revision ID: e6a2c9d4b1f8
Revises: 9b3e5f1a7c20
Create Date: 2026-12-14 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "e6a2c9d4b1f8"
down_revision: Union[str, Sequence[str], None] = "9b3e5f1a7c20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FK = "fk_sample_batch_collections_mode_id_ionization_mode"
_INDEX = "ix_sample_batch_collections_mode_id"

# Each mode row's lineage is its first version, found by walking
# ``supersedes_id`` down from the rows that supersede nothing.
_BACKFILL = """
WITH RECURSIVE chain (ionization_mode_id, root_id) AS (
    SELECT ionization_mode_id, ionization_mode_id
    FROM ionization_mode
    WHERE supersedes_id IS NULL
    UNION ALL
    SELECT mode.ionization_mode_id, chain.root_id
    FROM ionization_mode AS mode
    JOIN chain ON mode.supersedes_id = chain.ionization_mode_id
),
held AS (
    SELECT DISTINCT item.sample_batch_id, mode.ionization_mode_id,
           mode.version, chain.root_id
    FROM sample_item AS item
    JOIN sample_batch AS batch
      ON batch.sample_batch_id = item.sample_batch_id
     AND batch.sample_batch_type = 'ACQUISITION'
    JOIN ionization_mode AS mode
      ON mode.ionization_mode_id = item.ionization_mode_id
    JOIN chain ON chain.ionization_mode_id = mode.ionization_mode_id
),
placed AS (
    SELECT DISTINCT ON (sample_batch_id) sample_batch_id, ionization_mode_id
    FROM held
    WHERE sample_batch_id IN (
        SELECT sample_batch_id FROM held
        GROUP BY sample_batch_id
        HAVING count(DISTINCT root_id) = 1
    )
    ORDER BY sample_batch_id, version, ionization_mode_id
)
UPDATE sample_batch
SET collections_mode_id = placed.ionization_mode_id
FROM placed
WHERE sample_batch.sample_batch_id = placed.sample_batch_id
"""


def upgrade() -> None:
    op.add_column(
        "sample_batch",
        sa.Column("collections_mode_id", sa.String(16), nullable=True),
    )
    op.create_foreign_key(
        _FK,
        "sample_batch",
        "ionization_mode",
        ["collections_mode_id"],
        ["ionization_mode_id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f(_INDEX), "sample_batch", ["collections_mode_id"])
    op.execute(_BACKFILL)


def downgrade() -> None:
    op.drop_index(op.f(_INDEX), table_name="sample_batch")
    op.drop_constraint(_FK, "sample_batch", type_="foreignkey")
    op.drop_column("sample_batch", "collections_mode_id")
