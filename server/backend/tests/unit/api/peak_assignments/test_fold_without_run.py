"""Unit tests for the run-less ingest fold.

``fold_sample_peaks_without_run`` is what the ingest hook calls under
``peak_assignment_ingest_ledger = "batch"``: Stage A in memory, the unexplained
peaks as placeholders, and the whole handed to the batch fold with nothing
written to ``peak_assignment``. Everything it reads is patched, so these pin
the contract between the hook and the fold rather than the engine.
"""

from contextlib import ExitStack, asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pandas as pd
import pytest

from mascope_backend.api.new.peak_assignments.engine import SampleMassAccuracy
from mascope_backend.api.new.peak_assignments.envelope_fit import RunEnvelopeFit
from mascope_backend.api.new.peak_assignments.fold_view import fold_run_id
from mascope_backend.api.new.peak_assignments.profiles import NamedContext
from mascope_tools.composition.envelope_tolerance import (
    FORM_DEFAULT,
    EnvelopeLines,
    fit_envelope_tolerance,
)
from mascope_tools.composition.tof_test_set import instrument_class_record


#: The stage list, which looks the library's names up in its own module.
_PIPE = "mascope_backend.api.new.peak_assignments.pipeline"
_RESOLVE = "mascope_backend.api.new.peak_assignments.stage_resolve"
#: What Stage A hands on of a tolerance it fitted nothing for: today's numbers.
NO_ENVELOPE_FIT = RunEnvelopeFit(fit_envelope_tolerance(FORM_DEFAULT, EnvelopeLines()))


#: The modules of the run's path that read a file's instrument type.
_INSTRUMENT_READERS = ("sample_inputs", "model_readers", "stage_a_pass", "judging_loop")


def _instrument_type(**kwargs) -> ExitStack:
    """Patch the instrument type wherever the run's path reads it."""
    stack = ExitStack()
    for module in _INSTRUMENT_READERS:
        stack.enter_context(
            patch(
                f"mascope_backend.api.new.peak_assignments.{module}.get_instrument_type",
                **kwargs,
            )
        )
    return stack


def _stage_a_row(sample_item_id: str, run_id: str) -> dict:
    """One row as Stage A shapes it for the bulk insert it will never see."""
    return {
        "peak_assignment_id": "a" * 32,
        "peak_assignment_run_id": run_id,
        "sample_item_id": sample_item_id,
        "sample_peak_id": "p1",
        "sample_peak_mz": 181.0707,
        "sample_peak_intensity": 5000.0,
        "sample_peak_tof": None,
        "role": "M0",
        "assigned_formula": "C6H12O6",
        "ion_formula": "C6H13O6+",
        "ionization_mechanism_id": None,
        "isotope_label": "M0",
        "isotope_formula": None,
        "source": "database",
        "fit_score": 0.95,
        "mz_error_ppm": 1.0,
        "abundance_error": 0.0,
        "tier": "assigned",
        "target_compound_id": None,
        "target_ion_id": None,
        "owner_peak_assignment_id": None,
        "alternatives": None,
        "provenance": {"p_correct": 0.9},
    }


def _claim(acquired: bool):
    """Stand in for the cross-worker advisory claim, granted or not."""

    @asynccontextmanager
    async def claim(kind, resource_id):
        yield acquired

    return claim


def _patched(
    ineligible: str | None = None,
    *,
    acquired: bool = True,
    in_flight: str | None = None,
):
    """Patch everything the fold reads; return the stack and its mocks."""
    stack = ExitStack()
    sample = SimpleNamespace(
        sample_item_id="si-1",
        sample_item_name="S1",
        filename="f.zarr",
        polarity="+",
        sample_batch_id="sb-1",
    )
    mocks = {
        # The fold takes the same admission an explicit run does, so both halves
        # of it are patched here rather than reaching the database.
        "claim": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.batch_fold.assignment_claim",
                _claim(acquired),
            )
        ),
        "in_flight": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.batch_fold.in_flight_run_id",
                new_callable=AsyncMock,
                return_value=in_flight,
            )
        ),
        "fetch": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.batch_fold.fetch_sample",
                new_callable=AsyncMock,
                return_value=sample,
            )
        ),
        "ineligible": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.batch_fold.ineligible_reason",
                return_value=ineligible,
            )
        ),
        "params": stack.enter_context(
            patch(
                f"{_RESOLVE}.default_match_params",
                new_callable=AsyncMock,
                return_value=SimpleNamespace(
                    isotope_abundance_threshold=0.01, mz_tolerance=2.0
                ),
            )
        ),
        # The setup the sample is bound under, and its labelled reagent's
        # purity: none here, as for a sample bound under no mode.
        "setup": stack.enter_context(
            patch(f"{_RESOLVE}.sample_setup", new_callable=AsyncMock, return_value=None)
        ),
        "purity": stack.enter_context(
            patch(
                f"{_PIPE}.sample_label_purity",
                new_callable=AsyncMock,
                return_value=None,
            )
        ),
        # What the sample's batch decided, which a fold reads as a run does: no
        # known species and no series, unless a test says.
        "batch_species": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.known_species.batch_species_for",
                new_callable=AsyncMock,
                return_value=[],
            )
        ),
        "series": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.batch_lines.batch_series_by_peak",
                new_callable=AsyncMock,
                return_value={},
            )
        ),
        "peaks": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.sample_inputs.load_sample_peaks",
                return_value=pd.DataFrame(
                    {
                        "sample_peak_id": ["p1", "p2"],
                        "mz": [181.0707, 250.1],
                        "intensity": [5000.0, 300.0],
                    }
                ),
            )
        ),
        "mechanisms": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.sample_mechanisms.fetch_sample_mechanisms",
                new_callable=AsyncMock,
                return_value=(["m-h"], []),
            )
        ),
        # The deployment's rows for the profile's secondary channels, which the
        # nitrogen check reads through as a run does. None unless a test says.
        "secondary": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.sample_mechanisms.fetch_mechanisms_by_notation",
                new_callable=AsyncMock,
                return_value=[],
            )
        ),
        "stage_a": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.stage_propose._stage_a_assignments",
                new_callable=AsyncMock,
            )
        ),
        # The context the sample's batch and dataset name lives with them in
        # the database; none unless a test says.
        "named_context": stack.enter_context(
            patch(
                f"{_RESOLVE}.named_context_for",
                new_callable=AsyncMock,
                return_value=NamedContext(),
            )
        ),
        # The file's resolving power, which the gate reads a line's neighbours
        # in. None unless a test says: the instrument functions live in the
        # database.
        "resolution": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.sample_inputs._resolution_of",
                new_callable=AsyncMock,
                return_value=None,
            )
        ),
        "fold": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.batch_fold.fold_sample_into_batch_peaks",
                new_callable=AsyncMock,
                return_value="batch-1",
            )
        ),
        # Where the fold keeps the model it scored the sample at, which has
        # no run to record it on.
        "kept_model": stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.model_readers.record_sample_model",
                new_callable=AsyncMock,
            )
        ),
    }
    mocks["stage_a"].return_value = (
        [_stage_a_row("si-1", fold_run_id("si-1"))],
        None,
        SampleMassAccuracy(),
        NO_ENVELOPE_FIT,
        frozenset(),
        pd.DataFrame(),
        None,
        pd.DataFrame(),
    )
    return stack, mocks


