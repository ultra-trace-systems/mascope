"""The assignment storage script's own logic.

``tooling/assignment_perf/storage.py`` reads what peak assignment keeps in an
env's database. What runs against a database is exercised by running it;
here: the one scan it builds per table, how its answer is read back, what two
snapshots differ in, and the tables. No database.
"""

import importlib.util
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3] / "tooling" / "assignment_perf"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        f"assignment_perf_{name}", ROOT / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


storage = _load("storage")


COLUMNS = [
    {"name": "batch_peak_id", "type": "character varying"},
    {"name": "members", "type": "json"},
    {"name": "records", "type": "jsonb"},
]


# --- the scan of a table's columns ---------------------------------------------


def test_one_scan_sums_every_column_and_a_json_columns_text():
    sql = storage.column_select("batch_peak_run_anchor", COLUMNS)
    assert sql.count(" from ") == 1
    assert 'from "batch_peak_run_anchor"' in sql
    assert 'sum(pg_column_size("batch_peak_id"))' in sql
    assert 'count("members")' in sql
    # The text of a JSON column only: a string column's stored size is its text.
    assert 'octet_length("members"::text)' in sql
    assert 'octet_length("records"::text)' in sql
    assert 'octet_length("batch_peak_id"' not in sql


def test_a_column_name_is_quoted():
    sql = storage.column_select("t", [{"name": 'odd"name', "type": "text"}])
    assert '"odd""name"' in sql


def test_the_scans_answer_is_read_largest_column_first():
    row = {"n": 10, "s0": 170, "c0": 10, "s1": 9000, "c1": 4, "t1": 30000}
    row |= {"s2": 500, "c2": 10, "t2": 450}
    rows, columns = storage.columns_of(COLUMNS, row)
    assert rows == 10
    assert [c["name"] for c in columns] == ["members", "records", "batch_peak_id"]
    assert columns[0] == {
        "name": "members",
        "type": "json",
        "stored_bytes": 9000,
        "not_null": 4,
        "text_bytes": 30000,
    }
    assert "text_bytes" not in columns[2]


def test_a_json_columns_keys_are_read_with_its_own_kinds_functions():
    json_sql = storage.keys_select("t", "members", "json")
    assert "json_each(" in json_sql and "json_typeof(" in json_sql
    assert "jsonb" not in json_sql
    jsonb_sql = storage.keys_select("t", "records", "jsonb")
    assert "jsonb_each(" in jsonb_sql and "jsonb_typeof(" in jsonb_sql
    # A scalar in the column has no keys and is left out.
    assert "= 'object'" in json_sql


def test_keys_are_read_under_a_path_and_through_the_arrays_on_the_way():
    sql = storage.keys_select(
        "batch_peak_run", "summary", "json", ("stages", "outcomes")
    )
    # One step per key, each read off the objects of the step before: an
    # array there stands for its elements.
    assert "s1 as (select o.v -> 'stages' as v" in sql
    assert "s2 as (select o.v -> 'outcomes' as v" in sql
    assert sql.count("json_array_elements(") == 3
    assert "from s2" in sql.split("select e.key")[1]
    # The whole column is the empty path: one step, the column itself.
    whole = storage.keys_select("t", "members", "json")
    assert "s1 as" not in whole and "from s0" in whole.split("select e.key")[1]


def test_a_path_that_is_not_plain_keys_is_refused():
    with pytest.raises(ValueError):
        storage.keys_select("t", "c", "json", ("a'}; drop table t; --",))


def test_the_keys_table_gives_each_keys_share():
    text = storage.render_keys(
        [
            {"key": "route_fact", "rows": 2, "text_bytes": 3 * 2**20},
            {"key": "pairs", "rows": 2, "text_bytes": 2**20},
        ],
        "batch_peak_run.summary.stages",
    )
    assert "key of `batch_peak_run.summary.stages`" in text
    assert "| `route_fact` | 2 | 3,072 | 75 % |" in text


# --- two snapshots ---------------------------------------------------------------


def _table(**over):
    base = {
        "heap_bytes": 8192,
        "index_bytes": 8192,
        "toast_bytes": 0,
        "total_bytes": 16384,
        "live_rows": 10,
        "dead_rows": 0,
        "inserted": 10,
        "updated": 0,
        "updated_in_place": 0,
        "deleted": 0,
        "vacuums": 0,
    }
    return base | over


def _snap(tables, wal=0, size=0, batch=None):
    return {
        "database": "mascope_x",
        "utc": "2027-01-01T00:00:00Z",
        "database_bytes": size,
        "wal_position": wal,
        "batch": batch,
        "tables": tables,
    }


def test_a_step_is_the_later_counters_less_the_earlier_ones():
    before = _snap({"batch_peak": _table(rows=10)}, wal=1000, size=5 * 2**20)
    after = _snap(
        {
            "batch_peak": _table(
                rows=12,
                inserted=12,
                updated=40,
                updated_in_place=10,
                dead_rows=30,
                heap_bytes=24576,
                total_bytes=32768,
            )
        },
        wal=1000 + 3 * 2**20,
        size=6 * 2**20,
    )
    diff = storage.difference(before, after)
    assert diff["wal_bytes"] == 3 * 2**20
    assert diff["database_bytes"] == 2**20
    assert diff["tables"]["batch_peak"] == {
        "inserted": 2,
        "updated": 40,
        "updated_in_place": 10,
        "deleted": 0,
        "vacuums": 0,
        "heap_bytes": 16384,
        "index_bytes": 0,
        "toast_bytes": 0,
        "total_bytes": 16384,
        "dead_rows": 30,
        "rows": 2,
    }


