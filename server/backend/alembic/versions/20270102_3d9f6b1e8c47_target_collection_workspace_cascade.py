"""Delete a workspace's target collections with it

``target_collection.workspace_id`` turns from ON DELETE SET NULL to CASCADE, as
the datasets' and the members' are.

The collections already without a workspace are left as they are: a row records
no former workspace. ``report_global_collections`` lists them for a person to
go through.

Revision ID: 3d9f6b1e8c47
Revises: 7c4a9e2f6b13
Create Date: 2027-01-02 16:00:00.000000

"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "3d9f6b1e8c47"
down_revision: Union[str, Sequence[str], None] = "7c4a9e2f6b13"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CONSTRAINT = "fk_target_collection_workspace_id_workspace"


def _set_ondelete(ondelete: str) -> None:
    op.drop_constraint(op.f(_CONSTRAINT), "target_collection", type_="foreignkey")
    op.create_foreign_key(
        op.f(_CONSTRAINT),
        "target_collection",
        "workspace",
        ["workspace_id"],
        ["workspace_id"],
        ondelete=ondelete,
    )


def upgrade() -> None:
    _set_ondelete("CASCADE")


def downgrade() -> None:
    _set_ondelete("SET NULL")
