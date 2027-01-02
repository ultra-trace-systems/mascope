"""``bench mass-scatter`` (``tooling/assignment_bench/mass_scatter.py``).

The readings on rows whose width, centre and signal-to-noise are known, and
the command over a fake instance whose database answers its fixed queries. No
host, no server.
"""

import importlib.util
import io
import json
import math
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest


REPO = Path(__file__).resolve().parents[3]
ROOT = REPO / "tooling" / "assignment_bench"


def _load():
    spec = importlib.util.spec_from_file_location("assignment_bench", ROOT / "bench.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench = _load()
# The script's own folder is on the path once it is loaded.
import mass_scatter as scatter  # noqa: E402


inspection = scatter.inspection
Model = scatter.MeasurementModel

START = "2026-12-31T01:30:03+02:00"
END = "2026-12-31T04:18:18+02:00"
WORKSPACE = "Harbour Campaign"
SAMPLE = "Zephyrine_neg_0815.raw"


def _model(**changes) -> dict:
    """A run's recorded model: v1, centred at 0.2 ppm, 1.2 ppm fitted, so
    1.3 ppm wide once the 0.5 ppm tolerance is added."""
    return {
        "version": 1,
        "mu_ppm": 0.2,
        "mu_source": "fitted",
        "sigma_ppm": 1.2,
        "fallback_sigma_ppm": 0.3,
        "width_ppm": 1.3,
        "width_floor_ppm": None,
        "anchors": {"library_lines": 40, "library_ions": 12, "reagent_lines": 3},
        **changes,
    }


def _row(peak, error, **changes) -> dict:
    return {
        "run": "RA1",
        "peak": peak,
        "mz": 200.0,
        "role": "M0",
        "formula": "C6H6O",
        "ion": "C6H5O-",
        "mechanism": "MH",
        "error": error,
        "fit": 0.9,
        "snr": None,
        "z": None,
        **changes,
    }


# ---------------------------------------------------------- the constants


def test_the_bands_distances_are_where_one_line_falls_to_them():
    assert [round(z, 2) for z in scatter.BAND_Z] == [0.76, 1.26]
    for band, z in zip(scatter.BANDS, scatter.BAND_Z, strict=True):
        assert math.exp(-0.5 * z**2) == pytest.approx(band)


def test_the_engine_s_constants_are_the_ones_read_here():
    package = REPO / "server/backend/src/mascope_backend/api/new/peak_assignments"
    gate = (package / "mass_gate.py").read_text(encoding="utf-8")
    assert f"\nPRECISION_SNR = {scatter.PRECISION_SNR}\n" in gate
    assert f"narrows as {scatter.GATE_LAW_PPM} / sqrt(SNR)" in gate
    config = (package / "config.py").read_text(encoding="utf-8")
    for name, band in zip(("assigned", "candidate"), scatter.BANDS, strict=True):
        assert re.search(
            rf"^    {name}_threshold: float = Field\(\s*{band}\b", config, re.M
        ), name


# ------------------------------------------------------------- the rows


def test_a_row_is_read_from_its_run_s_centre_in_its_run_s_width():
    rows, left_out = scatter.read_rows(
        [
            _row("p1", 1.5, snr="2.36"),
            _row("p2", 1.5),
            _row("p3", 1.5, role="iso_child", snr="2.36", fit=None),
            _row("p4", None),
        ],
        {"RA1": Model.from_record(_model())},
        lambda row: True,
    )
    assert left_out == 1
    assert rows.error == pytest.approx([1.3, 1.3, 1.3])
    assert rows.width == pytest.approx([1.3, 1.3, 1.3])
    assert rows.bare == pytest.approx([1.2] * 3)
    assert rows.precision == pytest.approx([0.3] * 3)
    # The first line's S/N adds 1 ppm; the second has none; the third's is
    # its ion's monoisotopic peak's, so it is not read as its own.
    assert rows.line_width == pytest.approx([math.hypot(1.3, 1.0), 1.3, 1.3])
    assert list(rows.m0) == [True, True, False]
    # An isotope line confirms nothing of its own.
    assert list(rows.confirmed) == [True, True, False]


def test_a_run_whose_centre_follows_the_mass_range_is_read_at_the_row_s_mz():
    trend = {
        "intercept_ppm": 0.0,
        "offset_mda": -0.1,
        "sigma_ppm": 0.2,
        "mz_lo": 50.0,
        "mz_hi": 500.0,
    }
    rows, _ = scatter.read_rows(
        [_row("p1", 0.0, mz=100.0), _row("p2", 0.0, mz=400.0)],
        {"RA1": Model.from_record(_model(version=2, trend=trend))},
        lambda row: False,
    )
    assert rows.error == pytest.approx([1.0, 0.25])


def test_a_run_with_no_fitted_width_is_read_at_its_class_s():
    rows, _ = scatter.read_rows(
        [_row("p1", 1.0)],
        {
            "RA1": Model.from_record(
                _model(mu_ppm=None, mu_source="none", sigma_ppm=None)
            )
        },
        lambda row: False,
    )
    assert rows.error == pytest.approx([1.0])
    assert rows.bare == pytest.approx([0.3])
    assert rows.width == pytest.approx([math.hypot(0.3, 0.5)])


def test_a_floored_width_keeps_its_floor_without_the_prediction_s_spread():
    rows, _ = scatter.read_rows(
        [_row("p1", 1.0, snr="2.36")],
        {
            "RA1": Model.from_record(
                _model(version=2, sigma_ppm=0.1, width_floor_ppm=1.3)
            )
        },
        lambda row: False,
    )
    assert rows.width == pytest.approx([1.3])
    # The 0.5 ppm taken off the floor, not the refit's own 0.1.
    assert rows.bare == pytest.approx([1.2])
    assert rows.bare_line_width == pytest.approx([math.hypot(1.2, 1.0)])


# --------------------------------------------------------- the readings


def test_a_spread_counts_the_rows_beyond_each_band():
    z = np.array([-1.3, -0.8, 0.0, 0.7, 1.0, 9.0])
    s = scatter.spread(z, np.array(["a", "a", "b", "c", "c", "d"], dtype=object))
    assert (s.n, s.ions, s.beyond) == (6, 4, (4, 2))
    assert s.median == pytest.approx(0.35)
    assert s.robust == pytest.approx(1.4826 * 0.9, rel=1e-3)
    assert s.plain == pytest.approx(np.std(z, ddof=1))
    assert scatter.spread(z[:1], np.array(["a"], dtype=object)) is None


def test_a_bin_gives_each_law_at_its_rows():
    rows, _ = scatter.read_rows(
        [
            # On the edge of two bins: in the lower one.
            _row("p1", 0.1, snr="5"),
            _row("p2", 0.5, snr="5"),
            _row("p3", 0.1, snr="2000"),
            _row("p4", 0.3, snr="2000"),
            _row("p5", 0.3, snr="30"),
            _row("p6", 0.3),
        ],
        {"RA1": Model.from_record(_model())},
        lambda row: False,
    )
    low, high = scatter.snr_bins(rows)
    assert (low.label, low.n) == ("0 to 5", 2)
    assert (high.label, high.n) == ("over 1000", 2)
    assert low.robust == pytest.approx(1.4826 * 0.2, rel=1e-3)
    assert low.plain == pytest.approx(np.std([0.1, 0.5], ddof=1))
    assert low.score == pytest.approx(math.hypot(1.3, 2.36 / 5))
    assert low.score_bare == pytest.approx(math.hypot(1.2, 2.36 / 5))
    assert low.gate == pytest.approx(1.15 / math.sqrt(5))
    # The gate never narrows a line under its class's precision.
    assert low.gate_class == pytest.approx(0.3 * math.sqrt(3))
    assert high.gate_class == pytest.approx(0.3)


def test_a_width_names_the_anchors_it_was_fitted_on():
    v1 = Model.from_record(_model(anchors={"library_lines": 8}))
    kept = scatter.run_width(v1, v1)
    assert (kept.anchors, kept.ranked_anchors) == (8, 8)
    assert (kept.refitted, kept.floored) == (False, False)
    assert (kept.sigma, kept.width) == (1.2, pytest.approx(1.3))

    v2 = Model.from_record(
        _model(
            version=2,
            sigma_ppm=0.1,
            width_floor_ppm=1.3,
            anchors={"commits": 15, "source_lines": 2, "source_capped": 5},
        )
    )
    refit = scatter.run_width(v2, v1)
    assert (refit.anchors, refit.ranked_anchors) == (17, 8)
    assert (refit.refitted, refit.floored) == (True, True)
    assert refit.width == pytest.approx(1.3)

    # A fit under the floor that the 0.5 ppm takes past it is not floored.
    near = _model(version=2, sigma_ppm=1.2, width_floor_ppm=1.25)
    assert not scatter.run_width(Model.from_record(near), v1).floored

    bare = scatter.run_width(Model.from_record(_model(sigma_ppm=None)), v1)
    assert bare.anchors is None and bare.sigma == 0.3


# ---------------------------------------------------------- the command


class FakeQuery:
    """The bench database as the command's fixed queries read it."""

    def __init__(self):
        self.sql = []
        self.runs = [
            # An earlier run of the sample in the card's window: not read.
            {"run": "RA0", "sample": "S1", "model": _model(mu_ppm=99.0)},
            {
                "run": "RA1",
                "sample": "S1",
                # On the edge of thin; the search ranked at a fit of 11 lines.
                "model": _model(
                    anchors={"library_lines": 20},
                    ranked_at=_model(anchors={"library_lines": 11}),
                ),
            },
            {
                "run": "RB1",
                "sample": "S2",
                "model": _model(fallback_sigma_ppm=3.0, anchors={"library_lines": 8}),
            },
        ]
        self.rows = [
            # Confirmed: the reference's formula through its adduct. On its
            # mass, and under the assigned band by the rest of its fit.
            _row("p1", 0.2, snr="10", fit=0.6, z="0.0"),
            # Another formula, another adduct, and no reference row.
            _row("p2", 0.4, snr="10"),
            _row("p3", 0.4, snr="10"),
            _row("p4", 0.4, snr="10"),
            # Confirmed: the reference names no adduct. Far out.
            _row("p5", 3.2, snr="5", fit=0.2, z="1.0"),
            _row("p9", 1.15, snr="1000"),
            _row("p6", 0.3, role="iso_child", snr="10"),
            _row("p10", 0.7, role="iso_child", snr="10"),
            _row("p8", None),
            _row("p1", 0.2, run="RB1"),
            _row("p7", 0.4, run="RB1", formula="C2H6O"),
        ]
        self.reference = [
            ("S1", "p1", "C6OH6", "MH"),
            ("S1", "p2", "C7H6O", "MH"),
            ("S1", "p3", "C6H6O", "MBr"),
            ("S1", "p5", "C6H6O", None),
            ("S1", "p9", "C6H6O", "MH"),
            # The same peak id in the other sample confirms nothing here.
            ("S1", "p7", "C2H6O", "MH"),
            ("S2", "p4", "C6H6O", "MH"),
        ]

    def __call__(self, sql):
        self.sql.append(sql)
        if "from pg_class" in sql:
            return []
        if "as model" in sql:
            return self.runs
        if "group by 1" in sql:
            return [{"day": "2026-12-20", "n": 3}] if self.runs else []
        if "as error" in sql:
            return [r for r in self.rows if f"'{r['run']}'" in sql]
        if "sample_item_id as sample" in sql:
            keys = ("sample", "peak", "formula", "mechanism")
            return [dict(zip(keys, r, strict=True)) for r in self.reference]
        if "select peak_assignment_run_id as id" in sql:
            return [{"id": "RA1"}]
        raise AssertionError(f"a query mass-scatter does not make: {sql}")


class FakeInstance:
    """The read-only instance: every method that would change it fails."""

    env = "bench"
    env_dir = None

    def __init__(self):
        self._query = FakeQuery()

    def checkout_revisions(self):
        raise AssertionError("not read")

    def private_names(self):
        # A name of the command's own words holds no line back.
        return {"names": [WORKSPACE, "Isotope run", "Over"], "ids": ["S1", "W1"]}

    def __getattr__(self, name):
        raise AssertionError(f"mass-scatter called the instance's {name}")


def _set(klass, sample, name) -> dict:
    return {
        "instrument_class": klass,
        "samples": {
            sample: {
                "name": name,
                "problems": [],
                "items": [{"sample_item_id": sample}],
            }
        },
    }


@pytest.fixture
def rig(tmp_path):
    home = bench.Home(tmp_path / "home")
    home.root.mkdir(parents=True)
    path = "origin-develop/20261231-013003"
    state = bench.new_state("bench")
    state.update(
        slot=1,
        api_port=8091,
        sets={
            "A": _set("orbitrap", "S1", SAMPLE),
            "B": _set("tof", "S2", "second.raw"),
        },
        reference={
            "pin": "v9",
            "version": "9+x",
            "runs": {"A": {"S1": {"run_id": "P1"}}, "B": {"S2": {"run_id": "P2"}}},
        },
        baseline={"ref": "origin/develop", "sha": "c" * 40, "path": path},
    )
    home.state.write_text(json.dumps(state))
    (home.cards / path).mkdir(parents=True)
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


def _run(home, instance, **options):
    out = io.StringIO()
    code = bench.mass_scatter(home, instance, out=out, **options)
    return code, out.getvalue()


def _state(home, change):
    state = json.loads(home.state.read_text())
    change(state)
    home.state.write_text(json.dumps(state))


def _summary(home, **changes):
    path = next(home.cards.rglob("run.json"))
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))


