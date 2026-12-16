"""Seeded test for why a batch member reads no formula, added in
`4f2a8c6e1d93` (MAS-1651): one nullable column, nothing backfilled, a member
written before the upgrade keeps everything it had, and the downgrade drops
it and keeps the rows.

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

REVISION = "4f2a8c6e1d93"
_SCRIPT = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_revision(REVISION)
PRIOR_REVISION = _SCRIPT.down_revision

COLUMNS = ("unexplained",)


def _seed(engine: Engine) -> None:
    with engine.begin() as conn:
        for statement in (
            "INSERT INTO workspace (workspace_id, workspace_name)"
            " VALUES ('ws-mun', 'Member reason')",
            "INSERT INTO dataset (dataset_id, workspace_id, dataset_name)"
            " VALUES ('ds-mun', 'ws-mun', 'Member reason')",
            "INSERT INTO sample_batch (sample_batch_id, dataset_id,"
            " sample_batch_name) VALUES ('sb-mun', 'ds-mun', 'Member reason')",
            "INSERT INTO sample_file (sample_file_id, filename, instrument,"
            ' instrument_type, "datetime", datetime_utc, length, "range", polarity)'
            " VALUES ('sf-mun', 'member-reason.raw', 'instrument-x', 'orbi', now(),"
            " now(), 60.0, CAST('[100.0, 500.0]' AS json), '+')",
            "INSERT INTO sample_item (sample_item_id, sample_batch_id, sample_file_id,"
            " sample_item_name, sample_item_type)"
            " VALUES ('si-mun', 'sb-mun', 'sf-mun', 'si-mun', 'sample')",
            "INSERT INTO batch_peak (batch_peak_id, sample_batch_id, mz, mz_tol_ppm,"
            " candidates) VALUES ('bp-mun', 'sb-mun', 181.07, 3.0,"
            ' CAST(\'[{"formula": "C6H12O6"}]\''
            " AS json))",
            "INSERT INTO batch_peak_occurrence (batch_peak_id, sample_item_id,"
            " sample_peak_id, intensity, tier, candidate)"
            " VALUES ('bp-mun', 'si-mun', 'p-mun', 5000.0, 3, 0)",
        ):
            conn.execute(text(statement))


def _member(engine: Engine) -> dict:
    with engine.connect() as conn:
        return dict(
            conn.execute(
                text(
                    "SELECT * FROM batch_peak_occurrence"
                    " WHERE batch_peak_id = 'bp-mun' AND sample_item_id = 'si-mun'"
                )
            )
            .mappings()
            .one()
        )


def test_an_earlier_member_records_no_reason_and_keeps_what_it_had(
    seeded_alembic_config: Config, seeded_engine: Engine
) -> None:
    upgrade(seeded_alembic_config, PRIOR_REVISION)
    _seed(seeded_engine)
    before = _member(seeded_engine)

    upgrade(seeded_alembic_config, REVISION)
    member = _member(seeded_engine)
    added = {name: member.pop(name) for name in COLUMNS}
    assert added == dict.fromkeys(COLUMNS)
    assert member == before

    downgrade(seeded_alembic_config, PRIOR_REVISION)
    assert _member(seeded_engine) == before
