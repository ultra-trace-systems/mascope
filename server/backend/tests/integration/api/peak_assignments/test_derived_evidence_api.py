"""A derived row's evidence measured on demand for the inspector.

One sample folded without a run, its glucose M0 assigned with its M+1 as an
isotopologue; the seeded scorer is stubbed with a canned pairing. What is
real: the derived row and its family resolved off the batch ledger, the
stored fit kept as the fit, and the response shape the inspector reads.
"""

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
import pytest_asyncio
from sqlalchemy import select

from mascope_backend.api.new.peak_assignments import derived_evidence
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    fold_sample_into_batch_peaks,
)
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.engine import evidence_for
from mascope_backend.api.new.peak_assignments.fold_view import (
    fold_assignment_id,
    fold_run_id,
)
from mascope_backend.api.new.peak_assignments.profiles import resolve_profile
from mascope_backend.db import (
    AssignmentVerification,
    BatchPeak,
    BatchPeakOccurrence,
    IonizationMechanism,
    PeakAssignment,
    PeakAssignmentRun,
    SampleBatch,
    SampleFile,
    SampleItem,
)
from mascope_backend.db.id import gen_id


pytestmark = pytest.mark.asyncio

M0_ID = gen_id(32)


def _rows(sample_item_id, formula="C6H12O6", ion_formula="C6H13O6+", fit=0.9):
    """Glucose at 181 with its M+1 at 182, and an unassigned 250; ``formula``
    and its ``ion_formula`` in glucose's place where a test names another, and
    the M0's ``fit``."""
    run_id = fold_run_id(sample_item_id)
    shared = dict(
        peak_assignment_run_id=run_id,
        sample_item_id=sample_item_id,
        sample_peak_tof=None,
        target_compound_id=None,
        target_ion_id=None,
        provenance=None,
        evidence=None,
        p_correct=None,
    )
    return [
        SimpleNamespace(
            peak_assignment_id=M0_ID,
            sample_peak_id="p1",
            sample_peak_mz=181.0707,
            sample_peak_intensity=9000.0,
            role="M0",
            assigned_formula=formula,
            ion_formula=ion_formula,
            ionization_mechanism_id="mech-h",
            source="database",
            tier="assigned",
            fit_score=fit,
            mz_error_ppm=0.4,
            owner_peak_assignment_id=None,
            **shared,
        ),
        SimpleNamespace(
            peak_assignment_id=gen_id(32),
            sample_peak_id="p2",
            sample_peak_mz=182.0741,
            sample_peak_intensity=700.0,
            role="iso_child",
            assigned_formula=formula,
            ion_formula=ion_formula,
            ionization_mechanism_id="mech-h",
            source="database",
            tier="assigned",
            fit_score=0.9,
            mz_error_ppm=1.1,
            owner_peak_assignment_id=M0_ID,
            **shared,
        ),
        SimpleNamespace(
            peak_assignment_id=gen_id(32),
            sample_peak_id="p3",
            sample_peak_mz=250.1,
            sample_peak_intensity=300.0,
            role="unassigned",
            assigned_formula=None,
            ion_formula=None,
            ionization_mechanism_id=None,
            source=None,
            tier="unassigned",
            fit_score=None,
            mz_error_ppm=None,
            owner_peak_assignment_id=None,
            **shared,
        ),
    ]


@pytest_asyncio.fixture
async def derived_sample(async_session_factory, pa_test_data):
    """A batch of its own with one sample folded without a run."""
    return await _fold(async_session_factory, pa_test_data)


