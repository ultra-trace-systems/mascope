"""``bench hydrates`` (``tooling/assignment_bench/hydrates.py``) and the
bromide reading beside it (``bromide_hf.py``), on made-up peaks.

No host, no server.
"""

import importlib.util
import io
import json
import re
import sys
from pathlib import Path

import numpy as np
import pytest
import zarr


ROOT = Path(__file__).resolve().parents[3] / "tooling" / "assignment_bench"


def _load():
    spec = importlib.util.spec_from_file_location("assignment_bench", ROOT / "bench.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench = _load()
# The script's own folder is on the path once it is loaded.
import bromide_hf  # noqa: E402
import hydrates  # noqa: E402


inspection = hydrates.inspection
WATER = hydrates.WATER
START = "2026-12-31T01:30:03+02:00"
END = "2026-12-31T04:18:18+02:00"


def _model(**changes) -> dict:
    """A run's recorded model: centred at 1 ppm, and 1.3 ppm wide."""
    return {
        "version": 1,
        "mu_ppm": 1.0,
        "mu_source": "fitted",
        "sigma_ppm": 1.2,
        "fallback_sigma_ppm": 0.3,
        "width_ppm": 1.3,
        "width_floor_ppm": None,
        "anchors": {"library_lines": 40},
        **changes,
    }


def _at(mz: float, ppm: float) -> float:
    return mz * (1 + ppm * 1e-6)


def _ion(mz, ion="C6H5O-", error=1.0, run="RA1") -> dict:
    return {"run": run, "mz": _at(mz, error), "ion": ion, "error": error}


def _run(ions, peaks, refused=(), reach=3.0):
    model = hydrates.MeasurementModel.from_record(_model())
    return hydrates.run_peaks(ions, peaks, list(refused), model, reach)


# --------------------------------------------------------------- the counts


def test_the_steps_are_the_masses_they_name():
    assert pytest.approx(18.010565, abs=1e-6) == hydrates.STEPS["+H2O"]
    assert pytest.approx(36.021129, abs=1e-6) == hydrates.STEPS["+2 H2O"]
    assert pytest.approx(14.015650, abs=1e-6) == hydrates.STEPS["+CH2"]
    assert pytest.approx(15.994915, abs=1e-6) == hydrates.STEPS["+O"]
    for name, step in hydrates.STEPS.items():
        assert hydrates.STEPS[name.translate(str.maketrans("+-", "-+"))] == -step
    shifts = hydrates.SHIFTS_MDA
    assert len(shifts) == 34 and (min(shifts), max(shifts)) == (-40.0, 40.0)
    assert min(abs(s) for s in shifts) == 8.0 and sum(shifts) == 0


def test_a_peak_is_read_from_the_ions_own_mass_and_the_runs_centre():
    # The ion was seen 2 ppm off its mass; its hydrate 3.9 ppm off its own,
    # which is 2.9 from the run's centre.
    ion = _ion(200.0, error=2.0)
    for ppm, hit in ((3.9, True), (4.1, False), (-1.9, True), (-2.1, False)):
        run = _run([ion], [_at(200.0 + WATER, ppm)])
        peaks, ions = hydrates.landed(run, WATER, run.reach_ppm)
        assert (list(peaks), list(ions)) == ([hit], [hit]), ppm
    # Two scoring widths are 2.6 ppm.
    for ppm, hit in ((3.5, True), (3.7, False)):
        run = _run([ion], [_at(200.0 + WATER, ppm)])
        assert list(hydrates.landed(run, WATER, run.narrow_ppm)[0]) == [hit]


def test_a_peak_two_ions_reach_counts_once_and_both_ions_count():
    run = _run(
        [_ion(200.0, "a"), _ion(200.0002, "b"), _ion(300.0, "c")],
        [_at(200.0 + WATER, 1.0), 250.0, 400.0],
    )
    peaks, ions = hydrates.landed(run, WATER, run.reach_ppm)
    assert list(peaks) == [True, False, False]
    assert list(run.ion[ions]) == ["a", "b"]


def test_a_count_sums_the_samples_and_names_an_ion_once():
    hit = _run([_ion(200.0)], [_at(200.0 + WATER, 1.0)])
    chance = _run([_ion(200.0)], [_at(200.0 + WATER + 0.010, 1.0)])
    got = hydrates.count([hit, hit, chance], WATER)
    assert (got.peaks, got.ions) == (2, 1)
    assert (got.chance, got.low, got.high, got.ions_chance) == (0, 0, 1, 0)
    assert hydrates.count([hit], -WATER).peaks == 0
    wide = _run([_ion(200.0)], [_at(200.0 + WATER, 3.8)])
    assert hydrates.count([wide], WATER).peaks == 1
    assert hydrates.count([wide], WATER, narrow=True).peaks == 0


def test_the_chance_is_the_median_over_the_shifted_steps():
    # A peak at every other shift, so that half the steps and two land.
    offsets = [s * 1e-3 for s in hydrates.SHIFTS_MDA[:19]]
    run = _run([_ion(200.0)], [_at(200.0 + WATER + o, 1.0) for o in offsets])
    got = hydrates.count([run], WATER)
    assert (got.peaks, got.chance, got.high, got.ions_chance) == (0, 1, 1, 1)


def test_a_refused_formula_is_a_peak_of_the_wider_reading_alone():
    run = _run([_ion(200.0)], [350.0, 150.0], [_at(200.0 + WATER, 1.0), 120.0])
    assert list(run.blank) == [False, True, False, True]
    assert hydrates.count([run], WATER).peaks == 1
    blanks = run.blanks()
    assert blanks.peaks == pytest.approx([150.0, 350.0], abs=1e-3)
    assert len(blanks.reach_ppm) == len(blanks.narrow_ppm) == 2
    assert hydrates.count([blanks], WATER).peaks == 0


def test_rows_with_no_error_and_an_empty_ledger_are_read():
    run = _run([{**_ion(200.0), "error": None}], [])
    assert len(run.ion_mz) == 0 and hydrates.count([run], WATER).peaks == 0


# -------------------------------------------------------------- the command


class FakeQuery:
    def __init__(self):
        self.sql = []
        self.indexes = 1
        run = {"model": _model(), "reach": "3.0"}
        self.runs = [
            # An earlier run of the sample in the card's window: not read.
            {**run, "run": "RA0", "sample": "S1"},
            {**run, "run": "RA1", "sample": "S1"},
            {**run, "run": "RB1", "sample": "S2", "reach": "9"},
        ]
        self.ions = [_ion(200.0), _ion(300.0, "C9-"), _ion(200.0, run="RB1")]
        self.peaks = {
            "RA1": ([_at(200.0 + WATER, 1.0), 350.0], [_at(300.0 - WATER, 1.0)]),
            "RB1": ([_at(200.0 + 2 * WATER, 9.0)], None),
        }

    def __call__(self, sql):
        self.sql.append(sql)
        if "from pg_class" in sql:
            return []
        if "from pg_index" in sql:
            return [{"n": self.indexes}]
        if "as model" in sql:
            return self.runs
        if "json_agg" in sql:
            return [
                {"run": r, "blank": blank, "refused": refused}
                for r, (blank, refused) in self.peaks.items()
                if f"'{r}'" in sql
            ]
        if "as error" in sql:
            return [r for r in self.ions if f"'{r['run']}'" in sql]
        if "select peak_assignment_run_id as id" in sql:
            return [{"id": "RA1"}]
        raise AssertionError(f"a query hydrates does not make: {sql}")


class FakeInstance:
    env = "bench"
    env_dir = None

    def __init__(self):
        self._query = FakeQuery()

    def checkout_revisions(self):
        raise AssertionError("not read")

    def private_names(self):
        return {"names": ["Harbour Campaign"], "ids": ["S1"]}


def _set(klass, sample) -> dict:
    items = [{"sample_item_id": sample}]
    return {
        "instrument_class": klass,
        "samples": {sample: {"name": "x.raw", "problems": [], "items": items}},
    }


@pytest.fixture
def rig(tmp_path):
    home = bench.Home(tmp_path / "home")
    path = "origin-develop/20261231-013003"
    (home.cards / path).mkdir(parents=True)
    state = bench.new_state("bench")
    state.update(
        slot=1,
        api_port=8091,
        sets={"A": _set("orbitrap", "S1"), "B": _set("tof", "S2")},
        reference={
            "pin": "v9",
            "version": "9+x",
            "runs": {"A": {"S1": {"run_id": "P1"}}, "B": {"S2": {"run_id": "P2"}}},
        },
        baseline={"ref": "origin/develop", "sha": "c" * 40, "path": path},
    )
    home.state.write_text(json.dumps(state))
    (home.cards / path / "run.json").write_text(
        json.dumps(
            {
                "sha": "c" * 40,
                "started": START,
                "finished": END,
                "reference": {"pin": "v9", "version": "9+x"},
            }
        )
    )
    return home, FakeInstance()


def _print(home, instance):
    out = io.StringIO()
    return bench.hydrates(home, instance, out=out), out.getvalue()


def test_the_command_prints_each_set_at_both_windows(rig):
    home, instance = rig
    before = {p: p.read_bytes() for p in home.root.rglob("*") if p.is_file()}
    code, text = _print(home, instance)
    assert code == 0, text
    lines = text.splitlines()
    assert lines[0] == "bench hydrates: read-only; names scrubbed"
    assert "| A | 1 | 2 | 2 | 1 | 3.0 | 2.6 |" in lines
    assert "| B | 1 | 1 | 1 | 0 | 9.0 | 2.6 |" in lines
    # The hydrate has no formula; the peak a water down has a refused one.
    for share in ("50.0", "33.3"):
        hit = f"| A | +H2O | 1 | {share} | 0 | 0 to 0 | 1 | - | 1 | 0 |"
        assert lines.count(hit) == 2
    assert lines.count("| A | -H2O | 1 | 33.3 | 0 | 0 to 0 | 1 | - | 1 | 0 |") == 2
    assert lines.count("| A | -H2O | 0 | 0.0 | 0 | 0 to 0 | 0 | - | 0 | 0 |") == 2
    # 8 ppm from the centre: inside B's search window alone.
    assert lines.count("| B | +2 H2O | 1 | 100.0 | 0 | 0 to 0 | 1 | - | 1 | 0 |") == 2
    assert lines.count("| B | +2 H2O | 0 | 0.0 | 0 | 0 to 0 | 0 | - | 0 | 0 |") == 2

    sql = instance._query.sql
    assert all(re.match(r"^select ", s) for s in sql)
    runs = next(s for s in sql if "as model" in s)
    assert f">= '{START}'" in runs and f"<= '{END}'" in runs
    assert "decoy is null" in runs and "status = 'completed'" in runs
    assert not any("'RA0'" in s for s in sql)
    peaks = next(s for s in sql if "json_agg" in s)
    assert (
        "(role = 'unassigned' or (role = 'M0' and tier = 'below_assignability'))"
        in peaks
    )
    ions = next(s for s in sql if "as error" in s)
    assert "role = 'M0' and assigned_formula is not null" in ions
    assert "tier in ('assigned', 'candidate')" in ions
    assert _print(home, instance) == (code, text)
    assert {p: p.read_bytes() for p in home.root.rglob("*") if p.is_file()} == before


def test_a_bench_it_cannot_read_says_why(rig):
    home, instance = rig
    query = instance._query

    query.indexes = 0
    code, text = _print(home, instance)
    assert code == 2 and "no index on its run" in text
    assert not any("json_agg" in s for s in query.sql)
    query.indexes = 1

    ions, query.ions = query.ions, []
    code, text = _print(home, instance)
    assert code == 2 and "hold no ledger" in text
    query.ions = ions

    query.runs = [{**r, "reach": None} for r in query.runs[1:2]] + query.runs[2:]
    code, text = _print(home, instance)
    assert code == 0 and "set A: 1 of 1 samples have no run of the card" in text
    query.runs = []
    code, text = _print(home, instance)
    assert code == 2 and "no run of the card" in text


def test_the_command_runs_on_a_read_only_instance(tmp_path, monkeypatch):
    got = {}

    def command(home, instance, card=None, out=None):
        got.update(read_only=instance.read_only, card=card)
        return 0

    monkeypatch.setattr(bench, "hydrates", command)
    home = str(tmp_path / "home")
    assert bench.main(["--home", home, "hydrates", "--card", "a/b"]) == 0
    assert got == {"read_only": True, "card": "a/b"}


# -------------------------------------------------------------- the bromide


def _store(folder: Path, peaks: list[tuple[float, float]], floor=50.0):
    """A file with a triangular line, 6 ppm wide at half height, per peak."""
    folder.mkdir(parents=True)
    mz, height = np.array([(200.0, floor), *peaks]).T
    group = zarr.open_group(folder / "peak_timeseries.zarr", mode="w")
    group["mz"], group["sum_peak_heights"] = mz, height
    group["signal_to_noise"] = height / 100.0
    grid = np.concatenate([_at(1.0, np.arange(-8.0, 9.0, 2.0)) * m for m, _ in peaks])
    signal = np.concatenate(
        [h * np.clip(1 - np.abs(np.arange(-8.0, 9.0, 2.0)) / 6, 0, 1) for _, h in peaks]
    )
    spectrum = zarr.open_group(folder / "sum_signal.v1.zarr", mode="w")
    spectrum["mz"], spectrum["sum_signal"] = grid, signal


def test_the_ions_sit_where_the_brief_says():
    ions = bromide_hf.IONS
    assert round(ions["79Br-(HF)"], 4) == 98.9251
    assert round(ions["81Br-(HF)"], 4) == 100.9231
    assert round(ions["81Br-(H2O)"], 4) == 98.9274
    assert round(ions["CF3O-"], 4) == 84.9907
    assert round(bromide_hf.BR_RATIO, 2) == 0.97


def test_the_bromide_reading_counts_files_ratio_and_width(tmp_path, capsys):
    ions = bromide_hf.IONS
    light, heavy = ions["79Br-(H2O)"], ions["81Br-(H2O)"]
    day = tmp_path / "instrument" / "day"
    _store(day / "a_neg_Br_1", [(light, 100.0), (_at(heavy, 1.0), 150.0)])
    _store(
        day / "a_neg_Br_2",
        [(light, 100.0), (ions["79Br-(HF)"], 40.0), (_at(heavy, 1.0), 250.0)],
    )
    _store(day / "a_neg_Br_3", [(_at(heavy, 7.0), 90.0)])
    _store(day / "a_pos_Ur_1", [(ions["CF3O-"], 90.0)])
    assert bromide_hf.main([str(tmp_path)]) == 0
    text = capsys.readouterr().out
    assert text.startswith(
        "3 files; lowest peak at m/z 96.9; weakest peak of a file, median 50\n"
    )
    assert "| 79Br-(HF) | 98.9251 | 1 | 40 | 0.4 | 0.00 | 1 |" in text
    # The third file's line is 7 ppm off: no peak of the ion's, but signal.
    assert "| 81Br-(H2O) | 98.9274 | 2 | 200 | 2.0 | 1.00 | 3 |" in text
    assert "| CF3O- | 84.9907 | 0 | - | - | - | 0 |" in text
    assert "6.0 ppm wide at half height; 79Br-(HF) would sit 23.1 ppm below" in text
    assert "2 files with both: median 2.00, quartiles 1.75 to 2.25; predicted" in text
    assert bromide_hf.main([str(tmp_path), "--glob", "nothing*"]) == 2


def test_a_point_the_spectrum_holds_at_zero_is_no_signal():
    mz = bromide_hf.IONS["CF3O-"]
    none = np.array([])
    for height, seen in ((0.0, False), (1.0, True)):
        file = bromide_hf.File(none, none, none, np.array([mz]), np.array([height]))
        assert bromide_hf.signal_at(file, mz) is seen
        assert bromide_hf.peak_at(file, mz) is None
