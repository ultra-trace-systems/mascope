"""The fit score three ways on a bench's rows: reading them and reporting
(MAS-1888).

``tooling/score_eval/fit_rows.py`` reads each committed row's lines out of the
frame the engine's own chain scores them in, and ``fit_report.py`` turns the
re-scored rows into the readings. Here:

- the reader's "as shipped" score of a frame is the engine's
  (``match_score_v2.ion_scores_v2``, which ``fit_scoring.score_frame_at``
  calls), at a model with one width and at one whose width follows m/z;
- on rows sampled from a bench run (``data/fit_rows_sample.json``), the
  reader's shipped score of the lines the run's chain read is the fit the run
  stored;
- the reader takes a card's own runs, and each control's own decoy arms;
- the report's separation, band and crossing readings, and its count of the
  rows that were not read again as the run read them.

Hermetic: no database, no filestore.
"""

import importlib.util
import json
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import String
from sqlalchemy.orm import DeclarativeBase, mapped_column

from mascope_backend.api.controllers.match.lib.match_score_v2 import ion_scores_v2
from mascope_tools.composition.envelope_tolerance import EnvelopeTolerance


FOLDER = Path(__file__).resolve().parents[2] / "score_eval"
SAMPLE = Path(__file__).resolve().parent / "data" / "fit_rows_sample.json"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, FOLDER / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


fit_rows = _load("fit_rows")
fit_report = _load("fit_report")


def _frame(rng, ions=40):
    rows = []
    for ion in range(ions):
        n = int(rng.integers(1, 7))
        shares = np.concatenate([[1.0], rng.uniform(0.002, 0.7, n - 1)])
        rng.shuffle(shares)
        for share in shares:
            present = share == shares.max() or rng.random() > 0.3
            height = share * rng.uniform(0.6, 1.5) * 1e5 if present else 0.0
            rows.append(
                {
                    "target_ion_id": f"ion{ion}",
                    "relative_abundance": share * 40.0,
                    "sample_peak_intensity": height,
                    "match_mz_error": rng.normal(0.3, 0.7),
                    "signal_to_noise": height / 1e5 * 400 if present else np.nan,
                    "is_satellite": bool(present and rng.random() < 0.05),
                    "sample_peak_mz": 100.0 + 10 * ion + rng.random(),
                    "n_scans": float(rng.integers(1, 11)),
                    "n_scans_total": 10.0,
                    "sample_peak_id": f"p{ion}-{len(rows)}",
                }
            )
    return pd.DataFrame(rows)


TOLERANCE = EnvelopeTolerance(floor=0.06, detect_snr=4.0)


def test_the_readers_shipped_score_is_the_engines_at_one_width():
    frame = _frame(np.random.default_rng(1888))
    model = SimpleNamespace(
        trend=None, fit_sigma_ppm=0.35, scoring_mu_ppm=0.3, envelope_tolerance=TOLERANCE
    )
    engine = ion_scores_v2(
        frame, "target_ion_id", sigma_ppm=0.35, mu=0.3, tolerance=TOLERANCE
    )
    ions = fit_rows.ion_frames(frame, model)
    for ion, fit in (
        frame.assign(fit=engine).groupby("target_ion_id")["fit"].first().items()
    ):
        terms, _counts = ions[ion]
        assert fit_rows.ftw.score_as_shipped(terms) == pytest.approx(fit, abs=1e-12)


def test_the_readers_shipped_score_is_the_engines_where_the_width_follows_mz():
    frame = _frame(np.random.default_rng(7))
    model = SimpleNamespace(
        trend=object(),
        fit_sigmas_ppm=lambda mz: 0.2 + np.asarray(mz) / 1000,
        centres_ppm=lambda mz: -0.5 + np.asarray(mz) / 500,
        envelope_tolerance=None,
    )
    mz = frame["sample_peak_mz"].to_numpy(float)
    engine = ion_scores_v2(
        frame,
        "target_ion_id",
        sigma_ppm=model.fit_sigmas_ppm(mz),
        mu=model.centres_ppm(mz),
        tolerance=None,
    )
    ions = fit_rows.ion_frames(frame, model)
    for ion, fit in (
        frame.assign(fit=engine).groupby("target_ion_id")["fit"].first().items()
    ):
        assert fit_rows.ftw.score_as_shipped(ions[ion][0]) == pytest.approx(
            fit, abs=1e-12
        )


