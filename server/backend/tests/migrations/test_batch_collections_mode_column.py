"""Seeded test for ``sample_batch.collections_mode_id``, added in `e6a2c9d4b1f8`.

The column names the mode version an acquisition batch's collections stand
at. The upgrade backfills it: an acquisition batch whose items are all bound
under one mode lineage stands at the lowest version among the rows they point
at; one with items of two lineages, one with no item, and an analysis batch
stay NULL. Deleting the version sets it NULL; the downgrade drops the column
and keeps the batches.

Rows are seeded through raw SQL rather than the ORM: a migration test has to
describe the schema as it was at PRIOR_REVISION.
"""

from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic.command import downgrade, upgrade
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Engine


# This checkout's migrations, not MASCOPE_PATH's - see conftest.BACKEND_PATH.
_ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"

REVISION = "e6a2c9d4b1f8"
_SCRIPT = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_revision(REVISION)
PRIOR_REVISION = _SCRIPT.down_revision

#: Mode rows: id -> (version, supersedes, active). Lineage one has two
#: versions, lineage two one, and ``im-cm-three`` is made after the upgrade.
_MODES = {
    "im-cm-one-v1": (1, None, False),
    "im-cm-one-v2": (2, "im-cm-one-v1", True),
    "im-cm-two-v1": (1, None, True),
}

#: Batches: id -> (type, the modes its items are bound under, the record the
#: backfill gives it).
_BATCHES = {
    # Items under both versions of one lineage: the lowest.
    "sb-cm-both": ("ACQUISITION", ["im-cm-one-v1", "im-cm-one-v2"], "im-cm-one-v1"),
    # Every item moved onto the newer version: that one.
    "sb-cm-moved": ("ACQUISITION", ["im-cm-one-v2"], "im-cm-one-v2"),
    # Items of two lineages: no record.
    "sb-cm-mixed": ("ACQUISITION", ["im-cm-one-v2", "im-cm-two-v1"], None),
    # No item: no record.
    "sb-cm-empty": ("ACQUISITION", [], None),
    # An item bound under no mode beside one bound under a mode: that one.
    "sb-cm-unbound": ("ACQUISITION", [None, "im-cm-two-v1"], "im-cm-two-v1"),
    # An analysis batch keeps no record.
    "sb-cm-analysis": ("ANALYSIS", ["im-cm-one-v1"], None),
}

_MODE_SQL = """
    INSERT INTO ionization_mode (ionization_mode_id, ionization_mode_name,
        ionization_mode_token, ionization_mode_polarity,
        ionization_mechanism_ids, version, is_active, supersedes_id)
    VALUES (:id, :name, :token, '-', CAST('[]' AS json), :version, :active,
            :supersedes)
"""


def _mode(conn, mode_id: str, version: int, supersedes, active: bool) -> None:
    conn.execute(
        text(_MODE_SQL),
        {
            "id": mode_id,
            "name": f"Collections record {mode_id}",
            "token": f"tok-{mode_id}",
            "version": version,
            "active": active,
            "supersedes": supersedes,
        },
    )


def _seed(engine: Engine) -> None:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO workspace (workspace_id, workspace_name)"
                " VALUES ('ws-cm', 'Collections record')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO dataset (dataset_id, workspace_id, dataset_name)"
                " VALUES ('ds-cm', 'ws-cm', 'Collections record')"
            )
        )
        conn.execute(
            text(
                'INSERT INTO sample_file (sample_file_id, filename, instrument, "datetime",'
                ' datetime_utc, length, "range", polarity, instrument_type, method_file)'
                " VALUES ('sf-cm', 'collections-record.raw', 'instrument-A', :local,"
                " :utc, 60.0, CAST('[100.0, 500.0]' AS json), '-', 'orbi', 'a.meth')"
            ),
            {"local": now.replace(tzinfo=None), "utc": now},
        )
        for mode_id, (version, supersedes, active) in _MODES.items():
            _mode(conn, mode_id, version, supersedes, active)
        for batch_id, (batch_type, modes, _) in _BATCHES.items():
            conn.execute(
                text(
                    "INSERT INTO sample_batch (sample_batch_id, dataset_id,"
                    " sample_batch_name, sample_batch_type, polarity)"
                    " VALUES (:id, 'ds-cm', :id, :type, '-')"
                ),
                {"id": batch_id, "type": batch_type},
            )
            for n, mode_id in enumerate(modes):
                conn.execute(
                    text(
                        "INSERT INTO sample_item (sample_item_id, sample_batch_id,"
                        " sample_file_id, sample_item_name, sample_item_type,"
                        " polarity, ionization_mode_id)"
                        " VALUES (:id, :batch, 'sf-cm', :id, :type, '-', :mode)"
                    ),
                    {
                        "id": f"si{n}-{batch_id[6:]}",
                        "batch": batch_id,
                        "type": batch_type,
                        "mode": mode_id,
                    },
                )


def _column(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        return [
            row.data_type
            for row in conn.execute(
                text(
                    "SELECT data_type FROM information_schema.columns"
                    " WHERE table_name = 'sample_batch'"
                    " AND column_name = 'collections_mode_id'"
                )
            )
        ]


def _records(engine: Engine) -> dict[str, str | None]:
    with engine.connect() as conn:
        return dict(
            conn.execute(
                text(
                    "SELECT sample_batch_id, collections_mode_id FROM sample_batch"
                    " WHERE sample_batch_id LIKE 'sb-cm-%'"
                )
            ).all()
        )


@pytest.fixture(scope="module")
def migrated(seeded_alembic_config: Config, seeded_engine: Engine) -> Engine:
    """Seed the batches at the prior revision and upgrade."""
    upgrade(seeded_alembic_config, PRIOR_REVISION)
    assert _column(seeded_engine) == []
    _seed(seeded_engine)
    upgrade(seeded_alembic_config, REVISION)
    return seeded_engine


def test_the_upgrade_backfills_by_the_lineage_rule(migrated: Engine) -> None:
    expected = {batch_id: record for batch_id, (_, _, record) in _BATCHES.items()}
    assert _records(migrated) == expected


def test_deleting_the_version_clears_the_record(migrated: Engine) -> None:
    with migrated.begin() as conn:
        _mode(conn, "im-cm-three", 1, None, True)
        conn.execute(
            text(
                "INSERT INTO sample_batch (sample_batch_id, dataset_id,"
                " sample_batch_name, sample_batch_type, polarity,"
                " collections_mode_id)"
                " VALUES ('sb-cm-later', 'ds-cm', 'later', 'ACQUISITION', '-',"
                " 'im-cm-three')"
            )
        )
    assert _records(migrated)["sb-cm-later"] == "im-cm-three"
    with migrated.begin() as conn:
        conn.execute(
            text("DELETE FROM ionization_mode WHERE ionization_mode_id = 'im-cm-three'")
        )
    assert _records(migrated)["sb-cm-later"] is None


def test_downgrade_drops_the_column_and_keeps_the_batches(
    migrated: Engine, seeded_alembic_config: Config
) -> None:
    count = len(_records(migrated))
    downgrade(seeded_alembic_config, PRIOR_REVISION)
    assert _column(migrated) == []
    with migrated.connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM sample_batch"
                    " WHERE sample_batch_id LIKE 'sb-cm-%'"
                )
            ).scalar_one()
            == count
        )
    upgrade(seeded_alembic_config, REVISION)
    assert _column(migrated) == ["character varying"]
