"""Seeded test for ``target_collection.reference_source_name`` and
``reference_source_version``, added in `c41e7a9b2d36`.

A collection that exists when the revision runs keeps null in both: none was
built from a reference list. One written after it keeps its pin; the name is
indexed. The downgrade drops both columns and the index and keeps the rows.

Rows are seeded through raw SQL rather than the ORM: a migration test has to
describe the schema as it was at PRIOR_REVISION.
"""

from pathlib import Path

import pytest
from alembic.command import downgrade, upgrade
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Engine


# This checkout's migrations, not MASCOPE_PATH's - see conftest.BACKEND_PATH.
_ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"

REVISION = "c41e7a9b2d36"
_SCRIPT = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_revision(REVISION)
PRIOR_REVISION = _SCRIPT.down_revision

_COLUMNS = [
    ("reference_source_name", "character varying", 64, "YES"),
    ("reference_source_version", "character varying", 128, "YES"),
]


def _seed(engine: Engine, suffix: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO target_collection (target_collection_id,"
                " target_collection_name, target_collection_type)"
                f" VALUES ('tc-rp{suffix}', 'Pin{suffix}', 'TARGETS')"
            )
        )


def _columns(engine: Engine) -> list[tuple]:
    with engine.connect() as conn:
        return [
            tuple(row)
            for row in conn.execute(
                text(
                    "SELECT column_name, data_type, character_maximum_length,"
                    " is_nullable FROM information_schema.columns"
                    " WHERE table_name = 'target_collection'"
                    " AND column_name LIKE 'reference_source_%'"
                    " ORDER BY column_name"
                )
            )
        ]


def _indexes(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT indexdef FROM pg_indexes"
                    " WHERE tablename = 'target_collection'"
                    " AND indexname = 'ix_target_collection_reference_source_name'"
                )
            ).scalars()
        )


def _pin(engine: Engine, suffix: str) -> tuple:
    with engine.connect() as conn:
        return tuple(
            conn.execute(
                text(
                    "SELECT reference_source_name, reference_source_version"
                    " FROM target_collection WHERE target_collection_id = :id"
                ),
                {"id": f"tc-rp{suffix}"},
            ).one()
        )


@pytest.fixture(scope="module")
def migrated(seeded_alembic_config: Config, seeded_engine: Engine) -> Engine:
    """Seed a collection at the prior revision, upgrade, seed and pin another."""
    upgrade(seeded_alembic_config, PRIOR_REVISION)
    assert _columns(seeded_engine) == []
    _seed(seeded_engine, "-b")
    upgrade(seeded_alembic_config, REVISION)
    _seed(seeded_engine, "-a")
    with seeded_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE target_collection SET reference_source_name = 'a-list',"
                " reference_source_version = '2026.1'"
                " WHERE target_collection_id = 'tc-rp-a'"
            )
        )
    return seeded_engine


def test_the_columns_are_nullable_text_of_the_source_row_widths(
    migrated: Engine,
) -> None:
    assert _columns(migrated) == _COLUMNS


def test_the_name_is_indexed(migrated: Engine) -> None:
    (indexdef,) = _indexes(migrated)
    assert "(reference_source_name)" in indexdef


def test_a_collection_from_before_the_revision_is_not_list_backed(
    migrated: Engine,
) -> None:
    assert _pin(migrated, "-b") == (None, None)


def test_a_collection_after_it_keeps_its_pin(migrated: Engine) -> None:
    assert _pin(migrated, "-a") == ("a-list", "2026.1")


def test_downgrade_drops_the_columns_and_keeps_the_collections(
    migrated: Engine, seeded_alembic_config: Config
) -> None:
    downgrade(seeded_alembic_config, PRIOR_REVISION)
    assert _columns(migrated) == []
    assert _indexes(migrated) == []
    with migrated.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM target_collection"
                    " WHERE target_collection_id LIKE 'tc-rp-%'"
                )
            ).scalar_one()
            == 2
        )
    upgrade(seeded_alembic_config, REVISION)
    assert _columns(migrated) == _COLUMNS