def _capping(row) -> list[str]:
    """The rules that cap a folded row, in its reasons' order."""
    return [
        reason["rule"]
        for reason in (row.provenance or {}).get("tier_reasons", [])
        if reason.get("caps")
    ]


@pytest.mark.asyncio
async def test_folds_stage_a_and_the_placeholders_without_persisting():
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )

    stack, mocks = _patched()
    with stack:
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    fold = mocks["fold"]
    fold.assert_awaited_once()
    args, kwargs = fold.call_args
    assert args == ("si-1",)
    # Nothing was written to peak_assignment, and the fold is told so.
    assert kwargs["persisted"] is False
    rows = kwargs["rows"]
    assert [row.sample_peak_id for row in rows] == ["p1", "p2"]
    assert rows[0].assigned_formula == "C6H12O6"
    assert rows[0].provenance["p_correct"] == 0.9
    # The unexplained peak is a placeholder, as it is in a run's ledger.
    assert rows[1].role == "unassigned" and rows[1].assigned_formula is None
    assert rows[1].sample_peak_intensity == 300.0
    # Every row is stamped with the derived run's id: the run it will never be.
    assert {row.peak_assignment_run_id for row in rows} == {fold_run_id("si-1")}

    # Stage A ran database-first, with the same id to stamp its rows with.
    stage_a = mocks["stage_a"]
    stage_a.assert_awaited_once()
    assert stage_a.call_args.args[1].run_untargeted is False
    assert stage_a.call_args.args[5] == fold_run_id("si-1")


@pytest.mark.asyncio
async def test_the_fold_keeps_the_model_it_scored_the_sample_at():
    # MAS-725: the fold has no run to record its model on, so it keeps it for
    # the sample, in the shape a run's config holds it, and every reader
    # outside a run reads it there (``model_readers.recorded_measurement``).
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )
    from mascope_tools.composition.measurement_model import MeasurementModel

    stack, mocks = _patched()
    with stack:
        await fold_sample_peaks_without_run("si-1")

    mocks["kept_model"].assert_awaited_once()
    sample_item_id, record = mocks["kept_model"].await_args.args
    assert sample_item_id == "si-1"
    assert set(record) == {"measurement_model", "envelope_tolerance", "level_space"}
    assert record["envelope_tolerance"] == NO_ENVELOPE_FIT.record()
    # Its level space with it, whose families the batch's level stage votes
    # (MAS-1698): the space it levelled the fold's rows in.
    space = record["level_space"]
    assert space["base"] and space["profile"] and "families" in space
    assert space["curated"] == len(space["curated_formulas"])
    model = MeasurementModel.from_run_config(record)
    # Stage A measured nothing here: the class's width stands in, and the
    # refit found too few commits to take.
    assert (model.version, model.sigma_source) == (1, "instrument_class")
    assert record["measurement_model"]["gate"]["refit"]["fitted"] is False
    assert record["measurement_model"]["scoring"]["mz_tolerance_ppm"] == 2.0


@pytest.mark.asyncio
async def test_a_fold_that_takes_v2_keeps_v2_for_the_sample():
    # The refit moves the centre beyond the bound: the fold scores and caps at
    # v2, and keeps v2, not the v1 it ranked at, for every reader outside it.
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )
    from mascope_backend.api.new.peak_assignments.mass_gate import MassCalibration
    from mascope_tools.composition.measurement_model import MeasurementModel

    stack, mocks = _patched()
    refitted = MassCalibration(mu_ppm=-1.5, sigma_ppm=0.2, anchors=40)
    with stack:
        stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.mass_gate."
                "fit_run_mass_accuracy",
                return_value=refitted,
            )
        )
        await fold_sample_peaks_without_run("si-1")

    _sample_item_id, record = mocks["kept_model"].await_args.args
    assert record["measurement_model"]["gate"]["refit"]["adopted"] is True
    model = MeasurementModel.from_run_config(record)
    assert model.version == 2
    assert model.scoring_mu_ppm == pytest.approx(-1.5)
    assert record["measurement_model"]["ranked_at"]["version"] == 1


@pytest.mark.asyncio
async def test_the_fold_runs_every_stage_of_the_list():
    # The fold is the stage list's INGEST_FOLD path: the known set alone
    # proposed, every stage from resolving the chemistry to keeping the rows.
    from mascope_backend.api.new.peak_assignments import pipeline
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )

    passes = []
    run_stages = pipeline.run_stages

    async def recording(ctx):
        passes.append(ctx)
        return await run_stages(ctx)

    stack, _mocks = _patched()
    with stack:
        stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.batch_fold.run_stages",
                side_effect=recording,
            )
        )
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    (ctx,) = passes
    assert ctx.path is pipeline.INGEST_FOLD
    assert ctx.path.proposal is pipeline.Proposal.KNOWN
    assert ctx.ran == list(pipeline.STAGES)
    assert ctx.search is None
    # The batch's series records, which a run's elect stage reads too.
    _mocks["series"].assert_awaited_once_with("si-1")


@pytest.mark.asyncio
async def test_the_fold_reads_labelled_lines_at_its_setups_purity():
    # MAS-905: every stage of the fold reads a labelled reagent's lines at the
    # purity the sample's setup carries, as a run of it does.
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )
    from mascope_tools.composition.custom_elements import CUSTOM_ELEMENTS, label_purity

    stack, mocks = _patched()
    mocks["purity"].return_value = 0.9
    seen = []
    stage_a = mocks["stage_a"].return_value

    async def stage_a_reads(*args, **kwargs):
        seen.append(label_purity("^N"))
        return stage_a

    mocks["stage_a"].side_effect = stage_a_reads
    with stack:
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    mocks["purity"].assert_awaited_once_with("si-1")
    assert seen == [0.9]
    assert label_purity("^N") == CUSTOM_ELEMENTS["^N"].default_purity