async def _fold(async_session_factory, pa_test_data, **rows):
    """A batch of its own with one sample folded without a run, its rows
    :func:`_rows` with ``rows``."""
    now = datetime.now(timezone.utc)
    batch_id, sample_file_id, sample_item_id = gen_id(), gen_id(), gen_id()
    async with async_session_factory() as session:
        dataset_id = (
            await session.execute(
                select(SampleBatch.dataset_id).where(
                    SampleBatch.sample_batch_id == pa_test_data["sample_batch_id"]
                )
            )
        ).scalar_one()
        session.add(
            SampleBatch(
                sample_batch_id=batch_id,
                dataset_id=dataset_id,
                sample_batch_name=f"Evidence {batch_id}",
                sample_batch_utc_created=now,
            )
        )
        if await session.get(IonizationMechanism, "mech-h") is None:
            session.add(
                IonizationMechanism(
                    ionization_mechanism_id="mech-h",
                    ionization_mechanism_polarity="+",
                    ionization_mechanism="H+ (derived evidence test)",
                )
            )
        session.add(
            SampleFile(
                sample_file_id=sample_file_id,
                filename=f"orbi-evidence-{sample_file_id}.zarr",
                instrument="orbi-test",
                datetime=datetime(2026, 7, 4, 12, 0, 0),
                datetime_utc=now,
                length=60.0,
                range=[50.0, 500.0],
                polarity="+",
            )
        )
        session.add(
            SampleItem(
                sample_item_id=sample_item_id,
                sample_batch_id=batch_id,
                sample_file_id=sample_file_id,
                sample_item_name="Evidence S1",
                sample_item_type="sample",
                polarity="+",
                sample_item_utc_created=now,
            )
        )
        await session.commit()
    assert (
        await fold_sample_into_batch_peaks(
            sample_item_id, rows=_rows(sample_item_id, **rows), persisted=False
        )
        == batch_id
    )
    async with async_session_factory() as session:
        anchors = (
            (
                await session.execute(
                    select(BatchPeak).where(BatchPeak.sample_batch_id == batch_id)
                )
            )
            .scalars()
            .all()
        )
    by_mz = {round(anchor.mz): anchor.batch_peak_id for anchor in anchors}
    return {"sample_item_id": sample_item_id, "anchors": by_mz}


@pytest.fixture
def stubbed_scorer(monkeypatch):
    """The seeded scorer answering with glucose's envelope paired to the 181
    and the 182, and an M+2 nothing paired to."""
    calls = []

    async def match_params(sample_item_id):
        return SimpleNamespace(isotope_abundance_threshold=0.01)

    async def seeded(sample, seeds, params):
        calls.append(set(seeds))
        ion_by_seed = {("C6H12O6", "mech-h"): "ion-glc"}
        fit_by_ion = {"ion-glc": 0.85}
        scored = pd.DataFrame(
            [
                {
                    "target_ion_id": "ion-glc",
                    "mz": 181.0707,
                    "target_isotope_formula": "C6H13O6+",
                    "relative_abundance": 1.0,
                    "sample_peak_id": "p1",
                    "match_mz_error": 0.4,
                    "match_abundance_error": 0.02,
                    "target_ion_formula": "C6H13O6+",
                },
                {
                    "target_ion_id": "ion-glc",
                    "mz": 182.0741,
                    "target_isotope_formula": "C5[13C]H13O6+",
                    "relative_abundance": 0.066,
                    "sample_peak_id": "p2",
                    "match_mz_error": 1.1,
                    "match_abundance_error": -0.05,
                    "target_ion_formula": "C6H13O6+",
                },
                {
                    "target_ion_id": "ion-glc",
                    "mz": 183.0775,
                    "target_isotope_formula": "C4[13C]2H13O6+",
                    "relative_abundance": 0.004,
                    "sample_peak_id": None,
                    "match_mz_error": None,
                    "match_abundance_error": None,
                    "target_ion_formula": "C6H13O6+",
                },
            ]
        )
        return ion_by_seed, fit_by_ion, {}, scored

    monkeypatch.setattr(derived_evidence, "default_match_params", match_params)
    monkeypatch.setattr(derived_evidence, "score_seeds", seeded)
    return calls


@pytest.fixture
def stubbed_scorer_missing_main(monkeypatch):
    """The seeded scorer with the envelope paired everywhere but at the main
    peak: the M0 prediction found no peak, the M+1 paired to the 182."""

    async def match_params(sample_item_id):
        return SimpleNamespace(isotope_abundance_threshold=0.01)

    async def seeded(sample, seeds, params):
        scored = pd.DataFrame(
            [
                {
                    "target_ion_id": "ion-glc",
                    "mz": 181.0707,
                    "target_isotope_formula": "C6H13O6+",
                    "relative_abundance": 1.0,
                    "sample_peak_id": None,
                    "match_mz_error": None,
                    "match_abundance_error": None,
                    "target_ion_formula": "C6H13O6+",
                },
                {
                    "target_ion_id": "ion-glc",
                    "mz": 182.0741,
                    "target_isotope_formula": "C5[13C]H13O6+",
                    "relative_abundance": 0.066,
                    "sample_peak_id": "p2",
                    "match_mz_error": 1.1,
                    "match_abundance_error": -0.05,
                    "target_ion_formula": "C6H13O6+",
                },
            ]
        )
        return {("C6H12O6", "mech-h"): "ion-glc"}, {"ion-glc": 0.85}, {}, scored

    monkeypatch.setattr(derived_evidence, "default_match_params", match_params)
    monkeypatch.setattr(derived_evidence, "score_seeds", seeded)


