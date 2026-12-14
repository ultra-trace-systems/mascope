"""Seeded test for ``instrument_function.borrowed_from``, added in `7c4e1b9a3f62`.

Every row that exists when the revision runs was fitted on its own file's
spectrum, so it comes through NULL - the value the lender lookup takes for a
function it may lend - and keeps its functions. A row written after it may
name its lender. The downgrade drops the column.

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

REVISION = "7c4e1b9a3f62"
_SCRIPT = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_revision(REVISION)
PRIOR_REVISION = _SCRIPT.down_revision

_INSERT = (
    "INSERT INTO instrument_function (instrument_function_id, instrument,"
    " method_file, datetime_utc, peakshape, resolution_function)"
    " VALUES (:id, 'TOF-1', '', now(), '{\"x\": [0.0], \"y\": [1.0]}',"
    " '[0.0002, 0.01]')"
)


def _columns(engine: Engine) -> set[str]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name = 'instrument_function'"
                )
            ).scalars()
        )


@pytest.fixture(scope="module")
def migrated(seeded_alembic_config: Config, seeded_engine: Engine) -> Engine:
    """A row from before the revision; then the upgrade."""
    upgrade(seeded_alembic_config, PRIOR_REVISION)
    with seeded_engine.begin() as conn:
        conn.execute(text(_INSERT), {"id": "if-borrow-before"})
    upgrade(seeded_alembic_config, REVISION)
    return seeded_engine


def test_a_row_from_before_reads_as_its_own_fit(migrated: Engine) -> None:
    with migrated.connect() as conn:
        row = conn.execute(
            text(
                "SELECT borrowed_from IS NULL AS own, resolution_function"
                " FROM instrument_function WHERE instrument_function_id = :id"
            ),
            {"id": "if-borrow-before"},
        ).one()
    assert row.own is True
    assert row.resolution_function == [0.0002, 0.01]


def test_a_row_after_it_names_its_lender(migrated: Engine) -> None:
    with migrated.begin() as conn:
        conn.execute(text(_INSERT), {"id": "if-borrow-after"})
        conn.execute(
            text(
                "UPDATE instrument_function SET borrowed_from ="
                ' \'{"sample_file_id": "lender"}\'::jsonb'
                " WHERE instrument_function_id = :id"
            ),
            {"id": "if-borrow-after"},
        )
        lender = conn.execute(
            text(
                "SELECT borrowed_from ->> 'sample_file_id' FROM instrument_function"
                " WHERE instrument_function_id = :id"
            ),
            {"id": "if-borrow-after"},
        ).scalar_one()
    assert lender == "lender"


def test_downgrade_drops_the_column(
    migrated: Engine, seeded_alembic_config: Config
) -> None:
    downgrade(seeded_alembic_config, PRIOR_REVISION)
    assert "borrowed_from" not in _columns(migrated)
    assert "resolution_function" in _columns(migrated)