@pytest.mark.asyncio
async def test_stage_a_is_told_where_the_reagent_lines_put_the_axis():
    """The fold's Stage A falls back to the reagent lines' offset as a run's does.

    Otherwise a sample whose library is too thin to fit an offset would be
    scored at zero on this ledger and at its reagent lines' offset in the run
    that later replaces it.
    """
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )
    from mascope_tools.composition.reagents import reagent_library

    ladder = {cluster.label: cluster.mz for cluster in reagent_library("UR")}
    low = 1.0 - 1.3e-6
    labels = ("[CH4N2O+H]+", "[(CH4N2O)2+H]+", "[(CH4N2O)3+H]+")
    stack, mocks = _patched()
    # An Orbitrap, whose scoring width 1.3 ppm is beyond.
    stack.enter_context(_instrument_type(return_value="orbi"))
    stack.enter_context(patch(f"{_RESOLVE}.get_instrument_type", return_value="orbi"))
    mocks["peaks"].return_value = pd.DataFrame(
        {
            "sample_peak_id": ["p1", "r1", "r2", "r3"],
            "mz": [181.0707] + [ladder[label] * low for label in labels],
            "intensity": [5000.0, 2.0e6, 3.0e6, 1.0e5],
        }
    )
    mocks["mechanisms"].return_value = (
        ["m-h", "m-urea"],
        [
            SimpleNamespace(
                ionization_mechanism_id=mechanism_id,
                ionization_mechanism=notation,
                ionization_mechanism_polarity="+",
            )
            for mechanism_id, notation in (
                ("m-h", "[M+H]+"),
                ("m-urea", "[M+CH4N2O+H]+"),
            )
        ],
    )
    with stack:
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    offset = mocks["stage_a"].call_args.kwargs["reagent_offset"]
    assert (offset.lines, offset.beyond_width) == (3, True)
    assert offset.mu_ppm == pytest.approx(-1.3, abs=1e-6)


@pytest.mark.asyncio
@pytest.mark.parametrize("read", [True, False], ids=["read", "none"])
async def test_the_fold_claims_the_source_s_lines_at_the_files_resolution(read):
    """The pre-pass reads an isotope line as one peak of the file here as a run
    does, or the two ledgers disagree about which peaks are the source's."""
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )
    from mascope_tools.composition.heuristic_filter import predict_resolved_isotopes
    from mascope_tools.composition.reagents import reagent_library

    def tof(mz):
        return 5000.0

    ladder = {cluster.label: cluster.mz for cluster in reagent_library("UR")}
    # The urea dimer's peak one mass unit up on a TOF, 19 ppm under its 13C line.
    mzs, _, labels = predict_resolved_isotopes("C2H9N4O2", 1, 1e-3, tof)
    stack, mocks = _patched()
    stack.enter_context(_instrument_type(return_value="orbi"))
    stack.enter_context(patch(f"{_RESOLVE}.get_instrument_type", return_value="orbi"))
    mocks["peaks"].return_value = pd.DataFrame(
        {
            "sample_peak_id": ["p1", "r1", "r2", "r2-m1"],
            "mz": [
                181.0707,
                ladder["[CH4N2O+H]+"],
                ladder["[(CH4N2O)2+H]+"],
                float(mzs[labels.index("13C")]),
            ],
            "intensity": [5000.0, 2.0e6, 3.0e6, 1.1e5],
        }
    )
    mocks["mechanisms"].return_value = (
        ["m-h", "m-urea"],
        [
            SimpleNamespace(
                ionization_mechanism_id=mechanism_id,
                ionization_mechanism=notation,
                ionization_mechanism_polarity="+",
            )
            for mechanism_id, notation in (
                ("m-h", "[M+H]+"),
                ("m-urea", "[M+CH4N2O+H]+"),
            )
        ],
    )
    mocks["resolution"].return_value = tof if read else None
    with stack:
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    mocks["resolution"].assert_awaited_once()
    folded = {row.sample_peak_id: row for row in mocks["fold"].call_args.kwargs["rows"]}
    assert (folded["r2-m1"].role == "reagent") is read


@pytest.mark.asyncio
async def test_the_fold_gates_its_stage_a_rows_as_a_run_does():
    """A Stage A row off calibration is capped on this ledger too.

    Every commit here is a Stage A one, and the gate caps a row off calibration
    in a run unless an isotopologue tracks it, whether the target library or a
    reference mirror won it. A fold that skipped the gate would hold those rows
    at a tier the run takes from them.
    """
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )

    run_id = fold_run_id("si-1")

    def stage_a_row(row_id, ppm, compound):
        return _stage_a_row("si-1", run_id) | {
            "peak_assignment_id": row_id,
            "sample_peak_id": f"peak-{row_id}",
            "mz_error_ppm": ppm,
            "target_compound_id": compound,
        }

    rows = [
        stage_a_row(f"anchor-{i}", 0.1 if i % 2 else -0.1, f"compound-{i}")
        for i in range(12)
    ] + [
        stage_a_row("library", 5.0, "compound-library"),
        stage_a_row("seed", 5.0, None),
    ]

    stack, mocks = _patched()
    mocks["stage_a"].return_value = (
        rows,
        None,
        SampleMassAccuracy(0.0, 0.1, 12),
        NO_ENVELOPE_FIT,
        frozenset(),
        pd.DataFrame(),
        None,
        pd.DataFrame(),
    )
    with stack:
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    folded = {row.sample_peak_id: row for row in mocks["fold"].call_args.kwargs["rows"]}
    assert folded["peak-library"].tier == "below_assignability"
    assert folded["peak-seed"].tier == "below_assignability"
    assert folded["peak-seed"].assigned_formula == "C6H12O6"


