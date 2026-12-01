"""Seeded test for `d94c6b2f7e18`: a promoted isotope line stores its own
ion (mascope#3682).

Stairway and drift run the chain against an empty database, where the
``UPDATE`` matches nothing. Here promoted lines in the old shape - the
monoisotopic ion in ``ion_formula`` - are seeded at the previous revision
beside the rows the migration must leave alone.

Rows are seeded through raw SQL rather than the ORM: a migration test has to
describe the schema as it was at PRIOR_REVISION.
"""

import json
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

REVISION = "d94c6b2f7e18"
_SCRIPT = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_revision(REVISION)
PRIOR_REVISION = _SCRIPT.down_revision

M0_ION = "C6H12BrO5+"
LINE = "[81Br]C6H12O5+"

PROMOTE = "promote_alternative"

# id -> (source, role, ion_formula, isotope_formula, action, owner id), owners
# first
_ROWS = {
    "pa-m0": ("manual", "M0", M0_ION, None, PROMOTE, None),
    "pa-bare": ("manual", "iso_child", M0_ION, None, PROMOTE, None),
    "pa-named": ("manual", "iso_child", M0_ION, LINE, PROMOTE, None),
    "pa-own-ion": ("manual", "iso_child", LINE, None, PROMOTE, None),
    "pa-owned": ("manual", "iso_child", M0_ION, None, PROMOTE, "pa-m0"),
    "pa-set": ("manual", "iso_child", M0_ION, None, "set_assignment", None),
    "pa-run": ("database", "iso_child", M0_ION, None, None, None),
    # A row that is not `manual`, whatever its provenance says of one.
    "pa-engine": ("database", "iso_child", M0_ION, None, PROMOTE, None),
}


def _seed(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO workspace (workspace_id, workspace_name)"
                " VALUES ('ws-pil', 'Promoted isotope line')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO dataset (dataset_id, workspace_id, dataset_name)"
                " VALUES ('ds-pil', 'ws-pil', 'Promoted isotope line')"
            )
        )
        conn.execute(
            text("""
                INSERT INTO sample_file (sample_file_id, filename, instrument,
                                         instrument_type,
                                         "datetime", datetime_utc, length,
                                         "range", polarity)
                VALUES ('sf-pil', 'promoted-isotope-line.raw', 'instrument-x', 'orbi',
                        :local, :utc, 60.0, CAST('[100.0, 500.0]' AS json), '+')
            """),
            {
                "local": datetime(2026, 11, 1, 12, 0),
                "utc": datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc),
            },
        )
        conn.execute(
            text(
                "INSERT INTO sample_batch (sample_batch_id, dataset_id,"
                " sample_batch_name) VALUES ('sb-pil', 'ds-pil', 'Promoted isotope line')"
            )
        )
        conn.execute(
            text("""
                INSERT INTO sample_item (sample_item_id, sample_batch_id,
                                         sample_file_id, sample_item_name,
                                         sample_item_type, polarity)
                VALUES ('si-pil', 'sb-pil', 'sf-pil', 'si-pil', 'sample', '+')
            """)
        )
        conn.execute(
            text("""
                INSERT INTO peak_assignment_run (peak_assignment_run_id,
                                                 sample_item_id, engine,
                                                 engine_version, status)
                VALUES ('run-pil', 'si-pil', 'mascope', '0.3.0', 'completed')
            """)
        )
        conn.execute(
            text("""
                INSERT INTO peak_assignment (peak_assignment_id,
                                             peak_assignment_run_id,
                                             sample_item_id, sample_peak_id,
                                             sample_peak_mz, sample_peak_intensity,
                                             role, tier, source, assigned_formula,
                                             ion_formula, isotope_formula,
                                             provenance,
                                             owner_peak_assignment_id)
                VALUES (:id, 'run-pil', 'si-pil', :id, 263.0, 100.0, :role,
                        'candidate', :source, 'C6H11BrO5', :ion, :line,
                        CAST(:provenance AS json), :owner)
            """),
            [
                {
                    "id": row_id,
                    "source": source,
                    "role": role,
                    "ion": ion,
                    "line": line,
                    "provenance": json.dumps({"manual": {"action": action}})
                    if action
                    else None,
                    "owner": owner,
                }
                for row_id, (source, role, ion, line, action, owner) in _ROWS.items()
            ],
        )


def _ions(engine: Engine) -> dict:
    with engine.connect() as conn:
        return dict(
            conn.execute(
                text(
                    "SELECT peak_assignment_id, ion_formula FROM peak_assignment"
                    " WHERE sample_item_id = 'si-pil'"
                )
            ).all()
        )


@pytest.fixture(scope="module")
def migrated(seeded_alembic_config: Config, seeded_engine: Engine) -> dict:
    """Seed the rows at the prior revision, apply the migration, read back."""
    upgrade(seeded_alembic_config, PRIOR_REVISION)
    _seed(seeded_engine)
    upgrade(seeded_alembic_config, REVISION)
    return _ions(seeded_engine)


def test_a_promoted_line_that_names_no_formula_names_no_ion(migrated: dict) -> None:
    assert migrated["pa-bare"] is None


def test_a_promoted_line_takes_the_formula_it_names(migrated: dict) -> None:
    assert migrated["pa-named"] == LINE


def test_every_other_row_is_left_as_it_was(migrated: dict) -> None:
    # An ion that names its isotope is the line's own already.
    assert migrated["pa-own-ion"] == LINE
    for row_id in ("pa-m0", "pa-owned", "pa-set", "pa-run", "pa-engine"):
        assert migrated[row_id] == M0_ION, row_id


def test_it_downgrades(
    seeded_alembic_config: Config, seeded_engine: Engine, migrated: dict
) -> None:
    downgrade(seeded_alembic_config, PRIOR_REVISION)
    with seeded_engine.connect() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert version == PRIOR_REVISION
