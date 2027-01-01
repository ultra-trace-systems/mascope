"""The batch steps' timing script's own logic (MAS-1363).

``tooling/assignment_perf/steps.py`` times the steps that measure a batch
decision on a sample, on a dev env. What runs against a database is
exercised by running it; here: how two runs' judged rows and two stored
states are compared, the table, and the timers' bookkeeping. No database.
"""

import asyncio
import importlib.util
import sys
import types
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


steps = _load("steps")


def _row(step="search", peak="p1", **over):
    row = {
        "step": step,
        "sample": "s1",
        "peak": peak,
        "role": "M0",
        "formula": "C6H12O6",
        "mechanism": "m1",
        "tier": "assigned",
        "level": "5a",
        "density": 1,
        "rival_set": {"rivals": []},
        "identification_level": {"level": "5a"},
    }
    return {**row, **over}


# --- rows ---------------------------------------------------------------------


def test_equal_rows_differ_in_nothing():
    counts = steps.compare_rows([_row(), _row(peak="p2")], [_row(peak="p2"), _row()])
    assert counts["search: rows"] == 2
    assert not [key for key, value in counts.items() if "differs" in key and value]
    assert counts["rows only in the first"] == counts["rows only in the second"] == 0


@pytest.mark.parametrize("reading", steps.ROW_READINGS)
def test_each_reading_is_compared(reading):
    counts = steps.compare_rows([_row()], [_row(**{reading: "other"})])
    assert counts[f"search: {reading} differs"] == 1
    assert sum(value for key, value in counts.items() if "differs" in key) == 1


def test_a_row_in_one_run_only_is_counted_and_a_repeat_compared_in_order():
    one = [_row(), _row(tier="candidate"), _row(peak="p9")]
    two = [_row(), _row(tier="assigned")]
    counts = steps.compare_rows(one, two)
    assert counts["rows only in the first"] == 1
    assert counts["search: rows"] == 2
    assert counts["search: tier differs"] == 1
    counts = steps.compare_rows([_row(), _row()], [_row()])
    assert counts["search: judged a different number of times"] == 1


def test_a_row_is_recorded_without_the_id_a_line_inherits_its_level_from():
    ctx = types.SimpleNamespace(sample=types.SimpleNamespace(sample_item_id="s1"))
    row = {
        "sample_peak_id": "p2",
        "role": "iso_child",
        "assigned_formula": "C6H12O6",
        "ionization_mechanism_id": "m1",
        "tier": "assigned",
        "level": "5a",
        "provenance": {
            "candidate_density": 2,
            "rival_set": {"rivals": [{"formula": "C7H16O5"}]},
            "identification_level": {"level": "5a", "inherited_from": "an-id"},
        },
    }
    record = steps.row_record("judge", ctx, row)
    assert record["identification_level"] == {"level": "5a"}
    assert (record["step"], record["sample"], record["peak"]) == ("judge", "s1", "p2")
    assert record["density"] == 2
    assert record["rival_set"] == {"rivals": [{"formula": "C7H16O5"}]}


# --- the stored state -----------------------------------------------------------


def _member(sample, peak, anchor, **over):
    return {
        "batch_peak_id": anchor,
        "sample_item_id": sample,
        "sample_peak_id": peak,
        "tier": 1,
        "level": 3,
        "owner_batch_peak_id": None,
        "fit_score": 0.81234567,
        **over,
    }


def _state(member_over=None, anchor_ids=("bp-a", "bp-b"), digest=None):
    a, b = anchor_ids
    members = [
        _member("s1", "p1", a),
        _member("s2", "p1", a),
        _member("s1", "p2", b, **{"owner_batch_peak_id": a, **(member_over or {})}),
    ]
    anchors = [
        {"batch_peak_id": a, "consensus_formula": "C6H12O6", "isotopologue_of": None},
        {"batch_peak_id": b, "consensus_formula": "C6H12O6", "isotopologue_of": a},
    ]
    state = steps.named_state(members, anchors)
    state["digest"] = digest or {}
    return state


def test_a_state_names_anchors_by_their_first_member_whatever_their_ids():
    one, two = _state(), _state(anchor_ids=("x1", "x2"))
    assert set(one["anchors"]) == {"s1/p1", "s1/p2"}
    assert one["members"]["s1/p2"]["owner_batch_peak_id"] == "s1/p1"
    assert one["anchors"]["s1/p2"]["isotopologue_of"] == "s1/p1"
    assert one["members"]["s1/p1"]["fit_score"] == 0.812346
    counts = steps.diff_states(one, two)
    assert counts["members"] == 3 and counts["anchors"] == 2
    assert not [key for key, value in counts.items() if "differs" in key and value]