@pytest.mark.asyncio
@pytest.mark.parametrize("ladder_shown", [True, False], ids=["ladder", "no ladder"])
async def test_the_fold_anchors_its_gate_on_the_source_s_lines_as_a_run_does(
    ladder_shown,
):
    """Five library lines are too few to fit a calibration; with the source's
    three ladder ions they are enough, here as in a run, and the row off
    calibration is capped on this ledger as the run that replaces it caps it.

    Each library line has the 13C line that tracks it, which is what makes it
    an anchor (MAS-1250). The row off calibration is one a reference list names
    too, so that only the gate is asked of it, not the lone-peak rule.
    """
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )
    from mascope_tools.composition.reagents import reagent_library

    run_id = fold_run_id("si-1")

    def stage_a_row(row_id, ppm):
        return _stage_a_row("si-1", run_id) | {
            "peak_assignment_id": row_id,
            "sample_peak_id": f"peak-{row_id}",
            "mz_error_ppm": ppm,
            "target_compound_id": f"compound-{row_id}",
        }

    rows = []
    for i in range(5):
        anchor = stage_a_row(f"anchor-{i}", 0.1 if i % 2 else -0.1)
        rows += [
            anchor,
            stage_a_row(f"anchor-{i}-13C", anchor["mz_error_ppm"])
            | {
                "role": "iso_child",
                "isotope_label": "13C",
                "owner_peak_assignment_id": f"anchor-{i}",
            },
        ]
    off = stage_a_row("off", 5.0)
    off["provenance"] = {"p_correct": 0.9, "reference_identities": [{"name": "x"}]}
    rows.append(off)
    ladder = {cluster.label: cluster.mz for cluster in reagent_library("UR")}
    labels = ("[CH4N2O+H]+", "[(CH4N2O)2+H]+", "[(CH4N2O)3+H]+")
    stack, mocks = _patched()
    stack.enter_context(_instrument_type(return_value="orbi"))
    stack.enter_context(patch(f"{_RESOLVE}.get_instrument_type", return_value="orbi"))
    mocks["peaks"].return_value = pd.DataFrame(
        {
            "sample_peak_id": ["peak-off", "r1", "r2", "r3"],
            "mz": [181.0707]
            + [ladder[label] * (1.0 if ladder_shown else 1.001) for label in labels],
            "intensity": [5000.0, 2.0e6, 3.0e6, 1.0e5],
        }
    )
    mocks["mechanisms"].return_value = (
        ["m-h", "m-urea"],
        [
            SimpleNamespace(
                ionization_mechanism_id=mechanism_id,
                ionization_mechanism=notation,
                ionization_mechanism_polarity="+",
            )
            for mechanism_id, notation in (
                ("m-h", "[M+H]+"),
                ("m-urea", "[M+CH4N2O+H]+"),
            )
        ],
    )
    mocks["stage_a"].return_value = (
        rows,
        None,
        SampleMassAccuracy(),
        NO_ENVELOPE_FIT,
        frozenset(),
        pd.DataFrame(),
        None,
        pd.DataFrame(),
    )
    with stack:
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    folded = {row.sample_peak_id: row for row in mocks["fold"].call_args.kwargs["rows"]}
    # The calibrated window rests on the same anchors (MAS-1697): the five
    # tracked library lines and, where the ladder is claimed, its three lines,
    # read on the sample's class; the fold keeps it with its model.
    _sample_item_id, kept = mocks["kept_model"].await_args.args
    window = kept["measurement_model"]["calibrated_window"]
    assert (window["commits"], window["source_lines"]) == (5, 3 if ladder_shown else 0)
    assert (window["instrument"], window["calibrated_alone"]) == ("orbi", False)
    # And the file's instrument class, R(200) of its width model (MAS-1709):
    # none here, read on the sample's type.
    assert kept["measurement_model"]["instrument_class"] == instrument_class_record(
        None, "orbi"
    )
    anchors = {
        peak: row.provenance["calibrated_window"]["anchor"]
        for peak, row in folded.items()
        if "calibrated_window" in (row.provenance or {})
    }
    assert anchors["peak-anchor-0"] is True and anchors["peak-off"] is False
    if ladder_shown:
        assert all(anchors[peak] for peak in ("r1", "r2", "r3"))
        assert {folded[peak].role for peak in ("r1", "r2", "r3")} == {"reagent"}
        assert folded["peak-off"].tier == "below_assignability"
    else:
        # A thousand ppm off its masses, the ladder is not claimed, and five
        # lines alone measure nothing to cap a row on: no calibration holds it,
        # only that no line of its isotope pattern was read (MAS-1288).
        assert {folded[peak].role for peak in ("r1", "r2", "r3")} == {"unassigned"}
        assert folded["peak-off"].tier == "candidate"
        assert _capping(folded["peak-off"]) == ["no_line_read"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "noise, neighbour, tier",
    [
        # Faint and alone: a 1.3 ppm miss is within what its noise explains.
        (3.0, False, "candidate"),
        # Bright and alone: the same miss is a coincidence, 2.5 widths from the
        # centre, which a run holds at candidate as well.
        (300.0, False, "candidate"),
        # Faint, beside a peak as tall, 6 ppm off: twelve widths from the
        # centre, and its neighbour's push explains it where its noise alone
        # would not, so it is held at candidate rather than dropped below.
        (3.0, True, "candidate"),
    ],
)
async def test_the_fold_reads_an_isotopologue_s_line_as_a_run_does(
    noise, neighbour, tier
):
    """An isotopologue that misses its parent is held on this ledger too, and
    the gate reads its line off the same spectrum and resolution a run does."""
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )

    run_id = fold_run_id("si-1")
    miss = 6.0 if neighbour else 1.3

    def stage_a_row(row_id, ppm, *, mz, role="M0", owner=None):
        return _stage_a_row("si-1", run_id) | {
            "peak_assignment_id": row_id,
            "sample_peak_id": f"peak-{row_id}",
            "sample_peak_mz": mz,
            "mz_error_ppm": ppm,
            "target_compound_id": f"compound-{row_id}" if role == "M0" else "c-m0",
            "role": role,
            "owner_peak_assignment_id": owner,
        }

    rows = [
        stage_a_row(f"anchor-{i}", 0.1 if i % 2 else -0.1, mz=300.0 + i)
        for i in range(12)
    ] + [
        stage_a_row("m0", 0.0, mz=181.0707),
        stage_a_row("line", miss, mz=182.0741, role="iso_child", owner="m0"),
    ]
    peaks = {
        "sample_peak_id": [row["sample_peak_id"] for row in rows],
        "mz": [row["sample_peak_mz"] for row in rows],
        "intensity": [5000.0] * 13 + [300.0],
        "signal_to_noise": [500.0] * 13 + [noise],
    }
    if neighbour:
        peaks["sample_peak_id"].append("beside")
        peaks["mz"].append(182.0741 * (1 + 30e-6))
        peaks["intensity"].append(300.0)
        peaks["signal_to_noise"].append(3.0)

    stack, mocks = _patched()
    # An Orbitrap, whose lines track their parents within 0.9 ppm.
    stack.enter_context(_instrument_type(return_value="orbi"))
    stack.enter_context(patch(f"{_RESOLVE}.get_instrument_type", return_value="orbi"))
    mocks["stage_a"].return_value = (
        rows,
        None,
        SampleMassAccuracy(0.0, 0.1, 12),
        NO_ENVELOPE_FIT,
        frozenset(),
        pd.DataFrame(),
        None,
        pd.DataFrame(),
    )
    mocks["peaks"].return_value = pd.DataFrame(peaks)
    # Twenty-ppm lines, so the neighbour 30 ppm off sits 1.5 of them away and
    # pushes by a quarter width, 5 ppm.
    mocks["resolution"].return_value = lambda mz: 50_000.0
    with stack:
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    mocks["resolution"].assert_awaited_once()
    folded = {row.sample_peak_id: row for row in mocks["fold"].call_args.kwargs["rows"]}
    line = folded["peak-line"]
    assert line.tier == tier
    expected = "in_doubt" if noise < 10 else "untracked"
    assert line.provenance["mass_gate"]["tracking"] == expected
    # The gate holds nothing against the line's owner; the tiering rules a
    # run asks of it are the fold's too (``test_the_fold_tiers_...``).
    assert "ceiling" not in folded["peak-m0"].provenance["mass_gate"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ammonium_shows, capping",
    [(True, "ambiguous_nitrogen"), (False, "no_line_read")],
)
async def test_the_fold_asks_a_mirror_rows_nitrogen_count_as_a_run_does(
    ammonium_shows, capping
):
    """A reference-list row whose ion reads as well another way is capped here too.

    Dimethylformamide through [M+H]+ is acrolein through the ammonium adduct, the
    uronium profile's secondary channel. Where the spectrum shows that channel's
    carrier a run reads the row through it and caps it at candidate, so the
    fold does as well. Where it does not, no run reads that channel, and only
    the line no isotope of its pattern was read on holds it (MAS-1288).
    """
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )

    dimethylformamide = _stage_a_row("si-1", fold_run_id("si-1")) | {
        "sample_peak_mz": 74.06004,
        "assigned_formula": "C3H7N1O1",
        "ion_formula": "C3H8N1O1+",
        "ionization_mechanism_id": "m-h",
    }
    peaks = {"sample_peak_id": ["p1"], "mz": [74.06004], "intensity": [5000.0]}
    if ammonium_shows:
        # The urea-ammonium cluster the channel is detected by.
        peaks["sample_peak_id"].append("p2")
        peaks["mz"].append(78.06619)
        peaks["intensity"].append(1000.0)

    def mechanism(mechanism_id, notation):
        return SimpleNamespace(
            ionization_mechanism_id=mechanism_id,
            ionization_mechanism=notation,
            ionization_mechanism_polarity="+",
        )

    stack, mocks = _patched()
    mocks["stage_a"].return_value = (
        [dimethylformamide],
        None,
        SampleMassAccuracy(),
        NO_ENVELOPE_FIT,
        frozenset(),
        pd.DataFrame(),
        None,
        pd.DataFrame(),
    )
    mocks["peaks"].return_value = pd.DataFrame(peaks)
    mocks["mechanisms"].return_value = (
        ["m-h", "m-urea"],
        [mechanism("m-h", "[M+H]+"), mechanism("m-urea", "[M+CH4N2O+H]+")],
    )
    mocks["secondary"].return_value = [mechanism("m-nh4", "[M+NH4]+")]
    with stack:
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    folded = {row.sample_peak_id: row for row in mocks["fold"].call_args.kwargs["rows"]}
    assert folded["p1"].assigned_formula == "C3H7N1O1"
    assert folded["p1"].tier == "candidate"
    assert capping in _capping(folded["p1"])
    assert ("ambiguous_nitrogen" in _capping(folded["p1"])) is ammonium_shows