def test_a_model_without_a_width_scores_at_the_fallback_unwidened():
    frame = _frame(np.random.default_rng(3), ions=10)
    model = SimpleNamespace(
        trend=None, fit_sigma_ppm=None, scoring_mu_ppm=None, envelope_tolerance=None
    )
    engine = ion_scores_v2(frame, "target_ion_id", sigma_ppm=None, mu=None)
    ions = fit_rows.ion_frames(frame, model)
    for ion, fit in (
        frame.assign(fit=engine).groupby("target_ion_id")["fit"].first().items()
    ):
        assert fit_rows.ftw.score_as_shipped(ions[ion][0]) == pytest.approx(
            fit, abs=1e-12
        )


def test_the_reader_counts_an_ions_lines_and_names_its_anchors_peak():
    frame = pd.DataFrame(
        {
            "target_ion_id": ["a", "a", "a"],
            "relative_abundance": [10.0, 100.0, 1.0],
            "sample_peak_intensity": [100.0, 1000.0, 0.0],
            "match_mz_error": [0.1, 0.0, np.nan],
            "signal_to_noise": [10.0, 100.0, np.nan],
            "sample_peak_id": ["p2", "p1", "nan"],
        }
    )
    model = SimpleNamespace(
        trend=None, fit_sigma_ppm=0.3, scoring_mu_ppm=0.0, envelope_tolerance=None
    )
    terms, counts = fit_rows.ion_frames(frame, model)["a"]
    assert {k: counts[k] for k in ("n_lines", "n_matched", "anchor_peak")} == {
        "n_lines": 3,
        "n_matched": 2,
        "anchor_peak": "p1",
    }
    assert counts["lines"]["share"] == pytest.approx([1.0, 0.1, 0.01])
    assert counts["lines"]["error"][2] is None
    assert list(terms.share) == pytest.approx([1.0, 0.1, 0.01])


def _sample():
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def test_the_shipped_score_of_the_lines_a_run_read_is_the_fit_it_stored():
    sample = _sample()
    assert len(sample["rows"]) >= 20
    classes = {row["instrument_class"] for row in sample["rows"]}
    arms = {row["arm"] for row in sample["rows"]}
    assert classes == {"orbitrap", "tof"}
    assert "control" in arms and len(arms) > 1
    for row in sample["rows"]:
        tolerance = EnvelopeTolerance(**row["tolerance"]) if row["tolerance"] else None
        lines = row["lines"]
        terms = fit_rows.ftw.line_terms(
            lines["error"],
            lines["intensity"],
            lines["snr"],
            lines["share"],
            sigma_ppm=np.asarray(lines["sigma"], float),
            tolerance=tolerance,
            n_scans=lines.get("n_scans"),
            n_scans_total=lines.get("n_scans_total"),
        )
        assert fit_rows.ftw.score_as_shipped(terms) == pytest.approx(
            row["stored"], abs=fit_rows.STORED_ROUNDING
        ), row["formula"]


def test_auc_counts_ties_as_half():
    assert fit_report.auc([0.9, 0.8], [0.1, 0.2]) == 1.0
    assert fit_report.auc([0.1], [0.9]) == 0.0
    assert fit_report.auc([0.5, 0.5], [0.5]) == 0.5
    assert fit_report.auc([0.9, 0.4], [0.5, 0.1]) == 0.75
    assert np.isnan(fit_report.auc([], [0.5]))