def test_a_table_nothing_wrote_to_is_left_out_and_a_new_one_counts_from_zero():
    before = _snap({"user": _table()})
    after = _snap({"user": _table(), "batch_peak_run": _table(rows=1, inserted=1)})
    diff = storage.difference(before, after)
    assert list(diff["tables"]) == ["batch_peak_run"]
    assert diff["tables"]["batch_peak_run"]["inserted"] == 1
    assert diff["tables"]["batch_peak_run"]["rows"] == 1


def test_a_table_without_counted_rows_falls_back_to_the_statistics():
    before = _snap({"sample_item": _table(live_rows=4)})
    after = _snap({"sample_item": _table(live_rows=5, inserted=11)})
    assert storage.difference(before, after)["tables"]["sample_item"]["rows"] == 1


def test_the_batchs_counts_are_given_with_their_change():
    counts = {"sample_batch_id": "b", "samples": 4, "members": 100}
    before = _snap({}, batch=counts)
    after = _snap({}, batch=counts | {"samples": 5, "members": 160})
    assert storage.difference(before, after)["batch"] == {
        "samples": (5, 1),
        "members": (160, 60),
    }
    # A snapshot taken without a batch has nothing to compare.
    assert storage.difference(_snap({}), after)["batch"] == {}


# --- the tables -------------------------------------------------------------------


def _full_snapshot():
    anchor = _table(
        rows=100,
        heap_bytes=2 * 2**20,
        index_bytes=2**19,
        toast_bytes=6 * 2**20,
        total_bytes=int(8.5 * 2**20),
        updated=50,
        updated_in_place=25,
        columns=[
            {
                "name": "members",
                "type": "json",
                "stored_bytes": 6 * 2**20,
                "not_null": 100,
                "text_bytes": 20 * 2**20,
                "keys": [{"key": "s1", "rows": 100, "text_bytes": 5 * 2**20}],
            },
            {
                "name": "mz",
                "type": "double precision",
                "stored_bytes": 800,
                "not_null": 100,
            },
        ],
        indexes=[
            {
                "name": "batch_peak_run_anchor_pkey",
                "bytes": 2**19,
                "scans": 7,
                "unique": True,
                "primary": True,
                "predicate": None,
                "columns": "batch_peak_run_id, batch_peak_id",
            },
            {
                "name": "ix_never_used",
                "bytes": 2**18,
                "scans": 0,
                "unique": False,
                "primary": False,
                "predicate": "(mz IS NOT NULL)",
                "columns": "mz",
            },
        ],
    )
    return _snap(
        {"batch_peak_run_anchor": anchor, "sample_item": _table(total_bytes=2**20)},
        size=10 * 2**20,
        batch={
            "sample_batch_id": "b",
            "samples": 4,
            "samples_with_members": 4,
            "batch_peaks": 100,
            "members": 400,
            "passes_kept": 1,
            "pass_anchors_kept": 100,
            "sample_runs_kept": 0,
            "sample_ledger_rows": 0,
        },
    )


def test_the_table_gives_the_ledgers_share_and_its_cost_per_sample_and_member():
    text = storage.render(_full_snapshot())
    assert "the assignment ledger 8.5 MB of it (85 %)" in text
    assert "The ledger per sample: 2,176 kB" in text
    assert "The ledger per member: 22,282 B" in text
    assert "| every other table (1) | | 1.0 " in text


def test_the_table_sets_the_heap_and_toast_against_what_the_columns_hold():
    # 2 MB of heap and 6 MB of TOAST for 6 MB in the columns.
    row = next(
        line
        for line in storage.render(_full_snapshot()).splitlines()
        if line.startswith("| `batch_peak_run_anchor` | 100 |")
    )
    assert "| 2.0 | 0.5 | 6.0 | 6.0 | 1.3 |" in row
    # A table too small to say is not given a ratio.
    assert storage._over({"heap_bytes": 8192, "toast_bytes": 0, "columns": []}) == "-"


def test_the_table_names_each_index_with_its_scans_and_its_predicate():
    text = storage.render(_full_snapshot())
    assert "`batch_peak_run_anchor_pkey` (primary)" in text
    assert "| mz where (mz IS NOT NULL) | 0.2 | 0 |" in text


def test_the_table_leaves_out_a_small_column_and_ranks_a_json_columns_keys():
    text = storage.render(_full_snapshot())
    assert "| `batch_peak_run_anchor` | `members` | json | 6.0 | 100 %" in text
    assert "`mz`" not in text.split("Columns, by stored bytes")[1]
    assert "| `batch_peak_run_anchor.members` | `s1` | 100 | 5.0 | 25 % |" in text


def test_a_steps_table_ranks_the_tables_by_the_rows_written():
    before = _snap({"a": _table(), "b": _table()})
    after = _snap(
        {
            "a": _table(inserted=11),
            "b": _table(updated=500, updated_in_place=100, dead_rows=400),
        },
        wal=2**20,
    )
    text = storage.render_difference(storage.difference(before, after))
    assert "the cluster wrote 1.0 MB of WAL" in text
    rows = [line for line in text.splitlines() if line.startswith("| `")]
    assert rows[0].startswith("| `b` | +0 | 0 | 500 | 20 % | 0 | +400 |")
    assert rows[1].startswith("| `a` |")
