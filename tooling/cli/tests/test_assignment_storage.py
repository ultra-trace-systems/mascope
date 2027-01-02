"""The assignment storage script's own logic.

``tooling/assignment_perf/storage.py`` reads what peak assignment keeps in an
env's database. What runs against a database is exercised by running it;
here: the one scan it builds per table, how its answer is read back, what two
snapshots differ in, and the tables. No database.
"""

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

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


# --- a batch peak's records, before and after --------------------------------------


def _dump(records, runs):
    return {
        "sample_batch_id": "b",
        "runs": runs,
        "stage_of_key": {"batch_checks": "batch_checks", "series": "series"},
        "records": records,
    }


def _check(run, version, **over):
    return {"batch_peak_run_id": run, "version": version, "r": 0.9} | over


def test_a_record_written_again_differs_by_its_run_then_by_its_version():
    before = _dump({"p": {"batch_checks": _check("run1", 1)}}, ["run1"])
    again = _dump({"p": {"batch_checks": _check("run2", 1)}}, ["run1", "run2"])
    later = _dump({"p": {"batch_checks": _check("run2", 2)}}, ["run2"])
    row = storage.moved(before, again)["keys"]["batch_checks"]
    assert (row["both"], row["stored"], row["no_run"], row["no_version"]) == (
        1,
        1,
        0,
        0,
    )
    # The first dump's run was pruned from the second's: both lists are read.
    row = storage.moved(before, later)["keys"]["batch_checks"]
    assert (row["stored"], row["no_run"], row["no_version"]) == (1, 1, 0)
    assert not row["fields"]


def test_a_run_named_deeper_in_a_record_is_set_aside_too():
    record = {"facts": [{"co_variation_run_id": "run1", "r": 1}], "version": 3}
    assert storage.set_aside(record, {"run1"}) == {"facts": [{"r": 1}], "version": 3}
    assert storage.set_aside(record, {"run1"}, versions=True) == {"facts": [{"r": 1}]}


def test_a_record_that_moved_names_its_fields():
    before = _dump({"p": {"batch_checks": _check("run1", 1)}}, ["run1"])
    after = _dump({"p": {"batch_checks": _check("run2", 2, r=0.8)}}, ["run2"])
    row = storage.moved(before, after)["keys"]["batch_checks"]
    assert (row["stored"], row["no_run"], row["no_version"]) == (1, 1, 1)
    assert dict(row["fields"]) == {"r": 1}


def test_a_moved_field_is_a_path_and_a_list_says_how_it_moved():
    fields = storage.moved_fields
    assert fields({"a": {"b": 1}}, {"a": {"b": 2}, "c": 1}) == {"a.b", "c"}
    assert fields({"a": [1, 2]}, {"a": [2, 1]}) == {"a[] (order)"}
    assert fields({"a": [1]}, {"a": [1, 2]}) == {"a[] (length)"}
    assert fields({"a": [{"b": 1, "c": 1}]}, {"a": [{"b": 2, "c": 1}]}) == {"a[].b"}
    assert fields([], []) == set()
    # A map by sample is one field, however many samples moved in it.
    by_sample = ({"m": {"aB3dEfGh1jKlMn0p": 1}}, {"m": {"aB3dEfGh1jKlMn0p": 2}})
    assert fields(*by_sample) == {"m.{id}"}
    assert fields({"membersrewritten": 1}, {}) == {"membersrewritten"}
    # A record that is one value has no field to name.
    assert fields(3, 4) == {"(its value)"}


def test_records_that_came_or_went_are_not_counted_as_moved():
    before = _dump({"p": {"series": {"n": 1}}, "q": {}}, [])
    after = _dump({"p": {"blend": {"n": 1}}, "r": {}}, [])
    found = storage.moved(before, after)
    assert (found["batch_peaks"], found["only_before"], found["only_after"]) == (
        1,
        1,
        1,
    )
    assert (found["keys"]["series"]["gone"], found["keys"]["series"]["both"]) == (1, 0)
    assert found["keys"]["blend"]["new"] == 1
    # No stage owns the key: the consensus's own.
    assert found["keys"]["blend"]["stage"] == storage.NO_STAGE


def test_the_moved_table_gives_each_record_its_share_and_a_total():
    records = {str(i): {"batch_checks": _check("run1", 1)} for i in range(4)}
    later = {str(i): {"batch_checks": _check("run2", 2)} for i in range(4)}
    later["0"]["batch_checks"]["r"] = 0.1
    text = storage.render_moved(
        storage.moved(_dump(records, ["run1"]), _dump(later, ["run2"]))
    )
    cells = "| 4 | 0 | 0 | 4 (100 %) | 4 (100 %) | 1 (25 %) |"
    assert f"| batch_checks | `batch_checks` {cells} `r` 1 |" in text
    assert f"| all | {cells} |" in text


