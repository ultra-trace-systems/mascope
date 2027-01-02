"""Seeded test for ``instrument.tof_fixed_p3``, added in `b3d6f1a8e594`.

An instrument registered when the revision runs gets no value, so its TOF
files keep the square-root model; one set after it is kept as written, all its
digits; the downgrade drops the column and keeps the instruments.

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

REVISION = "b3d6f1a8e594"
_SCRIPT = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_revision(REVISION)
PRIOR_REVISION = _SCRIPT.down_revision

#: More digits than a single-precision column keeps.
P3 = 0.5000125


def _seed(engine: Engine, suffix: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO instrument (instrument_id, name, instrument_type,"
                " created_utc)"
                " VALUES (:id, :name, 'tof', now())"
            ),
            {"id": f"in-p3{suffix}", "name": f"CurveTof{suffix}"},
        )


def _column(engine: Engine) -> list[tuple]:
    with engine.connect() as conn:
        return [
            (row.data_type, row.is_nullable, row.column_default)
            for row in conn.execute(
                text(
                    "SELECT data_type, is_nullable, column_default"
                    " FROM information_schema.columns"
                    " WHERE table_name = 'instrument'"
                    " AND column_name = 'tof_fixed_p3'"
                )
            )
        ]


def _value(engine: Engine, suffix: str) -> float | None:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT tof_fixed_p3 FROM instrument WHERE instrument_id = :id"),
            {"id": f"in-p3{suffix}"},
        ).scalar_one()


@pytest.fixture(scope="module")
def migrated(seeded_alembic_config: Config, seeded_engine: Engine) -> Engine:
    """Seed an instrument at the prior revision, upgrade, seed and set another."""
    upgrade(seeded_alembic_config, PRIOR_REVISION)
    assert _column(seeded_engine) == []
    _seed(seeded_engine, "-b")
    upgrade(seeded_alembic_config, REVISION)
    _seed(seeded_engine, "-a")
    with seeded_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE instrument SET tof_fixed_p3 = :p3"
                " WHERE instrument_id = 'in-p3-a'"
            ),
            {"p3": P3},
        )
    return seeded_engine


def test_the_column_is_a_double_with_no_default(migrated: Engine) -> None:
    assert _column(migrated) == [("double precision", "YES", None)]


def test_an_instrument_from_before_the_revision_has_no_value(migrated: Engine) -> None:
    assert _value(migrated, "-b") is None


def test_a_value_set_after_it_keeps_its_digits(migrated: Engine) -> None:
    assert _value(migrated, "-a") == P3


def test_downgrade_drops_the_column_and_keeps_the_instruments(
    migrated: Engine, seeded_alembic_config: Config
) -> None:
    downgrade(seeded_alembic_config, PRIOR_REVISION)
    assert _column(migrated) == []
    with migrated.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM instrument WHERE instrument_id LIKE 'in-p3-%'"
                )
            ).scalar_one()
            == 2
        )
    upgrade(seeded_alembic_config, REVISION)
    assert _column(migrated) == [("double precision", "YES", None)]
