"""Seeded test for the engine level's width in `9b3e5f1a7c20`.

Stairway and drift walk the chain against an empty database; this says what
the revision has to hold on a database with a ledger in it: the three
``engine_level`` columns widen to sixteen characters, a level stored before
the upgrade reads unchanged, a bucket word fits after it, and the downgrade
narrows them back, clearing a bucket word and keeping a level.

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
from sqlalchemy.exc import DataError


# This checkout's migrations, not MASCOPE_PATH's - see conftest.BACKEND_PATH.
_ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"

REVISION = "9b3e5f1a7c20"
_SCRIPT = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_revision(REVISION)
PRIOR_REVISION = _SCRIPT.down_revision

TABLES = ("peak_assignment", "batch_peak", "batch_peak_run_anchor")


def _insert(engine: Engine, row_id: str, level: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO peak_assignment (peak_assignment_id,"
                " peak_assignment_run_id, sample_item_id, sample_peak_id,"
                " sample_peak_mz, sample_peak_intensity, role, tier, engine_level)"
                " VALUES (:row_id, 'run-ewidth', 'si-ewidth', :row_id, 150.09,"
                " 1.0, 'M0', 'assigned', :level)"
            ),
            {"row_id": row_id, "level": level},
        )


def _seed(engine: Engine) -> None:
    with engine.begin() as conn:
        for statement in (
            "INSERT INTO workspace (workspace_id, workspace_name)"
            " VALUES ('ws-ewidth', 'Engine level width')",
            "INSERT INTO dataset (dataset_id, workspace_id, dataset_name)"
            " VALUES ('ds-ewidth', 'ws-ewidth', 'Engine level width')",
            "INSERT INTO sample_file (sample_file_id, filename, instrument,"
            ' "datetime", datetime_utc, length, "range", polarity,'
            " instrument_type) VALUES ('sf-ewidth', 'ewidth.raw', 'instrument-x',"
            " '2026-12-14 12:00', '2026-12-14 12:00+00', 60.0,"
            " CAST('[100.0, 500.0]' AS json), '-', 'orbi')",
            "INSERT INTO sample_batch (sample_batch_id, dataset_id,"
            " sample_batch_name) VALUES ('sb-ewidth', 'ds-ewidth', 'Engine level')",
            "INSERT INTO sample_item (sample_item_id, sample_batch_id,"
            " sample_file_id, sample_item_name, sample_item_type)"
            " VALUES ('si-ewidth', 'sb-ewidth', 'sf-ewidth', 'si-ewidth', 'sample')",
            "INSERT INTO peak_assignment_run (peak_assignment_run_id,"
            " sample_item_id, engine, engine_version, status)"
            " VALUES ('run-ewidth', 'si-ewidth', 'peaky', '0.11.0b1', 'completed')",
        ):
            conn.execute(text(statement))
    _insert(engine, "pa-level", "4b")


def _widths(engine: Engine) -> dict[str, int]:
    with engine.connect() as conn:
        return {
            row.table_name: row.character_maximum_length
            for row in conn.execute(
                text(
                    "SELECT table_name, character_maximum_length"
                    " FROM information_schema.columns"
                    " WHERE column_name = 'engine_level'"
                    " AND table_name = ANY(:tables)"
                ),
                {"tables": list(TABLES)},
            ).all()
        }


def _levels(engine: Engine) -> dict[str, str | None]:
    with engine.connect() as conn:
        return dict(
            conn.execute(
                text(
                    "SELECT peak_assignment_id, engine_level FROM peak_assignment"
                    " WHERE peak_assignment_run_id = 'run-ewidth'"
                )
            ).all()
        )


@pytest.fixture(scope="module")
def migrated(seeded_alembic_config: Config, seeded_engine: Engine) -> Engine:
    """Seed an imported row at the prior revision, show a bucket word does not
    fit there, and upgrade."""
    upgrade(seeded_alembic_config, PRIOR_REVISION)
    _seed(seeded_engine)
    with pytest.raises(DataError):
        _insert(seeded_engine, "pa-bucket", "reagent")
    upgrade(seeded_alembic_config, REVISION)
    return seeded_engine


def test_the_three_columns_widen(migrated: Engine) -> None:
    assert _widths(migrated) == dict.fromkeys(TABLES, 16)


def test_an_earlier_level_reads_unchanged_and_a_bucket_word_fits(
    migrated: Engine,
) -> None:
    _insert(migrated, "pa-bucket", "reagent")
    assert _levels(migrated) == {"pa-level": "4b", "pa-bucket": "reagent"}


def test_downgrade_narrows_them_clearing_a_bucket_word_and_keeping_a_level(
    migrated: Engine, seeded_alembic_config: Config
) -> None:
    _insert(migrated, "pa-word", "reagent")
    _insert(migrated, "pa-na", "NA")
    downgrade(seeded_alembic_config, PRIOR_REVISION)
    assert _widths(migrated) == dict.fromkeys(TABLES, 4)
    levels = _levels(migrated)
    assert (levels["pa-level"], levels["pa-word"], levels["pa-na"]) == (
        "4b",
        None,
        "NA",
    )