@pytest.mark.asyncio
async def test_the_fold_reads_a_list_through_the_channels_a_run_opens():
    """The fold resolves a run's channels before its Stage A, so a reference
    list is read through them on this ledger as in a run, and a reading
    through one is held as a run holds it.

    A charge-transfer source declares electron transfer alone; methyl loss,
    the siloxanes' base peak there, is a channel the run opens for itself.
    """
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )

    def mechanism(mechanism_id, notation):
        return SimpleNamespace(
            ionization_mechanism_id=mechanism_id,
            ionization_mechanism=notation,
            ionization_mechanism_polarity="+",
        )

    d4 = _stage_a_row("si-1", fold_run_id("si-1")) | {
        "sample_peak_mz": 281.0512,
        "assigned_formula": "C8H24O4Si4",
        "ion_formula": "C7H21O4Si4+",
        "ionization_mechanism_id": "m-me",
    }
    stack, mocks = _patched()
    mocks["stage_a"].return_value = (
        [d4],
        None,
        SampleMassAccuracy(),
        NO_ENVELOPE_FIT,
        frozenset(),
        pd.DataFrame(),
        None,
        pd.DataFrame(),
    )
    # The window starts above every probe of the source's channels, so its
    # silence there is the window's and the channels are opened.
    mocks["peaks"].return_value = pd.DataFrame(
        {"sample_peak_id": ["p1"], "mz": [281.0512], "intensity": [5000.0]}
    )
    mocks["mechanisms"].return_value = (["m-ct"], [mechanism("m-ct", "[M]+.")])
    mocks["secondary"].return_value = [
        mechanism("m-me", "[M-CH3]+"),
        mechanism("m-h", "[M+H]+"),
    ]
    with stack:
        stack.enter_context(_instrument_type(return_value="orbi"))
        stack.enter_context(
            patch(f"{_RESOLVE}.get_instrument_type", return_value="orbi")
        )
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    args = mocks["stage_a"].call_args.args
    assert args[3] == ["m-ct"]
    assert [m.ionization_mechanism_id for m in args[4]] == ["m-ct", "m-me", "m-h"]
    folded = {row.sample_peak_id: row for row in mocks["fold"].call_args.kwargs["rows"]}
    assert folded["p1"].assigned_formula == "C8H24O4Si4"
    assert folded["p1"].tier == "candidate"
    assert folded["p1"].provenance["minor_channel"] == {
        "corroborated_by": None,
        "capped": True,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("abstracts", [True, False], ids=["hydride", "none"])
async def test_the_fold_climbs_the_ladders_through_the_channels_a_run_opens(
    abstracts,
):
    """The reagent pre-pass's ladder claim reads the channels the run opens,
    so the fold resolves them first: an ethanol less a hydride holding a
    second ethanol is the source's ion only where the run abstracts a hydride,
    a channel a charge-transfer mode does not declare."""
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )
    from mascope_tools.composition.reagents import ion_mz

    def mechanism(mechanism_id, notation):
        return SimpleNamespace(
            ionization_mechanism_id=mechanism_id,
            ionization_mechanism=notation,
            ionization_mechanism_polarity="+",
        )

    stack, mocks = _patched()
    # The window ends below the beam, so the hydride channel is opened on the
    # window's silence where the deployment has its row.
    mocks["peaks"].return_value = pd.DataFrame(
        {
            "sample_peak_id": ["core", "rung"],
            "mz": [ion_mz("C2H5O", 1), ion_mz("C4H11O2", 1)],
            "intensity": [1.0e6, 5.0e5],
        }
    )
    mocks["mechanisms"].return_value = (["m-ct"], [mechanism("m-ct", "[M]+.")])
    mocks["secondary"].return_value = [mechanism("m-hy", "[M-H]+")] if abstracts else []
    with stack:
        stack.enter_context(_instrument_type(return_value="orbi"))
        stack.enter_context(
            patch(f"{_RESOLVE}.get_instrument_type", return_value="orbi")
        )
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    folded = {row.sample_peak_id: row for row in mocks["fold"].call_args.kwargs["rows"]}
    assert (folded["rung"].role == "reagent") is abstracts
    assert folded["core"].role != "reagent"


