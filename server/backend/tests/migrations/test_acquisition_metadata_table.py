"""Seeded test for `ef618f605378`, the acquisition metadata table.

The revision makes ``acquisition_metadata``: one row per (file, part), the
empty part key the whole file, a JSONB object of values, who wrote it last.
What there is to pin: a row defaults to the whole file and no values; a
second row for the same file and part is refused; the rows go with their
file and outlive the account that wrote them; the values are GIN-indexed;
and the downgrade drops the table and leaves the files.

Rows are seeded through raw SQL, as the other seeded migration tests are: the
ORM maps the schema at head.
"""

from pathlib import Path

import pytest
from alembic.command import downgrade, upgrade
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError


# This checkout's migrations, not MASCOPE_PATH's - see conftest.BACKEND_PATH.
_ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"

REVISION = "ef618f605378"
_SCRIPT = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_revision(REVISION)
PRIOR_REVISION = _SCRIPT.down_revision

_FILE = (
    "INSERT INTO sample_file (sample_file_id, filename, instrument, datetime,"
    " datetime_utc, length, range, polarity, instrument_type)"
    " VALUES (:id, :id || '.raw', 'Meta-1', now(), now(), 60.0, '[50, 750]',"
    " '+', 'orbi')"
)
_ROW = (
    "INSERT INTO acquisition_metadata (acquisition_metadata_id, sample_file_id,"
    " created_utc, modified_utc) VALUES (:id, :file, now(), now())"
)


@pytest.fixture(scope="module")
def upgraded(seeded_alembic_config: Config, seeded_engine: Engine) -> Engine:
    """A file from before the revision; then the migration applied."""
    upgrade(seeded_alembic_config, PRIOR_REVISION)
    with seeded_engine.begin() as conn:
        conn.execute(text(_FILE), {"id": "metafilebefore01"})
    upgrade(seeded_alembic_config, REVISION)
    return seeded_engine


def test_a_row_defaults_to_the_whole_file_and_no_values(upgraded: Engine):
    with upgraded.begin() as conn:
        conn.execute(text(_ROW), {"id": "metarowdefault01", "file": "metafilebefore01"})
        row = (
            conn.execute(
                text(
                    "SELECT part_key, values, modified_by_user_id"
                    " FROM acquisition_metadata WHERE acquisition_metadata_id = :id"
                ),
                {"id": "metarowdefault01"},
            )
            .mappings()
            .one()
        )
        conn.execute(text("DELETE FROM acquisition_metadata"))
    assert row["part_key"] == ""
    assert row["values"] == {}
    assert row["modified_by_user_id"] is None


def test_one_row_per_file_and_part(upgraded: Engine):
    with upgraded.begin() as conn:
        conn.execute(text(_ROW), {"id": "metarowfirst0001", "file": "metafilebefore01"})
        conn.execute(
            text(
                "INSERT INTO acquisition_metadata (acquisition_metadata_id,"
                " sample_file_id, part_key, created_utc, modified_utc)"
                " VALUES ('metarowpart00001', 'metafilebefore01', 'w1', now(), now())"
            )
        )
    with pytest.raises(IntegrityError):
        with upgraded.begin() as conn:
            conn.execute(
                text(_ROW), {"id": "metarowsecond001", "file": "metafilebefore01"}
            )
    with upgraded.begin() as conn:
        conn.execute(text("DELETE FROM acquisition_metadata"))


def test_the_rows_go_with_their_file_and_outlive_the_writer(upgraded: Engine):
    with upgraded.begin() as conn:
        conn.execute(text(_FILE), {"id": "metafilegoing001"})
        user_id = conn.execute(
            text(
                'INSERT INTO "user" (email, username, hashed_password, is_active,'
                " is_superuser, is_verified, registered_at) VALUES ('meta-writer@test.com',"
                " 'meta_writer', 'x', true, false, false, now()) RETURNING id"
            )
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO acquisition_metadata (acquisition_metadata_id,"
                " sample_file_id, values, created_utc, modified_utc,"
                " modified_by_user_id) VALUES ('metarowwriter001',"
                " 'metafilebefore01', '{\"site\": \"S\"}', now(), now(), :user)"
            ),
            {"user": user_id},
        )
        conn.execute(text(_ROW), {"id": "metarowgoing0001", "file": "metafilegoing001"})

        conn.execute(text('DELETE FROM "user" WHERE id = :user'), {"user": user_id})
        conn.execute(
            text("DELETE FROM sample_file WHERE sample_file_id = 'metafilegoing001'")
        )
        left = dict(
            conn.execute(
                text(
                    "SELECT acquisition_metadata_id, modified_by_user_id"
                    " FROM acquisition_metadata"
                )
            ).all()
        )
        conn.execute(text("DELETE FROM acquisition_metadata"))
    assert left == {"metarowwriter001": None}


def test_the_values_are_gin_indexed(upgraded: Engine):
    with upgraded.connect() as conn:
        method = conn.execute(
            text(
                "SELECT am.amname FROM pg_index i"
                " JOIN pg_class c ON c.oid = i.indexrelid"
                " JOIN pg_am am ON am.oid = c.relam"
                " WHERE c.relname = 'ix_acquisition_metadata_values'"
            )
        ).scalar_one()
    assert method == "gin"


def test_the_downgrade_drops_the_table_and_keeps_the_files(
    upgraded: Engine, seeded_alembic_config: Config
):
    """Run last: it leaves the database at the prior revision."""
    with upgraded.begin() as conn:
        conn.execute(text(_ROW), {"id": "metarowdown00001", "file": "metafilebefore01"})
    downgrade(seeded_alembic_config, PRIOR_REVISION)
    assert "acquisition_metadata" not in set(inspect(upgraded).get_table_names())
    with upgraded.connect() as conn:
        files = conn.execute(
            text(
                "SELECT count(*) FROM sample_file WHERE sample_file_id = 'metafilebefore01'"
            )
        ).scalar_one()
    assert files == 1

    # And up again, from the state the downgrade left.
    upgrade(seeded_alembic_config, REVISION)
    assert "acquisition_metadata" in set(inspect(upgraded).get_table_names())
