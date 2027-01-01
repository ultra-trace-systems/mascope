"""The engine that read a batch member: batch_peak_occurrence.engine

A run imported per sample is first-class on the batch ledger: finalizing it
folds the sample in, and its members vote in every consensus beside the
in-app engine's. Nothing on the member said so. Its ``peak_assignment_id``
reaches the run while the row lives, and retention deletes rows as a normal
event, so a batch peak rolled up from another engine's reading showed
nothing of it (MAS-1438).

- ``batch_peak_occurrence.engine``, ``String(64)`` as on the run, nullable
  with no default, which Postgres adds without rewriting the table, the
  batch ledger's largest. The fold writes it on every member it writes:
  the folded run's engine, the in-app engine's name for a fold with no run.
  A batch import writes its own on a member it re-points, and a batch stage
  the in-app engine's on one it rewrites.
- Backfilled only where it is known: a member still linked to a row of an
  imported run (member -> ``peak_assignment`` -> ``peak_assignment_run``,
  an engine other than the in-app one) that no batch stage has rewritten
  since (``batch_written``, whose JSON ``null`` is no mark): a stage's
  reading is not the run's. Every other member stays NULL,
  "written before this revision", rather than be guessed, until its sample
  folds again. A batch import leaves a member's run link as it was, so a
  member an earlier one re-pointed names that import's engine only once the
  result is imported again.

Revision ID: 5e8b2d7a4c19
Revises: ef618f605378
Create Date: 2027-01-01 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = "5e8b2d7a4c19"
down_revision: Union[str, Sequence[str], None] = "ef618f605378"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: The in-app engine's name (``peak_assignments.config.IN_APP_ENGINE``), as it
#: stood at this revision: a migration does not import the app.
IN_APP_ENGINE = "mascope"


def upgrade() -> None:
    op.add_column(
        "batch_peak_occurrence",
        sa.Column("engine", sa.String(length=64), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE batch_peak_occurrence AS member"
            " SET engine = run.engine"
            " FROM peak_assignment AS assignment, peak_assignment_run AS run"
            " WHERE member.peak_assignment_id = assignment.peak_assignment_id"
            " AND assignment.peak_assignment_run_id = run.peak_assignment_run_id"
            " AND run.engine <> :in_app"
            " AND member.batch_written ->> 'stage' IS NULL"
        ).bindparams(in_app=IN_APP_ENGINE)
    )


def downgrade() -> None:
    op.drop_column("batch_peak_occurrence", "engine")