@pytest.mark.asyncio
async def test_the_pre_passes_claims_are_folded_and_kept_out_of_stage_a():
    """The reagent pre-pass claims first and the artifact pass after it, never
    a peak the first took; both passes' rows reach the ledger, and Stage A is
    offered neither's peaks, as in a run."""
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )
    from mascope_tools.composition.reagents import reagent_library

    ladder = {cluster.label: cluster.mz for cluster in reagent_library("UR")}
    labels = ("[CH4N2O+H]+", "[(CH4N2O)2+H]+", "[(CH4N2O)3+H]+")
    stack, mocks = _patched()
    stack.enter_context(_instrument_type(return_value="orbi"))
    stack.enter_context(patch(f"{_RESOLVE}.get_instrument_type", return_value="orbi"))
    mocks["peaks"].return_value = pd.DataFrame(
        {
            "sample_peak_id": ["p1", "r1", "r2", "r3", "p-lobe"],
            "mz": [181.0707] + [ladder[label] for label in labels] + [181.0750],
            "intensity": [5000.0, 2.0e6, 3.0e6, 1.0e5, 5.0],
        }
    )
    mocks["mechanisms"].return_value = (
        ["m-h", "m-urea"],
        [
            SimpleNamespace(
                ionization_mechanism_id=mechanism_id,
                ionization_mechanism=notation,
                ionization_mechanism_polarity="+",
            )
            for mechanism_id, notation in (
                ("m-h", "[M+H]+"),
                ("m-urea", "[M+CH4N2O+H]+"),
            )
        ],
    )
    artifact = stack.enter_context(
        patch(
            "mascope_backend.api.new.peak_assignments.prepasses.claim_artifact_peaks",
            side_effect=lambda df, *_args: df[df["sample_peak_id"] == "p-lobe"],
        )
    )
    with stack:
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    # The artifact pass is told what the reagent pre-pass took.
    assert artifact.call_args.args[2] == {"r1", "r2", "r3"}
    folded = {row.sample_peak_id: row for row in mocks["fold"].call_args.kwargs["rows"]}
    assert {folded[peak].role for peak in ("r1", "r2", "r3")} == {"reagent"}
    assert folded["p-lobe"].role == "artifact"
    assert mocks["stage_a"].call_args.kwargs["excluded_peak_ids"] == {
        "r1",
        "r2",
        "r3",
        "p-lobe",
    }


@pytest.mark.asyncio
async def test_an_ineligible_sample_is_skipped_and_nothing_is_written():
    """A blank, or a sample whose calibration is unverified, is refused a run;
    it is refused a fold on the same grounds, and nothing reaches the batch."""
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )

    stack, mocks = _patched(ineligible="the sample is a blank")
    with stack:
        assert await fold_sample_peaks_without_run("si-1") is None

    mocks["stage_a"].assert_not_called()
    mocks["fold"].assert_not_called()


@pytest.mark.asyncio
async def test_a_sample_with_a_run_in_flight_is_not_folded():
    """An explicit run is assigning the sample, so the fold stands down.

    Both write the sample's members and the fold keeps only what Stage A found,
    so folding here would drop the run's untargeted results from the ledger
    while its `peak_assignment` rows stayed. The run folds itself when it
    completes, so nothing is lost by standing down.
    """
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )

    stack, mocks = _patched(in_flight="run-9")
    with stack:
        assert await fold_sample_peaks_without_run("si-1") is None

    mocks["stage_a"].assert_not_called()
    mocks["fold"].assert_not_called()


@pytest.mark.asyncio
async def test_a_sample_another_worker_holds_is_not_folded():
    """The claim is what makes the stand-down hold across workers: the
    in-process set only knows about folds this process started."""
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )

    stack, mocks = _patched(acquired=False)
    with stack:
        assert await fold_sample_peaks_without_run("si-1") is None

    # Refused before the durable check, which is a query the claim holder has
    # already made.
    mocks["in_flight"].assert_not_called()
    mocks["stage_a"].assert_not_called()
    mocks["fold"].assert_not_called()