def _url(sample_item_id, assignment_id):
    return f"/api/peak-assignments/sample/{sample_item_id}/assignment/{assignment_id}/evidence"


async def test_the_m0_is_measured_and_its_family_reported_with_the_stored_fit(
    guest_client, derived_sample, stubbed_scorer
):
    sample_item_id = derived_sample["sample_item_id"]
    m0_id = fold_assignment_id(derived_sample["anchors"][181])

    response = await guest_client.get(_url(sample_item_id, m0_id))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["results"] == 1
    entry = body["data"][0]
    assert entry["peak_assignment_id"] == m0_id
    assert entry["sample_peak_id"] == "p1"
    assert entry["assigned_formula"] == "C6H12O6"
    assert entry["ionization_mechanism_id"] == "mech-h"
    assert entry["blocked_reason"] is None
    # The stored fit stays the fit the tier was read off; the measurement's
    # own fit is reported beside it.
    assert entry["fit_score"] == pytest.approx(0.9, abs=1e-6)
    assert entry["measured_fit_score"] == 0.85
    assert entry["evidence"] == pytest.approx(evidence_for(0.9, "C6H12O6"), abs=1e-6)
    assert 0 < entry["plausibility"] <= 1
    assert entry["mz_error_ppm"] == 0.4
    assert entry["abundance_error"] == 0.02
    assert [iso["isotope_label"] for iso in entry["isotopologues"]] == [
        "M0",
        "M+1",
        "M+2",
    ]
    assert entry["isotopologues"][1]["sample_peak_id"] == "p2"
    assert entry["isotopologues"][1]["mz_error_ppm"] == 1.1
    assert entry["isotopologues"][1]["isotope_formula"] == "C5[13C]H13O6+"
    assert entry["isotopologues"][2]["sample_peak_id"] is None
    assert stubbed_scorer == [{("C6H12O6", "mech-h")}]


async def test_an_isotopologue_is_measured_through_its_m0(
    guest_client, derived_sample, stubbed_scorer
):
    sample_item_id = derived_sample["sample_item_id"]
    child_id = fold_assignment_id(derived_sample["anchors"][182])
    m0_id = fold_assignment_id(derived_sample["anchors"][181])

    response = await guest_client.get(_url(sample_item_id, child_id))

    assert response.status_code == 200, response.text
    entry = response.json()["data"][0]
    # The entry is the family's, keyed by the M0; the child reads its own
    # numbers off the isotopologue that paired to its peak.
    assert entry["peak_assignment_id"] == m0_id
    assert entry["sample_peak_id"] == "p1"
    assert entry["isotopologues"][1]["sample_peak_id"] == "p2"


async def test_a_main_peak_nothing_paired_with_is_a_note_not_a_blocked_measurement(
    guest_client, derived_sample, stubbed_scorer_missing_main
):
    sample_item_id = derived_sample["sample_item_id"]
    m0_id = fold_assignment_id(derived_sample["anchors"][181])

    response = await guest_client.get(_url(sample_item_id, m0_id))

    assert response.status_code == 200, response.text
    entry = response.json()["data"][0]
    # Measured: the pattern was scored, and the other member keeps its numbers.
    assert entry["blocked_reason"] is None
    assert entry["measured_fit_score"] == 0.85
    assert entry["isotopologues"][1]["sample_peak_id"] == "p2"
    # The main peak's own errors are absent, and the note says why - naming the
    # nearest prediction and where it went.
    assert entry["mz_error_ppm"] is None
    assert entry["abundance_error"] is None
    assert entry["main_peak_note"].startswith("the family's main peak at m/z 181.07")
    assert "M0 predicted at m/z 181.0707" in entry["main_peak_note"]
    assert entry["main_peak_note"].endswith("paired with no peak")