def test_the_moved_table_names_the_most_moved_fields_and_counts_the_rest():
    after = _check("run1", 1, a=1, b=1, c=1, d=1, e=1)
    text = storage.render_moved(
        storage.moved(
            _dump({"p": {"batch_checks": _check("run1", 1)}}, ["run1"]),
            _dump({"p": {"batch_checks": after}}, ["run1"]),
        )
    )
    assert "`a` 1, `b` 1, `c` 1, `d` 1, 1 more |" in text


# --- who writes and reads the batch peaks ------------------------------------------


def test_an_update_of_the_batch_peaks_is_told_with_its_columns():
    assert storage.updated_columns(
        "UPDATE batch_peak SET provenance=$1::JSON, consensus_tier=$2::VARCHAR "
        "WHERE batch_peak.batch_peak_id = $3::VARCHAR"
    ) == ("consensus_tier", "provenance")
    assert storage.updated_columns("UPDATE batch_peak_run SET status=$1") is None
    assert storage.updated_columns("SELECT batch_peak.mz FROM batch_peak") is None


def test_a_whole_row_select_asks_for_every_column():
    columns = ["batch_peak_id", "mz"]
    whole = "SELECT batch_peak.batch_peak_id, batch_peak.mz \nFROM batch_peak"
    assert storage.selects_whole_row(whole, columns)
    assert not storage.selects_whole_row(
        "SELECT batch_peak.batch_peak_id \nFROM batch_peak WHERE batch_peak.mz > 1",
        columns,
    )
    # Another column whose name starts the same is not it.
    assert not storage.selects_whole_row(
        "SELECT batch_peak.batch_peak_id, batch_peak.mz_tol_ppm \nFROM batch_peak",
        columns,
    )


def test_the_caller_is_the_backend_function_behind_the_greenlet():
    greenlet = pytest.importorskip("greenlet")

    def compiled(path, source):
        scope = {"storage": storage, "greenlet": greenlet}
        exec(compile(source, path, "exec"), scope)
        return scope

    package = f"{storage.BACKEND}api{storage.os.sep}"
    # A database helper asks for the stage: its frame is passed over.
    helper = compiled(
        f"{storage.BACKEND}db{storage.os.sep}h.py", "def ask(f): return f()"
    )
    stage = compiled(
        f"{package}batch_checks.py",
        "def write(ask):\n    return greenlet.greenlet(lambda_).switch(ask)\n",
    )
    stage["lambda_"] = lambda ask: ask(storage.caller)
    assert stage["write"](helper["ask"]) == "batch_checks.write"
    assert storage.caller() == "unknown"
    # Dating the ledger, or marking a stage stale, writes the step's own
    # changes out first.
    for name in ("touch_ledger", "mark_stale", "mark_every_stage_stale"):
        last = compiled(f"{package}batch_runs.py", f"def {name}(f): return f()")
        stage["lambda_"] = lambda ask, last=last[name]: last(storage.caller)
        assert stage["write"](None) == "batch_checks.write"


def test_a_caller_inside_a_function_is_named_with_it():
    scope = {"storage": storage}
    source = "def write():\n    def one(): return storage.caller()\n    return one()\n"
    path = f"{storage.BACKEND}api{storage.os.sep}batch_checks.py"
    exec(compile(source, path, "exec"), scope)
    assert scope["write"]() == "batch_checks.write.one"


def test_touches_are_counted_per_stage_caller_and_columns():
    stage = ["series"]
    counted = storage.Touches(["batch_peak_id"], lambda: stage[0])
    counted.count("UPDATE batch_peak SET provenance=$1 WHERE x", 10)
    counted.count("UPDATE batch_peak SET provenance=$1 WHERE x", 5)
    # A driver that does not know how many rows it touched says -1.
    counted.count("UPDATE batch_peak SET mz=$1 WHERE x", -1)
    stage[0] = "level"
    counted.count("SELECT batch_peak.batch_peak_id FROM batch_peak", 7)
    counted.count("SELECT 1", 1)
    assert [
        (t["what"], t["stage"], t["columns"], t["statements"], t["rows"])
        for t in counted.listed()
    ] == [
        ("update", "series", ["provenance"], 2, 15),
        ("update", "series", ["mz"], 1, 0),
        ("select", "level", [], 1, 7),
    ]


def test_a_batch_of_updates_counts_every_row_it_was_given():
    sqlalchemy = pytest.importorskip("sqlalchemy")
    counted = storage.Touches(["batch_peak_id", "mz"], lambda: "fold")
    counted.attach()
    engine = sqlalchemy.create_engine("sqlite://")
    with engine.begin() as connection:
        run = lambda sql, *rows: connection.execute(sqlalchemy.text(sql), *rows)  # noqa: E731
        run("CREATE TABLE batch_peak (batch_peak_id TEXT, mz REAL)")
        rows = [{"i": "a"}, {"i": "b"}, {"i": "c"}]
        run("INSERT INTO batch_peak VALUES (:i, 1.0)", rows)
        # One statement of many rows, as a flush sends them, and one of its own.
        run("UPDATE batch_peak SET mz=2 WHERE batch_peak_id = :i", rows)
        run("UPDATE batch_peak SET mz=3 WHERE mz = 2")
    assert [(t["statements"], t["rows"]) for t in counted.listed()] == [(2, 6)]