def test_the_command_prints_each_set_and_class(rig):
    home, instance = rig
    code, text = _run(home, instance)
    assert code == 0, text
    lines = text.splitlines()
    assert lines[0] == "bench mass-scatter: read-only; names scrubbed"
    assert lines[1] == (
        f"card origin/develop at ccccccccc, ran from {START}; reference 9+x"
    )
    for line in (
        # Runs, and their anchors: 20 on A, which is not under 20, where the
        # search had 11, and the minimum on B.
        "| A | 1 | 0 | 0 | 1.20 | 1.30 | 0 | 0 | 0 | 20 | 0 | 1 | 0 | 11 |",
        "| B | 1 | 0 | 0 | 1.20 | 1.30 | 0 | 1 | 1 | 8 | 0 | 1 | 1 | 8 |",
        # Spread: distances of 0, 0.2 three times, 0.95 and 3 ppm.
        "| A | M0 committed | run | 6 | 1 | 0.15 | 0.11 | 0.88 | 0.15 |",
        # At the line's own width the last is less far out.
        "| A | M0 committed | line | 6 | 1 | 0.15 | 0.11 | 0.83 | 0.15 |",
        "| A | isotope lines | run | 2 | 1 | 0.23 | 0.23 | 0.22 | 0.30 |",
        # Three confirmed rows: one beyond both bands by its error and by its
        # fit, one under the first by its fit alone, and one that only the
        # 0.5 ppm keeps inside the first.
        "| A | 3 | 1 | 33.3 | 66.7 | 66.7 | 33.3 | 1 | 33.3 | 33.3 | 33.3 | 33.3 |",
        "check A: 1 of 2 rows with a stored distance differ from it by over 0.02; "
        "1 rows with no mass error left out; 0 M0 rows with no S/N",
        "check all orbitrap: 1 of 2 rows with a stored distance differ from it by "
        "over 0.02; 1 rows with no mass error left out; 0 M0 rows with no S/N",
        "check B: 0 of 0 rows with a stored distance differ from it by over 0.02; "
        "0 rows with no mass error left out; 2 M0 rows with no S/N",
        "| A | 5 to 10 | 4 | 0.00 | 0.10 | 1.32 | 1.22 | 0.36 | 0.37 |",
    ):
        assert line in lines, f"{line!r} not in:\n{text}"
    for name in ("all orbitrap", "all tof"):
        assert f"| {name} | 1 |" in text
    # A bin by every M0 row, and by the confirmed ones, which are too few.
    assert text.count("| A | 5 to 10 |") == 1
    # B's reference confirms nothing, and a spread of no row is not printed.
    assert "| B | M0 confirmed" not in text

    sql = instance._query.sql
    runs = next(s for s in sql if "as model" in s)
    assert f">= '{START}'" in runs and f"<= '{END}'" in runs
    assert "decoy is null" in runs and "status = 'completed'" in runs
    assert all(re.match(r"^select ", s) for s in sql)
    committed = [s for s in sql if "as error" in s]
    assert "'RA1'" in committed[0] and "RA0" not in committed[0]
    assert _run(home, instance) == (code, text)