def test_share_above_median_and_under_a_band():
    assert fit_report.share_above_median([0.2, 0.4, 0.6], [0.3, 0.5, 0.7, 0.4]) == 0.5
    assert fit_report.share_under([0.1, 0.5, 0.75, 0.8], 0.75) == 0.5
    assert np.isnan(fit_report.share_under([], 0.45))


def _rows():
    return pd.DataFrame(
        {
            "set": ["A"] * 6,
            "instrument_class": ["orbitrap"] * 6,
            "arm": ["control"] * 4 + ["swap_adducts"] * 2,
            "formula": ["C1", "C2", "C3", "C4", "C5", "C6"],
            "as_shipped": [0.9, 0.8, 0.5, 0.3, 0.9, 0.2],
            "summed": [0.7, 0.8, 0.4, 0.5, 0.1, 0.1],
            "censored": [0.9, 0.8, 0.5, 0.3, 0.9, 0.2],
            "stored": [0.9, 0.8, 0.5, 0.3, 0.9, 0.2],
            "rescored": [0.9, 0.8, 0.5, 0.3, 0.9, 0.2],
            "read": True,
            "confirmed": [True, False, True, False, False, False],
            "confirmed_by": ["reference", "", "reference", "", "", ""],
        }
    )


def test_crossings_name_each_row_and_band_it_moves_across():
    rows = _rows()
    moved = fit_report.crossings(rows[rows["arm"] == "control"], "summed")
    found = sorted(zip(moved["formula"], moved["band"], moved["direction"]))
    assert found == [("C1", 0.75, "down"), ("C3", 0.45, "down"), ("C4", 0.45, "up")]
    assert fit_report.crossings(rows, "censored").empty


def test_separation_and_bands_read_per_set_arm_and_scorer():
    rows = _rows()
    sep = fit_report.separation(rows).set_index("scorer")
    # 0.9 ties 0.9 (a half) and beats 0.2; each other control row beats 0.2 only
    assert sep.loc["as_shipped", "auc"] == pytest.approx(4.5 / 8)
    assert sep.loc["summed", "auc"] == 1.0
    assert sep.loc["as_shipped", "above_median"] == 0.5
    # Confirmed control rows 0.9 and 0.5 against decoys 0.9 and 0.2.
    assert sep.loc["as_shipped", "auc_confirmed"] == pytest.approx(2.5 / 4)
    assert (sep["control"] == 4).all() and (sep["decoy"] == 2).all()
    bands = fit_report.bands(rows).set_index("scorer")
    assert bands.loc["as_shipped", "under_0.75"] == 0.5
    assert bands.loc["summed", "under_0.45"] == 0.25
    assert bands.loc["summed", "confirmed"] == 2
    assert bands.loc["summed", "confirmed_under_0.45"] == 0.5
    text = fit_report.report(rows)
    assert "Separation of control and decoy rows" in text
    assert "| A | 0.75 | down | C1 |" in text.replace("0.750", "0.75")


def test_the_report_lists_crossing_formulas_of_every_set(tmp_path):
    """Ten formulas a set and band, those with the most rows first, so a large
    set does not push the others out; ``--all-crossings`` lists every one."""
    big = [f"C{n}" for n in range(1, 13)]
    formulas = big + ["C12", "C99"]
    rows = pd.DataFrame(
        {
            "set": ["Z"] * 13 + ["A"],
            "instrument_class": "orbitrap",
            "arm": "control",
            "formula": formulas,
            "as_shipped": 0.9,
            "summed": 0.5,
            "censored": 0.9,
            "stored": 0.9,
            "rescored": 0.9,
            "read": True,
            "confirmed": False,
            "confirmed_by": "",
        }
    )
    source = tmp_path / "rows.parquet"
    rows.to_parquet(source)

    def listed(*extra):
        out = tmp_path / "report.md"
        assert fit_report.main([str(source), "--out", str(out), *extra]) == 0
        cells = [
            [c.strip() for c in line.split("|")[1:-1]]
            for line in out.read_text(encoding="utf-8").splitlines()
        ]
        return [(c[0], c[3]) for c in cells if len(c) == 9 and c[2] == "down"]

    short = listed()
    assert short[:2] == [("A", "C99"), ("Z", "C12")]
    assert len(short) == 11
    assert set(listed("--all-crossings")) == {("A", "C99"), *(("Z", f) for f in big)}