class TestTheFoldClaimsInTheRunsWindow:
    """The reagent pre-pass claims within the resolved profile's
    ``mz_precision_ppm``, and that comes from the sample's instrument class. The
    fold has to read the same class an explicit run does, or the two ledgers
    disagree about which peaks are reagent - which is the one thing the shared
    helper exists to prevent.
    """

    @staticmethod
    def _resolve_spy(stack, instrument):
        """Patch the instrument read and capture what resolve_profile is told."""
        from mascope_backend.api.new.peak_assignments import stage_resolve

        seen = {}
        stack.enter_context(_instrument_type(side_effect=instrument))
        stack.enter_context(
            patch(f"{_RESOLVE}.get_instrument_type", side_effect=instrument)
        )
        real = stage_resolve.resolve_profile

        def spy(config, **kwargs):
            seen.update(kwargs)
            return real(config, **kwargs)

        stack.enter_context(patch(f"{_RESOLVE}.resolve_profile", side_effect=spy))
        return seen

    @pytest.mark.asyncio
    async def test_the_instrument_class_reaches_the_profile(self):
        from mascope_backend.api.new.peak_assignments.batch_fold import (
            fold_sample_peaks_without_run,
        )

        stack, _ = _patched()
        with stack:
            seen = self._resolve_spy(stack, lambda _filename: "orbi")
            await fold_sample_peaks_without_run("si-1")

        assert seen["instrument_type"] == "orbi"

    @pytest.mark.asyncio
    async def test_the_context_the_batch_names_reaches_the_profile(self):
        # Step 3.6: the fold resolves the context a run of the sample would,
        # the one its batch or dataset names.
        from mascope_backend.api.new.peak_assignments.batch_fold import (
            fold_sample_peaks_without_run,
        )

        stack, mocks = _patched()
        mocks["named_context"].return_value = NamedContext(batch="chamber")
        with stack:
            seen = self._resolve_spy(stack, lambda _filename: "orbi")
            await fold_sample_peaks_without_run("si-1")

        mocks["named_context"].assert_awaited_with("sb-1")
        assert seen["named_context"] == NamedContext(batch="chamber")

    @pytest.mark.asyncio
    async def test_stage_a_is_told_the_class_width_the_fold_resolved(self):
        """Where the target library fits no width, Stage A stands in the class's.

        That is the width a run stands in, so a fold and a run on the same thin
        sample score its Stage A rows alike.
        """
        from mascope_backend.api.new.peak_assignments.batch_fold import (
            fold_sample_peaks_without_run,
        )

        stack, mocks = _patched()
        with stack:
            self._resolve_spy(stack, lambda _filename: "orbi")
            await fold_sample_peaks_without_run("si-1")

        assert mocks["stage_a"].call_args.kwargs["fallback_sigma_ppm"] == 0.3

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "context, ceiling", [("ambient-air", "shipped"), ("none", None)]
    )
    async def test_stage_a_is_told_the_ceiling_the_fold_resolved(
        self, context, ceiling
    ):
        """The fold matches the reference under the context it resolved, as a
        run does, so the two ledgers hold the same known set."""
        from dataclasses import replace

        from mascope_backend.api.new.peak_assignments import stage_resolve
        from mascope_backend.api.new.peak_assignments.batch_fold import (
            fold_sample_peaks_without_run,
        )
        from mascope_tools.composition.profiles import (
            KNOWN_WINDOW_CEILING,
            get_chemistry_context,
        )

        real = stage_resolve.resolve_profile

        def resolved_under_the_context(config, **kwargs):
            return replace(
                real(config, **kwargs), context=get_chemistry_context(context)
            )

        stack, mocks = _patched()
        with stack:
            stack.enter_context(_instrument_type(return_value="orbi"))
            stack.enter_context(
                patch(f"{_RESOLVE}.get_instrument_type", return_value="orbi")
            )
            stack.enter_context(
                patch(
                    f"{_RESOLVE}.resolve_profile",
                    side_effect=resolved_under_the_context,
                )
            )
            await fold_sample_peaks_without_run("si-1")

        expected = KNOWN_WINDOW_CEILING if ceiling == "shipped" else None
        assert mocks["stage_a"].call_args.kwargs["known_window"] == expected

    @pytest.mark.asyncio
    async def test_a_filename_that_names_no_instrument_does_not_fail_the_fold(self):
        """The parse raises for a sample that keeps no data file and whose name
        does not say. Standing down is this path's contract, so the fold reads
        it defensively and carries on with no class."""
        from mascope_backend.api.new.peak_assignments.batch_fold import (
            fold_sample_peaks_without_run,
        )

        def boom(_filename):
            raise ValueError("the name does not say")

        stack, mocks = _patched()
        with stack:
            seen = self._resolve_spy(stack, boom)
            assert await fold_sample_peaks_without_run("si-1") == "batch-1"

        assert seen["instrument_type"] is None
        mocks["fold"].assert_awaited_once()


@pytest.mark.asyncio
async def test_the_fold_takes_its_batchs_word_as_a_run_does():
    """The reagent pre-pass reads the batch's known species on this path too
    (step 4.2h), so the two ledgers agree on which peaks are the source's."""
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )
    from mascope_backend.api.new.peak_assignments.reagent_pass import batch_species_from
    from mascope_tools.composition.reagents import ion_mz

    species = batch_species_from(
        {
            "species": {"kind": "library", "ion_formula": "C3H13N6O3+"},
            "verdict": "present",
            "held": None,
            "reads": {},
        },
        "bp-trimer",
    )
    stack, mocks = _patched()
    batch_species = stack.enter_context(
        patch(
            "mascope_backend.api.new.peak_assignments.known_species.batch_species_for",
            new_callable=AsyncMock,
            return_value=[species],
        )
    )
    stack.enter_context(_instrument_type(return_value="orbi"))
    stack.enter_context(patch(f"{_RESOLVE}.get_instrument_type", return_value="orbi"))
    mocks["peaks"].return_value = pd.DataFrame(
        {
            "sample_peak_id": ["m", "d", "t"],
            "mz": [ion_mz("CH5N2O", 1), ion_mz("C2H9N4O2", 1), ion_mz("C3H13N6O3", 1)],
            "intensity": [1.0e9, 5.0e8, 1.0e3],
        }
    )
    mocks["mechanisms"].return_value = (
        ["m-urea"],
        [
            SimpleNamespace(
                ionization_mechanism_id="m-urea",
                ionization_mechanism="[M+CH4N2O+H]+",
                ionization_mechanism_polarity="+",
            )
        ],
    )
    with stack:
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    batch_species.assert_awaited_once()
    rows = {row.sample_peak_id: row for row in mocks["fold"].call_args.kwargs["rows"]}
    assert rows["t"].role == "reagent"
    assert rows["t"].provenance["reagent"]["reason"] == "batch_known_species"