async def test_an_unassigned_derived_row_says_there_is_nothing_to_measure(
    guest_client, derived_sample, stubbed_scorer
):
    sample_item_id = derived_sample["sample_item_id"]
    bare_id = fold_assignment_id(derived_sample["anchors"][250])

    response = await guest_client.get(_url(sample_item_id, bare_id))

    assert response.status_code == 200, response.text
    entry = response.json()["data"][0]
    assert entry["assigned_formula"] is None
    assert "no formula" in entry["blocked_reason"]
    assert entry["isotopologues"] == []
    assert stubbed_scorer == []


async def test_a_runs_own_row_and_an_unknown_derived_row(
    guest_client, derived_sample, stubbed_scorer
):
    sample_item_id = derived_sample["sample_item_id"]

    own = await guest_client.get(_url(sample_item_id, "some-run-row"))
    assert own.status_code == 200, own.text
    assert own.json()["results"] == 0
    assert own.json()["data"] == []

    missing = await guest_client.get(_url(sample_item_id, fold_assignment_id("nope")))
    assert missing.status_code == 404
    assert stubbed_scorer == []


# -- Graded as the run the member was folded from (MAS-1313).

#: Out of ambient air's DBE/C window: 0.42 in an ambient-air run, 1.0 outside.
OUT_OF_WINDOW = "C10H4O2"


def ambient_air_config():
    """An in-app run's stored config under ambient air, from the formula-shape
    table on: its resolved profile and the table's version in its tiering."""
    resolved = resolve_profile(
        PeakAssignmentConfig(context="ambient-air"),
        ["[M+NO3]-", "[M-H]-"],
        instrument_type="tof",
        polarity="-",
    )
    return {
        "resolved_profile": json.loads(json.dumps(resolved.snapshot())),
        "tiering": {"version": 23, "formula_shape_version": 1},
    }


async def _link_to_run(async_session_factory, derived, *, provenance=None):
    """Give the 181's member a run row of an ambient-air run behind it, as a
    member folded from a run has (``BatchPeakOccurrence.peak_assignment_id``)."""
    now = datetime.now(timezone.utc)
    run_id, row_id = gen_id(), gen_id(32)
    async with async_session_factory() as session:
        session.add(
            PeakAssignmentRun(
                peak_assignment_run_id=run_id,
                sample_item_id=derived["sample_item_id"],
                engine_version="0.1.0-test",
                status="completed",
                config=ambient_air_config(),
                peak_assignment_run_utc_created=now,
                peak_assignment_run_utc_completed=now,
            )
        )
        session.add(
            PeakAssignment(
                peak_assignment_id=row_id,
                peak_assignment_run_id=run_id,
                sample_item_id=derived["sample_item_id"],
                sample_peak_id="p1",
                sample_peak_mz=181.0707,
                sample_peak_intensity=9000.0,
                role="M0",
                assigned_formula=OUT_OF_WINDOW,
                ion_formula="C10H5O2+",
                ionization_mechanism_id="mech-h",
                isotope_label="M0",
                source="database",
                fit_score=0.9,
                tier="assigned",
                provenance=provenance,
            )
        )
        await session.flush()
        member = (
            await session.execute(
                select(BatchPeakOccurrence).where(
                    BatchPeakOccurrence.batch_peak_id == derived["anchors"][181],
                    BatchPeakOccurrence.sample_item_id == derived["sample_item_id"],
                )
            )
        ).scalar_one()
        member.peak_assignment_id = row_id
        await session.commit()