def test_a_crossing_formula_names_what_confirms_any_of_its_rows():
    """An unconfirmed row ahead of a confirmed one does not hide it."""
    rows = pd.concat([_rows()] * 3, ignore_index=True)
    rows = rows[rows["formula"] == "C1"].assign(
        confirmed=[False, True, True],
        confirmed_by=["", "reference", "authors' list"],
    )
    cells = [
        [c.strip() for c in line.split("|")[1:-1]]
        for line in fit_report.report(rows).splitlines()
    ]
    (listed,) = [c for c in cells if len(c) == 9 and c[3] == "C1"]
    assert listed[4:6] == ["3", "2"]
    assert listed[8] == "authors' list, reference"


def test_the_report_counts_rows_not_read_as_stored_and_leaves_out_the_unread():
    rows = _rows()
    unread = rows.iloc[[0, 4]].assign(
        as_shipped=0.0, summed=0.0, censored=0.0, rescored=np.nan, read=False
    )
    off = [0.9, 0.8 + 5e-5, 0.5 + 2e-4, 0.3, 0.9, 0.2]
    table = pd.concat([rows.assign(rescored=off), unread], ignore_index=True)
    again = fit_report.reread(table).set_index("arm")
    assert list(again.loc["control", ["rows", "differ", "not_read"]]) == [5, 1, 1]
    assert list(again.loc["swap_adducts", ["rows", "differ", "not_read"]]) == [3, 0, 1]

    def readings(frame):
        head, _, rest = fit_report.report(frame).partition("## Separation")
        return head, rest

    head, rest = readings(table)
    assert "5 of 8 rows (62.500%) give the stored fit; 1 differ; 2 could not" in head
    assert rest == readings(rows)[1]


def _at(hour):
    return datetime(2027, 1, 1, hour, tzinfo=timezone.utc)


def _run(name, hour, *, engine="mascope", control=None):
    return SimpleNamespace(
        peak_assignment_run_id=name,
        engine=engine,
        decoy="swap_adducts" if control else None,
        config={"decoy_arm": {"control_run_id": control}} if control else {},
        peak_assignment_run_utc_created=_at(hour),
    )


#: One sample's runs, oldest first. In the card's window, 2 to 6, the newest
#: arm is of a control made before it.
RUNS = [
    _run("before", 1),
    _run("control", 3),
    _run("arm", 4, control="control"),
    _run("arm of another control", 5, control="before"),
    _run("after", 7),
    _run("arm of after", 8, control="after"),
    _run("arm of control, later", 9, control="control"),
    _run("reference", 10, engine="peaky"),
]