@pytest.mark.asyncio
async def test_the_folds_mass_gate_reads_the_sources_lines_by_the_calibrant_cap():
    from mascope_backend.api.new.peak_assignments import judging_loop, pipeline
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )
    from mascope_backend.api.new.peak_assignments.mass_gate import SourceLineCap

    cap = SourceLineCap(tic=1.0e6, tic_share_max=0.25)
    stack, _mocks = _patched()
    with stack:
        stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.judging_loop._source_line_cap",
                new_callable=AsyncMock,
                return_value=cap,
            )
        )
        gate = stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.judging_loop.measure_mass_gate",
                wraps=judging_loop.measure_mass_gate,
            )
        )
        window = stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.pipeline.record_sample_window",
                wraps=pipeline.record_sample_window,
            )
        )
        await fold_sample_peaks_without_run("si-1")

    assert gate.call_args.kwargs["source_line_cap"] is cap
    # The calibrated window reads the source's lines by the same cap.
    assert window.call_args.args[2] is cap


@pytest.mark.asyncio
async def test_the_folds_second_channel_cap_is_told_what_the_lists_name():
    """As a run's is: the neutrals the lists Stage A read name reach the
    second-channel cap, which reads them as a reading's corroboration
    (``judging_loop.Judging.cap``), with the channels the run opened."""
    from mascope_backend.api.new.peak_assignments import judging_loop
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )

    listed = frozenset({"C6H12O6"})
    stack, mocks = _patched()
    mocks["stage_a"].return_value = (
        [_stage_a_row("si-1", fold_run_id("si-1"))],
        None,
        SampleMassAccuracy(),
        NO_ENVELOPE_FIT,
        listed,
        pd.DataFrame(),
        None,
        pd.DataFrame(),
    )
    with stack:
        cap = stack.enter_context(
            patch(
                "mascope_backend.api.new.peak_assignments.judging_loop.cap_second_channel",
                wraps=judging_loop.cap_second_channel,
            )
        )
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    assert cap.call_args.kwargs["listed_formulas"] == listed
    assert "opened_channels" in cap.call_args.kwargs


@pytest.mark.asyncio
async def test_the_fold_reads_a_fragment_as_the_source_s_as_a_run_does():
    """The fold settles its readings as a run's rounds do
    (``judging_loop.Judging.judge``), the fragment claim among them: a list's
    reading of a fragment of a committed parent is folded as the source's
    ion."""
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )
    from mascope_tools.composition.reagents import FragmentIon, FragmentLadder

    ladder = FragmentLadder(
        parent="C6H12O6",
        label="a stated parent",
        fragments=(FragmentIon("C3H7O3", 1, "[C3H7O3]+", literature_ratio=1.0),),
        references=("nist",),
    )
    parent = _stage_a_row("si-1", fold_run_id("si-1")) | {
        "ionization_mechanism_id": "m-h"
    }
    fragment = _stage_a_row("si-1", fold_run_id("si-1")) | {
        "peak_assignment_id": "b" * 32,
        "sample_peak_id": "p2",
        "sample_peak_mz": 91.0390,
        "sample_peak_intensity": 3000.0,
        "assigned_formula": "C3H6O3",
        "ion_formula": "C3H7O3+",
        "ionization_mechanism_id": "m-h",
    }
    stack, mocks = _patched()
    mocks["stage_a"].return_value = (
        [parent, fragment],
        None,
        SampleMassAccuracy(),
        NO_ENVELOPE_FIT,
        frozenset(),
        pd.DataFrame(),
        None,
        pd.DataFrame(),
    )
    mocks["peaks"].return_value = pd.DataFrame(
        {
            "sample_peak_id": ["p1", "p2"],
            "mz": [181.0707, 91.0390],
            "intensity": [5000.0, 3000.0],
        }
    )
    mocks["mechanisms"].return_value = (
        ["m-h"],
        [
            SimpleNamespace(
                ionization_mechanism_id="m-h",
                ionization_mechanism="[M+H]+",
                ionization_mechanism_polarity="+",
            )
        ],
    )
    with stack:
        stack.enter_context(
            patch(f"{_PIPE}.fragment_ladders_for", return_value=(ladder,))
        )
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    folded = {row.sample_peak_id: row for row in mocks["fold"].call_args.kwargs["rows"]}
    assert folded["p1"].assigned_formula == "C6H12O6"
    assert (folded["p2"].role, folded["p2"].assigned_formula) == ("reagent", None)
    assert folded["p2"].provenance["reagent"]["family"] == "fragment"


@pytest.mark.asyncio
async def test_from_stage_a_on_the_windows_leave_out_what_its_lists_name():
    # Decision MAS-1280: a neutral a reference list names is spared the
    # context windows' grade, as it is the caps on its composition. Stage A
    # reads the lists, so every stage after the propose grades its rows so;
    # a neutral only the target library names is graded in the windows. The
    # lists name a neutral through the reference ions Stage A left out of its
    # frame for reaching no peak too (MAS-1282), as a whole frame would.
    from mascope_backend.api.new.peak_assignments import pipeline
    from mascope_backend.api.new.peak_assignments.batch_fold import (
        fold_sample_peaks_without_run,
    )
    from mascope_tools.composition.formula_shape import graded_run

    seen = []
    score = pipeline.STAGE_FUNCTIONS[pipeline.Stage.SCORE]

    async def watched(ctx):
        seen.append(graded_run())
        await score(ctx)

    stack, mocks = _patched()
    with stack, patch.dict(pipeline.STAGE_FUNCTIONS, {pipeline.Stage.SCORE: watched}):
        *first, _scored, curve, _absent = mocks["stage_a"].return_value
        scored = pd.DataFrame(
            {
                "target_compound_formula": ["C6H4N2O5", "C6H12O6"],
                "reference_identities": [[{"name": "2,4-dinitrophenol"}], None],
            }
        )
        absent = pd.DataFrame(
            {
                "target_ion_id": ["ion-left-out"],
                "target_compound_formula": ["C7H10O4"],
                "reference_identities": [[{"name": "a listed acid"}]],
            }
        )
        mocks["stage_a"].return_value = (*first, scored, curve, absent)
        assert await fold_sample_peaks_without_run("si-1") == "batch-1"

    assert seen
    assert {graded.listed for graded in seen} == {frozenset({"C6H4N2O5", "C7H10O4"})}
    assert graded_run() is None
