"""Seeded test for ``target_collection.workspace_id``, altered in `3d9f6b1e8c47`.

The foreign key turns from ON DELETE SET NULL to CASCADE: a deleted workspace
takes its collections with it, whoever deletes it. The rows themselves are not
touched, and the downgrade puts SET NULL back.

Rows are seeded through raw SQL rather than the ORM: a migration test has to
describe the schema as it was at PRIOR_REVISION.
"""

from pathlib import Path

from alembic.command import downgrade, upgrade
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Engine


# This checkout's migrations, not MASCOPE_PATH's - see conftest.BACKEND_PATH.
_ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"

REVISION = "3d9f6b1e8c47"
_SCRIPT = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_revision(REVISION)
PRIOR_REVISION = _SCRIPT.down_revision


def _seed_workspace(engine: Engine, name: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO workspace (workspace_id, workspace_name) VALUES (:w, :w)"
            ),
            {"w": f"ws-{name}"},
        )
        conn.execute(
            text(
                "INSERT INTO target_collection"
                " (target_collection_id, target_collection_name, workspace_id)"
                " VALUES (:c, :c, :w)"
            ),
            {"c": f"tc-{name}", "w": f"ws-{name}"},
        )


def _delete_workspace(engine: Engine, name: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM workspace WHERE workspace_id = :w"), {"w": f"ws-{name}"}
        )


def _collections(engine: Engine) -> dict[str, str | None]:
    with engine.connect() as conn:
        return dict(
            conn.execute(
                text(
                    "SELECT target_collection_id, workspace_id FROM target_collection"
                    " WHERE target_collection_id LIKE 'tc-wc-%'"
                )
            ).all()
        )


def test_a_deleted_workspace_takes_its_collections(
    seeded_alembic_config: Config, seeded_engine: Engine
) -> None:
    upgrade(seeded_alembic_config, PRIOR_REVISION)
    for name in ("wc-orphan", "wc-kept", "wc-gone"):
        _seed_workspace(seeded_engine, name)
    _delete_workspace(seeded_engine, "wc-orphan")

    upgrade(seeded_alembic_config, REVISION)
    # An earlier orphan stays: nothing in its row says it was one.
    assert _collections(seeded_engine) == {
        "tc-wc-orphan": None,
        "tc-wc-kept": "ws-wc-kept",
        "tc-wc-gone": "ws-wc-gone",
    }

    _delete_workspace(seeded_engine, "wc-gone")
    assert _collections(seeded_engine) == {
        "tc-wc-orphan": None,
        "tc-wc-kept": "ws-wc-kept",
    }

    downgrade(seeded_alembic_config, PRIOR_REVISION)
    _delete_workspace(seeded_engine, "wc-kept")
    assert _collections(seeded_engine) == {"tc-wc-orphan": None, "tc-wc-kept": None}
    upgrade(seeded_alembic_config, REVISION)