def test_an_authors_list_confirms_its_formulas(rig):
    home, instance = rig
    _state(
        home,
        lambda s: s["sets"]["B"].update(truth={"formulas": ["C2 H6 O", "C6H6O"]}),
    )
    _, text = _run(home, instance)
    assert "| B | M0 confirmed | run | 2 |" in text


def test_it_writes_nothing_and_prints_no_name(rig):
    home, instance = rig
    before = {p: p.read_bytes() for p in home.root.rglob("*") if p.is_file()}
    _state_names = lambda s: s["sets"]["A"].update(instrument_class=WORKSPACE)  # noqa: E731
    code, _ = _run(home, instance)
    assert code == 0
    assert {p: p.read_bytes() for p in home.root.rglob("*") if p.is_file()} == before

    _state(home, _state_names)
    code, text = _run(home, instance)
    assert code == 1
    assert "harbour" not in text.lower() and "zephyrine" not in text.lower()
    assert "(a line held back: it holds" in text


def test_a_card_it_cannot_read_says_why(rig):
    home, instance = rig

    def why(**options):
        code, text = _run(home, instance, **options)
        assert code == 2
        assert text.startswith("bench mass-scatter: ") and text.count("\n") == 1
        return text

    assert "no card of that path" in why(card="../../elsewhere")
    rows, instance._query.rows = instance._query.rows, []
    assert "the runs of set A hold no committed row" in why()
    instance._query.rows = rows
    runs, instance._query.runs = instance._query.runs, [{"run": "R", "sample": "S9"}]
    assert "its control runs are of 2026-12-20 to 2026-12-20" in why()
    instance._query.runs = []
    assert "it holds no control run at all" in why()
    instance._query.runs = runs

    _summary(home, migration={"restored": True})
    assert "its runs are gone" in why()
    _summary(home, migration={"restored": False})
    held = {"pin": "v9", "version": "9+x"}
    batch = {**held, "mode": "batch", "settings": "a" * 64, "universe": {"lock": "1"}}
    for other in (
        {**held, "version": "8"},
        {**held, "pin": "v8"},
        batch,
        None,
    ):
        _summary(home, reference=other)
        assert "another reference" in why()
    _state(
        home,
        lambda s: s["reference"].update(
            mode="batch", settings={"sha256": "a" * 64}, universe={"lock": "1"}
        ),
    )
    for other in (held, {**batch, "settings": "b"}, {**batch, "universe": None}):
        _summary(home, reference=other)
        assert "another reference" in why()
    _summary(home, reference=batch)
    assert _run(home, instance)[0] == 0
    _summary(home, started=None)
    assert "no window" in why()
    _state(home, lambda s: s["baseline"].update(reused="x/y"))
    assert "reused another's" in why()
    _state(home, lambda s: s.update(baseline=None))
    assert "no baseline card" in why()


def test_a_run_id_that_reads_as_no_id_reaches_no_query():
    seen = []
    reader = scatter.Reader(lambda sql: seen.append(sql) or [])
    for runs in (["R1", "x'); drop table y; --"], []):
        with pytest.raises(inspection.InspectError):
            reader.committed(runs)
    assert seen == []


def test_the_other_commands_start_without_the_composition_library():
    code = (
        f"import sys; sys.path.insert(0, {str(ROOT)!r}); import bench; "
        "sys.exit('mascope_tools.composition' in sys.modules)"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


def test_the_command_runs_on_a_read_only_instance(tmp_path, monkeypatch):
    got = {}

    def command(home, instance, card=None, out=None):
        got.update(read_only=instance.read_only, card=card)
        return 0

    monkeypatch.setattr(bench, "mass_scatter", command)
    home = str(tmp_path / "home")
    assert bench.main(["--home", home, "mass-scatter", "--card", "a/b"]) == 0
    assert got == {"read_only": True, "card": "a/b"}
    assert not (tmp_path / "home").exists()
