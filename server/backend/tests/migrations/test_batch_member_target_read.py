"""Seeded test for the batch member's target-read flag added in `d81f3a6c4e27`
(MAS-1218).

Stairway and drift walk the chain against an empty database; this says what
the revision has to hold on a database with a batch ledger in it:
``batch_peak_occurrence`` gains ``target_read``, ``NOT NULL DEFAULT false``;
a member folded before the upgrade reads false and keeps everything it had,
its own target included - nothing is backfilled and nothing re-folded, so the
readers answer it off its registry entry as before - and the downgrade drops
the column and keeps the rows.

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

REVISION = "d81f3a6c4e27"
_SCRIPT = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_revision(REVISION)
PRIOR_REVISION = _SCRIPT.down_revision


def _seed(engine: Engine) -> None:
    with engine.begin() as conn:
        for statement in (
            "INSERT INTO workspace (workspace_id, workspace_name)"
            " VALUES ('ws-mtr', 'Member target read')",
            "INSERT INTO dataset (dataset_id, workspace_id, dataset_name)"
            " VALUES ('ds-mtr', 'ws-mtr', 'Member target read')",
            "INSERT INTO sample_batch (sample_batch_id, dataset_id,"
            " sample_batch_name) VALUES ('sb-mtr', 'ds-mtr', 'Member target read')",
            "INSERT INTO sample_file (sample_file_id, filename, instrument,"
            ' instrument_type, "datetime", datetime_utc, length, "range", polarity)'
            " VALUES ('sf-mtr', 'member-target-read.raw', 'instrument-x', 'orbi',"
            " now(), now(), 60.0, CAST('[100.0, 500.0]' AS json), '+')",
            "INSERT INTO sample_item (sample_item_id, sample_batch_id, sample_file_id,"
            " sample_item_name, sample_item_type)"
            " VALUES ('si-mtr', 'sb-mtr', 'sf-mtr', 'si-mtr', 'sample')",
            "INSERT INTO target_compound (target_compound_id,"
            " target_compound_name, target_compound_formula)"
            " VALUES ('tc-mtr', 'glucose', 'C6H12O6')",
            "INSERT INTO batch_peak (batch_peak_id, sample_batch_id, mz, mz_tol_ppm,"
            " candidates) VALUES ('bp-mtr', 'sb-mtr', 181.07, 3.0,"
            ' CAST(\'[{"formula": "C6H12O6", "target_compound_id": "tc-mtr"}]\''
            " AS json))",
            "INSERT INTO batch_peak_occurrence (batch_peak_id, sample_item_id,"
            " sample_peak_id, intensity, tier, candidate, target_compound_id)"
            " VALUES ('bp-mtr', 'si-mtr', 'p-mtr', 5000.0, 3, 0, 'tc-mtr')",
        ):
            conn.execute(text(statement))


def _member(engine: Engine) -> dict:
    with engine.connect() as conn:
        return dict(
            conn.execute(
                text(
                    "SELECT * FROM batch_peak_occurrence"
                    " WHERE batch_peak_id = 'bp-mtr' AND sample_item_id = 'si-mtr'"
                )
            )
            .mappings()
            .one()
        )


@pytest.fixture(scope="module")
def upgraded(seeded_alembic_config: Config, seeded_engine: Engine):
    """Seed the ledger at the prior revision and upgrade; the member as it read
    before the upgrade rides along."""
    upgrade(seeded_alembic_config, PRIOR_REVISION)
    _seed(seeded_engine)
    before = _member(seeded_engine)
    upgrade(seeded_alembic_config, REVISION)
    return seeded_engine, before


@pytest.fixture
def migrated(upgraded) -> Engine:
    return upgraded[0]


def test_an_earlier_member_reads_unread_and_keeps_what_it_had(upgraded) -> None:
    migrated, before = upgraded
    member = _member(migrated)
    assert member.pop("target_read") is False
    assert member == before


def test_the_column_defaults_to_unread_and_takes_no_null(migrated: Engine) -> None:
    with migrated.connect() as conn:
        column = conn.execute(
            text(
                "SELECT is_nullable, column_default FROM information_schema.columns"
                " WHERE table_name = 'batch_peak_occurrence'"
                " AND column_name = 'target_read'"
            )
        ).one()
    assert column.is_nullable == "NO"
    assert column.column_default == "false"


def test_downgrade_drops_the_column_and_keeps_the_rows(
    migrated: Engine, seeded_alembic_config: Config
) -> None:
    downgrade(seeded_alembic_config, PRIOR_REVISION)
    member = _member(migrated)
    assert "target_read" not in member
    assert member["target_compound_id"] == "tc-mtr"