@pytest.mark.parametrize(
    ("linked", "provenance", "plausibility", "unknown"),
    [
        # Nothing stored for the formula: graded again in the windows, and a
        # list's name for it is not known (MAS-1792).
        (True, None, 0.4244, True),
        # The run stored the reading it weighed: read as stored.
        (True, {"plausibility": 0.9}, 0.9, False),
        # A hand edit's reading is a person's, graded in no context.
        (True, {"plausibility": 1.0, "manual": {"action": "set"}}, 0.4244, True),
        # The run's row says a list named the neutral: the run spared it.
        (True, {"reference_identities": [{"name": "a listed compound"}]}, 1.0, False),
        # No run row behind the member: nothing recorded a context.
        (False, None, 1.0, False),
    ],
    ids=[
        "its run's windows",
        "as stored",
        "a hand edit",
        "a listed neutral",
        "no run behind it",
    ],
)
async def test_a_derived_row_reads_the_plausibility_its_run_graded_it_at(
    guest_client,
    async_session_factory,
    pa_test_data,
    stubbed_scorer,
    linked,
    provenance,
    plausibility,
    unknown,
):
    derived = await _fold(
        async_session_factory,
        pa_test_data,
        formula=OUT_OF_WINDOW,
        ion_formula="C10H5O2+",
    )
    if linked:
        await _link_to_run(async_session_factory, derived, provenance=provenance)

    response = await guest_client.get(
        _url(derived["sample_item_id"], fold_assignment_id(derived["anchors"][181]))
    )

    assert response.status_code == 200, response.text
    entry = response.json()["data"][0]
    assert entry["assigned_formula"] == OUT_OF_WINDOW
    assert entry["plausibility"] == pytest.approx(plausibility, abs=1e-4)
    assert entry["evidence"] == pytest.approx(0.9 * plausibility, abs=2e-4)
    assert entry["listed_unknown"] is unknown


@pytest.fixture
def assignment_enabled(monkeypatch):
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")


@pytest.mark.parametrize(
    ("linked", "provenance", "plausibility"),
    [(True, None, 0.4244), (True, {"plausibility": 0.9}, 0.9), (False, None, 1.0)],
    ids=["its run's windows", "as stored", "no run behind it"],
)
async def test_a_verdict_on_a_derived_row_snapshots_the_evidence_its_run_weighed(
    editor_client,
    async_session_factory,
    pa_test_data,
    assignment_enabled,
    linked,
    provenance,
    plausibility,
):
    # The verdict's evidence is the score the confidence calibration pairs
    # with it: the run's, graded in the run's windows.
    derived = await _fold(
        async_session_factory,
        pa_test_data,
        formula=OUT_OF_WINDOW,
        ion_formula="C10H5O2+",
    )
    if linked:
        await _link_to_run(async_session_factory, derived, provenance=provenance)
    sample_item_id = derived["sample_item_id"]

    response = await editor_client.post(
        f"/api/peak-assignments/sample/{sample_item_id}/verify",
        json={
            "peak_assignment_id": fold_assignment_id(derived["anchors"][181]),
            "verdict": "rejected",
        },
    )

    assert response.status_code == 201, response.text
    async with async_session_factory() as session:
        evidence = await session.scalar(
            select(AssignmentVerification.evidence).where(
                AssignmentVerification.sample_item_id == sample_item_id
            )
        )
    assert evidence == pytest.approx(0.9 * plausibility, abs=2e-4)


async def test_a_derived_row_with_no_stored_fit_weighs_the_measured_one_so_too(
    guest_client, async_session_factory, pa_test_data, monkeypatch
):
    # A member stored without a fit takes the measurement's, and its evidence
    # is graded in the run's windows as the stored fit's would be.
    async def match_params(sample_item_id):
        return SimpleNamespace(isotope_abundance_threshold=0.01)

    async def seeded(sample, seeds, params):
        scored = pd.DataFrame(
            [
                {
                    "target_ion_id": "ion-x",
                    "mz": 181.0707,
                    "target_isotope_formula": "C10H5O2+",
                    "relative_abundance": 1.0,
                    "sample_peak_id": "p1",
                    "match_mz_error": 0.4,
                    "match_abundance_error": 0.02,
                    "target_ion_formula": "C10H5O2+",
                }
            ]
        )
        return {(OUT_OF_WINDOW, "mech-h"): "ion-x"}, {"ion-x": 0.85}, {}, scored

    monkeypatch.setattr(derived_evidence, "default_match_params", match_params)
    monkeypatch.setattr(derived_evidence, "score_seeds", seeded)
    derived = await _fold(
        async_session_factory,
        pa_test_data,
        formula=OUT_OF_WINDOW,
        ion_formula="C10H5O2+",
        fit=None,
    )
    await _link_to_run(async_session_factory, derived)

    response = await guest_client.get(
        _url(derived["sample_item_id"], fold_assignment_id(derived["anchors"][181]))
    )

    assert response.status_code == 200, response.text
    entry = response.json()["data"][0]
    assert entry["fit_score"] == 0.85
    assert entry["evidence"] == pytest.approx(0.85 * 0.4244, abs=2e-4)
