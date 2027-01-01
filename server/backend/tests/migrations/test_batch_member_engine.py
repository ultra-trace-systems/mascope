"""Seeded test for the batch member's engine added in `5e8b2d7a4c19`
(MAS-1438).

Stairway and drift walk the chain against an empty database; this says what
the revision has to hold on a database with a batch ledger in it:
``batch_peak_occurrence`` gains a nullable ``engine`` with no default; a
member still linked to a row of an imported run is backfilled with that
run's engine, while one linked to an in-app run's row, one linked to no row
and one a batch stage has rewritten since its fold stay NULL, and every
member keeps everything it had; and the downgrade drops the
column and keeps the rows.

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

REVISION = "5e8b2d7a4c19"
_SCRIPT = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_revision(REVISION)
PRIOR_REVISION = _SCRIPT.down_revision

#: Sample -> the run its member was folded from, or None for a member
#: linked to no row (folded with no run, or its row deleted since).
ENGINES = {
    "si-mbe-imp": "peaky",
    "si-mbe-pin": "peaky",
    "si-mbe-srch": "peaky",
    "si-mbe-app": "mascope",
    "si-mbe-none": None,
}

#: Sample -> its member's ``batch_written``, NULL for the others: a stage's
#: mark, and the JSON ``null`` the app stores where it takes a mark off.
MARKS = {"si-mbe-srch": '{"stage": "search"}', "si-mbe-pin": "null"}


def _seed(engine: Engine) -> None:
    statements = [
        "INSERT INTO workspace (workspace_id, workspace_name)"
        " VALUES ('ws-mbe', 'Member engine')",
        "INSERT INTO dataset (dataset_id, workspace_id, dataset_name)"
        " VALUES ('ds-mbe', 'ws-mbe', 'Member engine')",
        "INSERT INTO sample_batch (sample_batch_id, dataset_id,"
        " sample_batch_name) VALUES ('sb-mbe', 'ds-mbe', 'Member engine')",
        "INSERT INTO batch_peak (batch_peak_id, sample_batch_id, mz, mz_tol_ppm,"
        " candidates) VALUES ('bp-mbe', 'sb-mbe', 181.07, 3.0,"
        ' CAST(\'[{"formula": "C6H12O6"}]\' AS json))',
    ]
    for sample, run_engine in ENGINES.items():
        statements += [
            "INSERT INTO sample_file (sample_file_id, filename, instrument,"
            ' instrument_type, "datetime", datetime_utc, length, "range", polarity)'
            f" VALUES ('sf-{sample}', '{sample}.raw', 'instrument-x', 'orbi',"
            " now(), now(), 60.0, CAST('[100.0, 500.0]' AS json), '+')",
            "INSERT INTO sample_item (sample_item_id, sample_batch_id,"
            " sample_file_id, sample_item_name, sample_item_type)"
            f" VALUES ('{sample}', 'sb-mbe', 'sf-{sample}', '{sample}', 'sample')",
        ]
        row = "NULL"
        if run_engine is not None:
            row = f"'pa-{sample}'"
            statements += [
                "INSERT INTO peak_assignment_run (peak_assignment_run_id,"
                " sample_item_id, engine, engine_version, status)"
                f" VALUES ('run-{sample}', '{sample}', '{run_engine}', '1.0.0',"
                " 'completed')",
                "INSERT INTO peak_assignment (peak_assignment_id,"
                " peak_assignment_run_id, sample_item_id, sample_peak_id,"
                " sample_peak_mz, sample_peak_intensity, role, tier)"
                f" VALUES ('pa-{sample}', 'run-{sample}', '{sample}', 'p-{sample}',"
                " 181.07, 5000.0, 'M0', 'assigned')",
            ]
        mark = f"CAST('{MARKS[sample]}' AS json)" if sample in MARKS else "NULL"
        statements.append(
            "INSERT INTO batch_peak_occurrence (batch_peak_id, sample_item_id,"
            " sample_peak_id, peak_assignment_id, intensity, tier, candidate,"
            " batch_written)"
            f" VALUES ('bp-mbe', '{sample}', 'p-{sample}', {row}, 5000.0, 3, 0,"
            f" {mark})"
        )
    with engine.begin() as conn:
        for statement in statements:
            conn.exec_driver_sql(statement)


def _members(engine: Engine) -> dict[str, dict]:
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "SELECT * FROM batch_peak_occurrence"
                    " WHERE batch_peak_id = 'bp-mbe' ORDER BY sample_item_id"
                )
            )
            .mappings()
            .all()
        )
    return {row["sample_item_id"]: dict(row) for row in rows}


@pytest.fixture(scope="module")
def upgraded(seeded_alembic_config: Config, seeded_engine: Engine):
    """Seed the ledger at the prior revision and upgrade; the members as they
    read before the upgrade ride along."""
    upgrade(seeded_alembic_config, PRIOR_REVISION)
    _seed(seeded_engine)
    before = _members(seeded_engine)
    upgrade(seeded_alembic_config, REVISION)
    return seeded_engine, before


@pytest.fixture
def migrated(upgraded) -> Engine:
    return upgraded[0]


def test_only_a_member_of_an_imported_run_is_backfilled(upgraded) -> None:
    migrated, before = upgraded
    members = _members(migrated)
    engines = {sample: member.pop("engine") for sample, member in members.items()}
    # The imported run's members name its engine, unless Mascope's search has
    # rewritten one; the in-app run's and the unlinked one are left unguessed.
    assert engines == {
        "si-mbe-imp": "peaky",
        "si-mbe-pin": "peaky",
        "si-mbe-srch": None,
        "si-mbe-app": None,
        "si-mbe-none": None,
    }
    assert members == before


def test_the_column_is_nullable_with_no_default(migrated: Engine) -> None:
    with migrated.connect() as conn:
        column = conn.execute(
            text(
                "SELECT is_nullable, column_default, character_maximum_length"
                " FROM information_schema.columns"
                " WHERE table_name = 'batch_peak_occurrence'"
                " AND column_name = 'engine'"
            )
        ).one()
    assert column.is_nullable == "YES"
    assert column.column_default is None
    assert column.character_maximum_length == 64


def test_downgrade_drops_the_column_and_keeps_the_rows(
    upgraded, seeded_alembic_config: Config
) -> None:
    migrated, before = upgraded
    downgrade(seeded_alembic_config, PRIOR_REVISION)
    assert _members(migrated) == before