def test_a_batch_of_updates_is_counted_where_the_driver_says_minus_one(monkeypatch):
    sqlalchemy = pytest.importorskip("sqlalchemy")
    heard = []
    monkeypatch.setattr(sqlalchemy.event, "listen", lambda *a: heard.append(a[2]))
    counted = storage.Touches(["batch_peak_id"], lambda: "fold")
    counted.attach()
    sql = "UPDATE batch_peak SET mz=$1 WHERE batch_peak.batch_peak_id = $2"
    # asyncpg's cursor after a batch of updates, which SQLite's does not show.
    cursor = SimpleNamespace(rowcount=-1)
    heard[0](None, cursor, sql, [(2.0, "a"), (2.0, "b"), (2.0, "c")], None, True)
    assert [(t["statements"], t["rows"]) for t in counted.listed()] == [(1, 3)]


@pytest.mark.parametrize(
    "use, reasons, refused",
    [
        ("again", ["engine_changed"], True),
        ("foldin", ["library_changed"], True),
        ("again", [], False),
        ("foldin", [], False),
        # A whole pass folds every sample: nothing to refuse.
        ("whole", ["no_batch_peaks"], False),
    ],
)
def test_a_pass_that_would_fold_first_is_refused_before_it_runs(
    use, reasons, refused, monkeypatch, tmp_path
):
    ran = []

    class Ran(Exception):
        """The run got past the check."""

    async def nothing():
        pass

    async def needs_fold(batch):
        assert batch == "b1"
        return reasons

    async def batch_size(batch):
        ran.append(batch)
        raise Ran

    stages = [SimpleNamespace(stage=SimpleNamespace(value="series"))]
    table = SimpleNamespace(columns=[])
    package = "mascope_backend.api.new.peak_assignments"
    for name, attributes in {
        "perf": {"_start": nothing, "_batch_size": batch_size},
        "mascope_backend": {},
        "mascope_backend.api": {},
        "mascope_backend.api.new": {},
        package: {},
        f"{package}.batch_stages": {"STAGES": stages, "needs_fold": needs_fold},
        "mascope_backend.db": {},
        "mascope_backend.db.models": {"BatchPeak": SimpleNamespace(__table__=table)},
    }.items():
        module = ModuleType(name)
        vars(module).update(attributes)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(storage.Touches, "attach", lambda self: None)

    out = tmp_path / "run.json"
    with pytest.raises(SystemExit if refused else Ran) as stopped:
        asyncio.run(storage.touches(use, "b1", str(out)))
    if refused:
        assert reasons[0] in str(stopped.value)
    assert ran == ([] if refused else ["b1"])
    assert not out.exists()


def test_a_span_is_the_stage_and_whether_it_judges():
    def scope(kind, name):
        return type("Scope", (), {"kind": kind, "name": name})()

    step, stage = scope("step", "pass"), scope("stage", "series")
    assert storage.span_of([step, stage]) == "series"
    judging = [step, stage, scope("judge_again", "series"), scope("judging", "s1")]
    assert storage.span_of(judging) == "series, judging"
    assert storage.span_of([step]) == "pass, outside a stage"
    assert storage.span_of([]) == "outside"


def test_the_touches_table_gives_updates_per_batch_peak_and_the_readers():
    def touch(what, stage, caller, columns, n, rows):
        return dict(
            what=what,
            stage=stage,
            caller=caller,
            columns=columns,
            statements=n,
            rows=rows,
        )

    text = storage.render_touches(
        {
            "use": "whole",
            "n": 4,
            "commit": "abc",
            "batch_peaks": 100,
            "touches": [
                touch("update", "fold", "f.g", ["mz"], 1, 50),
                touch("update", "fold", "f.g", ["provenance"], 2, 100),
                touch("select", "fold", "r.a", [], 1, 100),
                touch("select", "level", "r.b", [], 2, 200),
                touch("select", "fold", "r.b", [], 3, 300),
            ],
        }
    )
    assert "100 batch peaks, 150 row updates (1.5 per batch peak), 100 of them" in text
    assert "| fold | `f.g` | 3 | 150 | 1.50 | 100 |" in text
    assert "Whole rows selected 6 times, 600 rows" in text
    rows = [line for line in text.splitlines() if line.startswith("| `r.")]
    assert rows == [
        "| `r.b` | 5 | 500 | level 2, fold 3 |",
        "| `r.a` | 1 | 100 | fold 1 |",
    ]