def test_a_time_inside_a_json_column_is_not_compared():
    anchors = [
        {
            "batch_peak_id": "bp-a",
            "continuity": {"grade": "red", "computed_utc": "2027-01-01T03:16:09"},
            "candidates": [{"formula": "C6H12O6", "added_utc": "then"}],
        }
    ]
    state = steps.named_state([_member("s1", "p1", "bp-a")], anchors)
    anchor = state["anchors"]["s1/p1"]
    assert anchor["continuity"] == {"grade": "red"}
    assert anchor["candidates"] == [{"formula": "C6H12O6"}]


@pytest.mark.parametrize("column", ["tier", "level", "owner_batch_peak_id"])
def test_a_members_column_that_differs_is_counted(column):
    counts = steps.diff_states(_state(), _state({column: 9}))
    assert counts[f"members: {column} differs"] == 1


def test_the_records_digest_is_compared_beside_the_columns():
    def entry(formula):
        return [1, 1, 0, formula, "ion", "assigned", None, False, "M0", {}]

    one = _state(digest={"s1/p1": entry("C6H12O6")})
    two = _state(digest={"s1/p1": entry("C7H16O5")})
    counts = steps.diff_states(one, two)
    assert counts["digest: members_changed"] == 1


# --- the table and the timers ---------------------------------------------------


def _run(**steps_over):
    entry = {
        "total_s": 100.0,
        "split": {
            "grid_s": 60.0,
            "rivals_seeded_s": 8.0,
            "readings_seeded_s": 12.0,
            "readings_asked": 1234,
            "rivals_measured": 56,
            "grid.grids_for_targets": 20.0,
        },
    }
    return {
        "commit": "abc",
        "store_reaches_propagation": True,
        "load_at_start": [12.3, 0, 0],
        "steps": {step: {**entry, **steps_over} for step, _ in steps.STEPS},
    }


def test_the_table_has_every_step_each_runs_total_and_its_split():
    text = steps.render([("develop", _run()), ("branch", _run(total_s=50.0))])
    assert "| Step | develop | branch |" in text
    for _, label in steps.STEPS:
        assert f"| {label} | 100 | 50 |" in text
    assert "| Batch search | 100 | 60 | 8 | 12 | 1,234 | 56 |" in text
    assert "| Batch search | 20 | 0 | 0 | 0 | 0 |" in text
    assert "store reaches propagation: True, load at start 12" in text


def test_the_split_is_filed_under_the_step_that_runs():
    split = steps.Split()
    split.step = "search"
    split.add("grid_s", 2.0)
    split.add("grid_s", 1.0)
    split.step = "judge"
    split.add("grid_s", 5.0)
    assert split.parts["search"]["grid_s"] == 3.0
    assert split.parts["judge"]["grid_s"] == 5.0


def test_a_grid_part_is_timed_only_inside_the_grid_read(monkeypatch):
    split = steps.Split()
    split.step = "search"
    monkeypatch.setattr(steps, "SPLIT", split)
    module = types.SimpleNamespace(find=lambda x: x + 1)
    steps._wrap_sync(module, "find", "find")
    assert module.find(1) == 2
    assert "grid.find" not in split.parts["search"]
    split.inside_grid = True
    assert module.find(2) == 3
    assert "grid.find" in split.parts["search"]


def test_ingest_folds_the_batchs_own_samples_in_order_and_no_held_one(monkeypatch):
    sqlalchemy = pytest.importorskip("sqlalchemy")
    folded = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def execute(self, _):
            return types.SimpleNamespace(scalar=lambda: 1)

    async def session():
        return Session()

    async def order(_, batch):
        return ["s3", "held1", "s1", "held2", "s2"]

    async def members(_, batch):
        return {"b1": {"s1", "s2", "s3"}}[batch]

    async def fold(sample):
        folded.append(sample)

    async def configure():
        return None

    fakes = {
        "perf": {
            "_session": session,
            "acquisition_order": order,
            "batch_members": members,
        },
        "mascope_backend.api.new.peak_assignments": {
            "service": types.SimpleNamespace(auto_assign_sample_peaks=fold)
        },
        "mascope_backend.db": {
            "BatchPeakOccurrence": types.SimpleNamespace(
                sample_item_id=sqlalchemy.column("sample_item_id")
            ),
            "configure_database_engine": configure,
        },
    }
    for name, attrs in fakes.items():
        module = types.ModuleType(name)
        vars(module).update(attrs)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(sys, "path", list(sys.path))
    asyncio.run(steps.ingest("b1"))
    assert folded == ["s3", "s1", "s2"]


def test_a_per_sample_function_held_under_another_name_stops_the_run():
    async def one(*args, **kwargs):
        return 1

    async def other(*args, **kwargs):
        return 2

    first = types.SimpleNamespace(__name__="first", f=one)
    second = types.SimpleNamespace(__name__="second", f=other)
    with pytest.raises(SystemExit, match="second.f"):
        steps._wrap_per_sample((first, second), "f")