@pytest.fixture
def read_runs(tmp_path, monkeypatch):
    """The reader's ``main`` on one sample that holds ``RUNS``: the exit code
    and, per arm, the run each written row came from.

    Stand-ins for the backend's modules that open its database on import."""
    import mascope_backend.runtime as backend_runtime

    class Base(DeclarativeBase):
        pass

    class PeakAssignmentRun(Base):
        __tablename__ = "runs"
        peak_assignment_run_id = mapped_column(String, primary_key=True)
        sample_item_id = mapped_column(String)
        status = mapped_column(String)
        peak_assignment_run_utc_created = mapped_column(String)

    class PeakAssignment(Base):
        __tablename__ = "rows"
        peak_assignment_id = mapped_column(String, primary_key=True)
        peak_assignment_run_id = mapped_column(String)
        role = mapped_column(String)
        assigned_formula = mapped_column(String)

    class Session:
        async def execute(self, statement):
            entity = getattr(statement, "column_descriptions", [{}])[0].get("name")
            found = RUNS if entity == "PeakAssignmentRun" else []
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: list(found))
            )

    @asynccontextmanager
    async def session():
        yield Session()

    async def nothing(*_args):
        return None

    async def scored(_sample, _params, run, _rows):
        return [{"formula": run.peak_assignment_run_id, "peak": "p"}]

    monkeypatch.setattr(
        backend_runtime,
        "runtime",
        SimpleNamespace(env=SimpleNamespace(name="bench"), mode="dev"),
    )
    backend = "mascope_backend"
    for name, held in {
        f"{backend}.db": {
            "async_session": session,
            "configure_database_engine": nothing,
        },
        f"{backend}.db.models": {
            "PeakAssignmentRun": PeakAssignmentRun,
            "PeakAssignment": PeakAssignment,
        },
        f"{backend}.api.controllers.samples.lib.samples_fetch": {
            "fetch_sample": nothing
        },
        f"{backend}.api.new.match.params.lib": {"default_match_params": nothing},
    }.items():
        module = ModuleType(name)
        vars(module).update(held)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(fit_rows, "_score_run", scored)
    block = {
        "instrument_class": "tof",
        "samples": {"s": {"items": [{"sample_item_id": "i"}]}},
    }
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"env": "bench", "sets": {"A": block}}))
    out = tmp_path / "rows.parquet"

    def read(card=None):
        args = ["--state", str(state), "--out", str(out)]
        if card is not None:
            (tmp_path / "run.json").write_text(json.dumps(card))
            args += ["--card", str(tmp_path)]
        code = fit_rows.main(args)
        if not out.exists():
            return code, None
        rows = pd.read_parquet(out)
        return code, dict(zip(rows["arm"], rows["formula"]))

    return read


def _card(start, end, **more):
    return {"started": _at(start).isoformat(), "finished": _at(end).isoformat(), **more}


def test_a_cards_rows_are_of_the_runs_made_while_it_ran(read_runs):
    assert read_runs(_card(2, 6)) == (0, {"control": "control", "swap_adducts": "arm"})


def test_without_a_card_the_newest_control_is_read_with_its_own_arm(read_runs):
    assert read_runs() == (0, {"control": "after", "swap_adducts": "arm of after"})


def test_a_card_no_run_was_made_in_is_said_and_writes_nothing(read_runs, capsys):
    assert read_runs(_card(11, 12)) == (2, None)
    assert "no committed row of a completed control run made while the card ran" in (
        capsys.readouterr().out
    )


def test_a_reused_card_is_refused_with_the_card_it_reuses(read_runs, capsys):
    card = _card(3, 3, reused={"path": "develop/20270101"})
    assert read_runs(card) == (2, None)
    assert "develop/20270101" in capsys.readouterr().out


@pytest.mark.parametrize(
    "env, mode, said",
    [("bench", "prod", "MASCOPE_PATH"), ("other", "dev", "MASCOPE_ENV")],
)
def test_a_runtime_that_is_not_the_benchs_is_refused_before_any_read(
    tmp_path, monkeypatch, capsys, env, mode, said
):
    import mascope_backend.runtime as backend_runtime

    monkeypatch.setattr(
        backend_runtime,
        "runtime",
        SimpleNamespace(env=SimpleNamespace(name=env), mode=mode),
    )
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"env": "bench", "sets": {}}), encoding="utf-8")
    out = tmp_path / "rows.parquet"
    assert fit_rows.main(["--state", str(state), "--out", str(out)]) == 2
    # On stdout: a run whose stderr goes to a file still shows it.
    assert said in capsys.readouterr().out
    assert not out.exists()


def test_the_benchs_own_runtime_is_taken():
    runtime = SimpleNamespace(env=SimpleNamespace(name="bench"), mode="dev")
    assert fit_rows.wrong_runtime(runtime, {"env": "bench"}) is None
