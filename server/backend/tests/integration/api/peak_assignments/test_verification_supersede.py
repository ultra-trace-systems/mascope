"""
Integration tests for supersession on the verify endpoint.

`assignment_verification` is append-only, and every consumer used to re-derive
"the current verdict" as the latest by `verified_utc` within a stable identity.
The frontend did that; `recalibrate_instrument` did not, and fit its curve on
the whole history - so a user who changed their mind contributed one label to
*each* class, at an identical evidence value.

Recording a verdict now stamps `superseded_utc` on the one it replaces, in the
same transaction, and a partial unique index keeps exactly one live row per
identity. These tests cover both halves at the API level: that the history
survives with its score snapshot intact, and that the label pool sees only the
current verdict.

The fixture seeds a sample of its own rather than reusing `pa_test_data`,
because the recalibration endpoint resolves the instrument from the *filename*
(`get_instrument_type` splits on '_' and looks for 'orbi'/'tof'), and the
shared fixture's synthetic name resolves to neither.
"""

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, update

from mascope_backend.db import (
    AssignmentVerification,
    Dataset,
    PeakAssignment,
    PeakAssignmentRun,
    SampleBatch,
    SampleFile,
    SampleItem,
)
from mascope_backend.db.id import gen_id


@pytest.fixture
def feature_enabled(monkeypatch):
    """Force the peak assignment feature on - verify and recalibrate are gated."""
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")


@pytest_asyncio.fixture
async def supersede_data(async_session_factory, pa_test_data):
    """Seed a tof-resolvable sample with two assignments, and clean up after.

    Function-scoped and self-deleting: the recalibration endpoint gathers
    labels across every sample on the instrument, so a row left behind would
    show up in the counts of any later test that calls it. The names carry
    their own id because a dataset name is unique per workspace, case- and
    whitespace-insensitively - a fixed name would collide with the previous
    test's leftovers rather than the point being tested.

    :return: Dict with the sample and assignment ids the tests address.
    """
    now = datetime.now(timezone.utc)
    dataset_id = gen_id()
    sample_batch_id = gen_id()
    sample_file_id = gen_id()
    sample_item_id = gen_id()
    run_id = gen_id()
    m0_assignment_id = gen_id(32)
    other_assignment_id = gen_id(32)

    async with async_session_factory() as session:
        session.add(
            Dataset(
                dataset_id=dataset_id,
                workspace_id=pa_test_data["workspace_id"],
                dataset_name=f"Verdict Supersede Dataset {dataset_id}",
                dataset_utc_created=now,
            )
        )
        session.add(
            SampleBatch(
                sample_batch_id=sample_batch_id,
                dataset_id=dataset_id,
                sample_batch_name=f"Verdict Supersede Batch {sample_batch_id}",
                sample_batch_utc_created=now,
            )
        )
        session.add(
            SampleFile(
                sample_file_id=sample_file_id,
                # Leading segment before '_' carries the instrument: 'tof' here,
                # so these labels land in the tof pool and not the shared
                # fixture's (which resolves to no instrument at all).
                filename=f"tof-supersede_{sample_file_id}.zarr",
                instrument="tof-test",
                datetime=datetime(2026, 8, 1, 12, 0, 0),
                datetime_utc=now,
                length=60.0,
                range=[50.0, 500.0],
                polarity="+",
            )
        )
        session.add(
            SampleItem(
                sample_item_id=sample_item_id,
                sample_batch_id=sample_batch_id,
                sample_file_id=sample_file_id,
                sample_item_name=f"Verdict Supersede Sample {sample_item_id}",
                sample_item_type="sample",
                polarity="+",
                sample_item_utc_created=now,
            )
        )
        session.add(
            PeakAssignmentRun(
                peak_assignment_run_id=run_id,
                sample_item_id=sample_item_id,
                engine_version="0.1.0-test",
                status="completed",
                config={"run_untargeted": True},
                peak_assignment_run_utc_created=now - timedelta(hours=1),
                peak_assignment_run_utc_completed=now - timedelta(minutes=55),
            )
        )
        session.add(
            PeakAssignment(
                peak_assignment_id=m0_assignment_id,
                peak_assignment_run_id=run_id,
                sample_item_id=sample_item_id,
                sample_peak_id="sp-1",
                sample_peak_mz=181.0707,
                sample_peak_intensity=5000.0,
                role="M0",
                assigned_formula="C6H12O6",
                ion_formula="C6H13O6+",
                isotope_label="M0",
                source="database",
                fit_score=0.95,
                mz_error_ppm=1.2,
                abundance_error=0.05,
                tier="assigned",
                # `evidence` is what the fit uses as the score, and the
                # recalibration query skips rows without one.
                provenance={"evidence": 0.87, "p_correct": 0.93},
            )
        )
        session.add(
            PeakAssignment(
                peak_assignment_id=other_assignment_id,
                peak_assignment_run_id=run_id,
                sample_item_id=sample_item_id,
                sample_peak_id="sp-2",
                sample_peak_mz=250.1234,
                sample_peak_intensity=900.0,
                role="M0",
                assigned_formula="C10H16O",
                ion_formula="C10H17O+",
                isotope_label="M0",
                source="database",
                fit_score=0.80,
                mz_error_ppm=2.0,
                abundance_error=0.09,
                tier="assigned",
                provenance={"evidence": 0.55, "p_correct": 0.61},
            )
        )
        await session.commit()

    yield {
        "sample_item_id": sample_item_id,
        "run_id": run_id,
        "m0_assignment_id": m0_assignment_id,
        "other_assignment_id": other_assignment_id,
    }

    # Torn down innermost-first: the whole chain goes, not just the verdicts,
    # so a later test in this module seeds into a workspace holding none of it.
    async with async_session_factory() as session:
        await session.execute(
            delete(AssignmentVerification).where(
                AssignmentVerification.sample_item_id == sample_item_id
            )
        )
        await session.execute(
            delete(PeakAssignment).where(
                PeakAssignment.sample_item_id == sample_item_id
            )
        )
        await session.execute(
            delete(PeakAssignmentRun).where(
                PeakAssignmentRun.peak_assignment_run_id == run_id
            )
        )
        await session.execute(
            delete(SampleItem).where(SampleItem.sample_item_id == sample_item_id)
        )
        await session.execute(
            delete(SampleBatch).where(SampleBatch.sample_batch_id == sample_batch_id)
        )
        await session.execute(delete(Dataset).where(Dataset.dataset_id == dataset_id))
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id == sample_file_id)
        )
        await session.commit()


#: The structure a confirmation on structure evidence has to name.
_GLUCOSE_INCHIKEY = "WQZGKKKJIJFFOK-GASJEMHNSA-N"

#: What an MS/MS or orthogonal confirmation says it showed, by default.
_DETAIL = {"msms": "fragments", "orthogonal": "separation"}


async def _verify(client, sample_item_id, assignment_id, verdict, evidence_level):
    """POST one verdict and return the parsed response body.

    A confirmation on a reference standard, MS/MS or orthogonal evidence names
    a structure, and an MS/MS or orthogonal one says what it showed (fragments,
    a separation), as the API requires.
    """
    body = {
        "peak_assignment_id": assignment_id,
        "verdict": verdict,
        "evidence_level": evidence_level,
    }
    if verdict == "confirmed" and evidence_level in (
        "reference_standard",
        "msms",
        "orthogonal",
    ):
        body["claimed_inchikey"] = _GLUCOSE_INCHIKEY
    if verdict == "confirmed" and evidence_level in _DETAIL:
        body["evidence_detail"] = _DETAIL[evidence_level]
    response = await client.post(
        f"/api/peak-assignments/sample/{sample_item_id}/verify", json=body
    )
    # 201: a verdict that supersedes another is still a new record, not an edit
    # of the one it replaces - which is the whole point of keeping both.
    assert response.status_code == 201, response.text
    return response.json()


async def _verifications(client, sample_item_id):
    """GET the verdict history for a sample, newest first."""
    response = await client.get(
        f"/api/peak-assignments/sample/{sample_item_id}/verifications"
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _set_curve(session_factory, run_id, curve):
    """Record ``curve`` as the run's confidence calibration."""
    async with session_factory() as session:
        await session.execute(
            update(PeakAssignmentRun)
            .where(PeakAssignmentRun.peak_assignment_run_id == run_id)
            .values(confidence_calibration=curve)
        )
        await session.commit()


async def _stored_p_correct(async_session_factory, sample_item_id):
    """The ``p_correct`` column of the sample's verdicts, as stored."""
    async with async_session_factory() as session:
        return (
            await session.scalars(
                select(AssignmentVerification.p_correct).where(
                    AssignmentVerification.sample_item_id == sample_item_id
                )
            )
        ).all()


# --- Supersession ----------------------------------------------------------


@pytest.mark.asyncio
async def test_first_verdict_is_live(editor_client, supersede_data, feature_enabled):
    """A verdict on an identity nobody has judged is current on arrival."""
    body = await _verify(
        editor_client,
        supersede_data["sample_item_id"],
        supersede_data["m0_assignment_id"],
        "confirmed",
        "reference_standard",
    )
    assert body["data"][0]["superseded_utc"] is None


@pytest.mark.asyncio
async def test_changing_your_mind_supersedes_the_first_verdict(
    editor_client, supersede_data, feature_enabled
):
    """The replaced verdict is stamped and kept; only the new one is live.

    Both rows survive - this is the audit trail, not a correction that erases
    what was said - but exactly one of them answers "what is the verdict now".
    """
    sample_item_id = supersede_data["sample_item_id"]
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "confirmed",
        "reference_standard",
    )
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "rejected",
        "msms",
    )

    records = await _verifications(editor_client, sample_item_id)
    assert len(records) == 2
    live = [r for r in records if r["superseded_utc"] is None]
    assert len(live) == 1
    assert live[0]["verdict"] == "rejected"
    superseded = [r for r in records if r["superseded_utc"] is not None]
    assert superseded[0]["verdict"] == "confirmed"


@pytest.mark.asyncio
async def test_the_superseded_row_keeps_its_own_score_snapshot(
    editor_client, supersede_data, feature_enabled, async_session_factory
):
    """A retracted verdict keeps the score it was judged against.

    This is why the row is stamped rather than deleted: the pair it carries is
    still a valid observation about the model's calibration at that score, and
    the snapshot is not recoverable once the assignment is re-run.
    """
    sample_item_id = supersede_data["sample_item_id"]
    # A curve that serves its values, so the read shows the snapshot whole.
    await _set_curve(
        async_session_factory, supersede_data["run_id"], {"provisional": False}
    )
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "confirmed",
        "reference_standard",
    )
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "rejected",
        "msms",
    )

    records = await _verifications(editor_client, sample_item_id)
    superseded = next(r for r in records if r["superseded_utc"] is not None)
    assert superseded["evidence"] == 0.87
    assert superseded["p_correct"] == 0.93
    assert superseded["evidence_level"] == "reference_standard"


@pytest.mark.asyncio
async def test_a_third_verdict_supersedes_only_the_second(
    editor_client, supersede_data, feature_enabled
):
    """Supersession chains: each write stamps the live row, not the whole history.

    A row already superseded keeps the timestamp it was given, so the history
    reads as a chain of intervals rather than collapsing onto the latest write.
    """
    sample_item_id = supersede_data["sample_item_id"]
    for verdict in ("confirmed", "rejected", "unsure"):
        await _verify(
            editor_client,
            sample_item_id,
            supersede_data["m0_assignment_id"],
            verdict,
            "visual" if verdict != "confirmed" else "reference_standard",
        )

    records = await _verifications(editor_client, sample_item_id)
    assert len(records) == 3
    by_verdict = {r["verdict"]: r for r in records}
    assert by_verdict["unsure"]["superseded_utc"] is None
    # The first verdict was stamped when the second arrived, so its marker is
    # earlier than the second's - not equal to it.
    assert (
        by_verdict["confirmed"]["superseded_utc"]
        < by_verdict["rejected"]["superseded_utc"]
    )


@pytest.mark.asyncio
async def test_a_different_assignment_keeps_its_own_verdict(
    editor_client, supersede_data, feature_enabled
):
    """Supersession is per identity: judging one peak does not retract another.

    Both assignments here are M0 rows in the same sample with different
    formulas, so a supersede that matched on the sample alone would silently
    retract a verdict the user never revisited.
    """
    sample_item_id = supersede_data["sample_item_id"]
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "confirmed",
        "reference_standard",
    )
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["other_assignment_id"],
        "rejected",
        "msms",
    )

    records = await _verifications(editor_client, sample_item_id)
    assert len(records) == 2
    assert all(r["superseded_utc"] is None for r in records)


@pytest.mark.asyncio
async def test_only_one_live_row_survives_in_the_database(
    editor_client, supersede_data, feature_enabled, async_session_factory
):
    """The partial unique index holds, checked against the table rather than the API.

    The endpoint could satisfy every assertion above and still have left two
    live rows if the supersede UPDATE matched nothing - the index is what makes
    that unrepresentable, and this reads it directly.
    """
    sample_item_id = supersede_data["sample_item_id"]
    for verdict in ("confirmed", "rejected", "confirmed"):
        await _verify(
            editor_client,
            sample_item_id,
            supersede_data["m0_assignment_id"],
            verdict,
            "reference_standard" if verdict == "confirmed" else "msms",
        )

    async with async_session_factory() as session:
        live = (
            (
                await session.execute(
                    select(AssignmentVerification).where(
                        AssignmentVerification.sample_item_id == sample_item_id,
                        AssignmentVerification.superseded_utc.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(live) == 1
    assert live[0].verdict == "confirmed"


# --- The label pool --------------------------------------------------------


@pytest.mark.asyncio
async def test_a_flipped_verdict_contributes_one_label_not_two(
    editor_client, owner_client, supersede_data, feature_enabled
):
    """Recalibration counts the current verdict once, not the whole history.

    This is the defect the column exists for. Confirm-then-reject on one
    assignment used to add a positive *and* a negative at an identical evidence
    value: a contradictory pair that is noise to a Platt fit, drags held-out
    AUC toward 0.5, and counts toward the minimum-label gates meant to be the
    guardrail. The fit is far below those gates here, so it declines to
    recalibrate - but it reports the pool it gathered either way, which is what
    this asserts.
    """
    sample_item_id = supersede_data["sample_item_id"]
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "confirmed",
        "reference_standard",
    )
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "rejected",
        "msms",
    )

    response = await owner_client.post(
        "/api/peak-assignments/calibration/tof/recalibrate"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recalibrated"] is False
    assert body["n_pos"] == 0
    assert body["n_neg"] == 1


@pytest.mark.asyncio
async def test_unsure_still_never_reaches_the_pool(
    editor_client, owner_client, supersede_data, feature_enabled
):
    """'unsure' is not a label, superseded or not.

    A negative control for the filter above: the pool is empty here, so a
    supersede filter that accidentally admitted every row would show up as a
    non-zero count rather than passing quietly.
    """
    sample_item_id = supersede_data["sample_item_id"]
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "unsure",
        "visual",
    )

    response = await owner_client.post(
        "/api/peak-assignments/calibration/tof/recalibrate"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["n_pos"] == 0
    assert body["n_neg"] == 0


# --- Identification claims -------------------------------------------------
#
# A claim is a confirmation that names a structure
# (docs/dev/identification_claims.md section 5): it rides the same verdict, so
# it is superseded and pooled as one, and the level it states is fixed on it.


async def _verify_body(client, sample_item_id, **body):
    """POST a verdict body as given, without the helper's defaults."""
    return await client.post(
        f"/api/peak-assignments/sample/{sample_item_id}/verify", json=body
    )


@pytest.mark.asyncio
async def test_a_reference_standard_confirmation_without_a_structure_is_refused(
    editor_client, supersede_data, feature_enabled
):
    response = await _verify_body(
        editor_client,
        supersede_data["sample_item_id"],
        peak_assignment_id=supersede_data["m0_assignment_id"],
        verdict="confirmed",
        evidence_level="reference_standard",
    )
    assert response.status_code == 422, response.text
    assert "requires claimed_inchikey" in response.text
    assert await _verifications(editor_client, supersede_data["sample_item_id"]) == []


@pytest.mark.asyncio
async def test_a_level_one_claim_reads_back_with_its_structure(
    editor_client, supersede_data, feature_enabled
):
    """A standard on this instrument and an independent line: level 1, scoped
    to this sample by the verdict's key, with what it was stated from."""
    sample_item_id = supersede_data["sample_item_id"]
    response = await _verify_body(
        editor_client,
        sample_item_id,
        peak_assignment_id=supersede_data["m0_assignment_id"],
        verdict="confirmed",
        evidence_level="reference_standard",
        independent_line="separation",
        claimed_inchikey=_GLUCOSE_INCHIKEY,
        claimed_name="D-glucose",
    )
    assert response.status_code == 201, response.text
    (record,) = await _verifications(editor_client, sample_item_id)
    assert record["claimed_inchikey"] == _GLUCOSE_INCHIKEY
    assert record["claimed_name"] == "D-glucose"
    assert (record["level"], record["level_letter"]) == (1, None)
    assert record["context"]["level_mapping_version"] == 3
    claim = record["context"]["claim"]
    assert (claim["independent_line"], claim["lift"]) == ("separation", None)
    assert "a separation" in claim["evidence"]


@pytest.mark.asyncio
async def test_a_reference_standard_with_no_independent_line_reads_3c(
    editor_client, supersede_data, feature_enabled
):
    """A standard alone covers no evidence set of level 1 or 2 on peaky's
    level map (the claims' mapping, version 3): 3c, its lift the independent
    line."""
    response = await _verify_body(
        editor_client,
        supersede_data["sample_item_id"],
        peak_assignment_id=supersede_data["m0_assignment_id"],
        verdict="confirmed",
        evidence_level="reference_standard",
        claimed_inchikey=_GLUCOSE_INCHIKEY,
    )
    assert response.status_code == 201, response.text
    record = response.json()["data"][0]
    assert (record["level"], record["level_letter"]) == (3, "c")
    assert record["context"]["claim"]["lift"] == "an independent line"
    assert record["context"]["claim"]["independent_line"] is None


@pytest.mark.asyncio
async def test_a_lone_loss_claim_reads_3b_and_names_its_class_alone(
    editor_client, supersede_data, feature_enabled
):
    response = await _verify_body(
        editor_client,
        supersede_data["sample_item_id"],
        peak_assignment_id=supersede_data["m0_assignment_id"],
        verdict="confirmed",
        evidence_level="msms",
        evidence_detail="loss",
        claimed_name="a carboxylic acid",
    )
    assert response.status_code == 201, response.text
    record = response.json()["data"][0]
    assert (record["level"], record["level_letter"]) == (3, "b")
    assert (record["claimed_inchikey"], record["claimed_name"]) == (
        None,
        "a carboxylic acid",
    )
    assert record["context"]["claim"]["evidence_detail"] == "loss"


@pytest.mark.parametrize("detail", ["library", "fragments"])
@pytest.mark.asyncio
async def test_a_level_two_claim_naming_no_structure_is_still_refused(
    editor_client, supersede_data, feature_enabled, detail
):
    response = await _verify_body(
        editor_client,
        supersede_data["sample_item_id"],
        peak_assignment_id=supersede_data["m0_assignment_id"],
        verdict="confirmed",
        evidence_level="msms",
        evidence_detail=detail,
        claimed_name="D-glucose",
    )
    assert response.status_code == 422, response.text
    assert "requires claimed_inchikey" in response.text
    assert await _verifications(editor_client, supersede_data["sample_item_id"]) == []


@pytest.mark.parametrize(
    ("evidence_level", "detail", "level", "letter"),
    [
        ("pattern", None, 4, "c"),
        ("pattern", "split_open", 4, "c"),
        ("pattern", "split_pinned", 4, "a"),
        ("visual", None, None, None),
    ],
    ids=["pattern, split unsaid", "split open", "split pinned", "visual"],
)
@pytest.mark.asyncio
async def test_a_confirmation_naming_no_structure_states_the_formulas_level(
    editor_client,
    supersede_data,
    feature_enabled,
    evidence_level,
    detail,
    level,
    letter,
):
    """4a or 4c on a pattern, as the person says the split is pinned or not; a
    visual confirmation states none of its own, and the row reads the
    engine's level."""
    body = {
        "peak_assignment_id": supersede_data["m0_assignment_id"],
        "verdict": "confirmed",
        "evidence_level": evidence_level,
    }
    if detail:
        body["evidence_detail"] = detail
    response = await _verify_body(
        editor_client, supersede_data["sample_item_id"], **body
    )
    assert response.status_code == 201, response.text
    record = response.json()["data"][0]
    assert (record["level"], record["level_letter"]) == (level, letter)
    assert record["claimed_inchikey"] is None
    assert ("claim" in record["context"]) is (level is not None)


@pytest.mark.asyncio
async def test_a_rejection_on_a_standard_records_the_claim_it_refutes(
    editor_client, supersede_data, feature_enabled
):
    """A standard that disagrees refutes the structure: the rejection names the
    claim it took back, and states no level, so the row reads the engine's."""
    sample_item_id = supersede_data["sample_item_id"]
    claimed = await _verify_body(
        editor_client,
        sample_item_id,
        peak_assignment_id=supersede_data["m0_assignment_id"],
        verdict="confirmed",
        evidence_level="reference_standard",
        independent_line="msms",
        claimed_inchikey=_GLUCOSE_INCHIKEY,
        claimed_name="D-glucose",
    )
    claim = claimed.json()["data"][0]
    response = await _verify_body(
        editor_client,
        sample_item_id,
        peak_assignment_id=supersede_data["m0_assignment_id"],
        verdict="rejected",
        evidence_level="reference_standard",
        note="the standard elutes elsewhere",
    )
    assert response.status_code == 201, response.text
    live, history = await _verifications(editor_client, sample_item_id)
    assert live["verdict"] == "rejected"
    assert (live["level"], live["level_letter"]) == (None, None)
    assert live["context"]["refutes"] == {
        "assignment_verification_id": claim["assignment_verification_id"],
        "level": 1,
        "level_letter": None,
        "evidence_level": "reference_standard",
        "claimed_inchikey": _GLUCOSE_INCHIKEY,
        "claimed_name": "D-glucose",
        "verified_utc": live["context"]["refutes"]["verified_utc"],
    }
    assert history["assignment_verification_id"] == claim["assignment_verification_id"]
    assert history["superseded_utc"] is not None


@pytest.mark.parametrize(
    ("first", "evidence_level"),
    [
        (None, "reference_standard"),
        ("confirmed", "visual"),
        ("unsure", "reference_standard"),
    ],
    ids=["nothing live", "a visual rejection", "an unsure verdict live"],
)
@pytest.mark.asyncio
async def test_only_a_standard_rejecting_a_confirmation_records_a_refutation(
    editor_client, supersede_data, feature_enabled, first, evidence_level
):
    sample_item_id = supersede_data["sample_item_id"]
    if first:
        await _verify(
            editor_client,
            sample_item_id,
            supersede_data["m0_assignment_id"],
            first,
            "pattern" if first == "confirmed" else None,
        )
    body = await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "rejected",
        evidence_level,
    )
    assert "refutes" not in body["data"][0]["context"]


@pytest.mark.asyncio
async def test_a_later_verdict_supersedes_the_claim(
    editor_client, supersede_data, feature_enabled
):
    """The claim goes with the verdict that carried it: the live row names no
    structure and states no level, and the history keeps the claim."""
    sample_item_id = supersede_data["sample_item_id"]
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "confirmed",
        "msms",
    )
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "unsure",
        None,
    )
    live, claim = await _verifications(editor_client, sample_item_id)
    assert live["superseded_utc"] is None
    assert (live["claimed_inchikey"], live["level"]) == (None, None)
    assert claim["superseded_utc"] is not None
    assert (claim["claimed_inchikey"], claim["level"], claim["level_letter"]) == (
        _GLUCOSE_INCHIKEY,
        2,
        "b",
    )


_POOLED = {
    "no structure": {"evidence_level": "pattern"},
    "a claim": {"evidence_level": "pattern", "claimed_inchikey": _GLUCOSE_INCHIKEY},
    "a class claim": {
        "evidence_level": "msms",
        "evidence_detail": "loss",
        "claimed_name": "a carboxylic acid",
    },
    "a level-1 claim": {
        "evidence_level": "reference_standard",
        "independent_line": "instrument",
        "claimed_inchikey": _GLUCOSE_INCHIKEY,
    },
}


@pytest.mark.parametrize("claimed", list(_POOLED), ids=list(_POOLED))
@pytest.mark.asyncio
async def test_a_claim_counts_in_the_label_pool_as_its_verdict_does(
    editor_client, owner_client, supersede_data, feature_enabled, claimed
):
    """The pool selects on the verdict and the score snapshot and ignores the
    structure, the letter and what the evidence showed: a confirmation is one
    positive whatever level it states."""
    body = {
        "peak_assignment_id": supersede_data["m0_assignment_id"],
        "verdict": "confirmed",
        **_POOLED[claimed],
    }
    response = await _verify_body(
        editor_client, supersede_data["sample_item_id"], **body
    )
    assert response.status_code == 201, response.text

    response = await owner_client.post(
        "/api/peak-assignments/calibration/tof/recalibrate"
    )
    assert response.status_code == 200, response.text
    assert (response.json()["n_pos"], response.json()["n_neg"]) == (1, 0)


@pytest.mark.asyncio
async def test_a_refutation_counts_in_the_label_pool_as_the_rejection_it_is(
    editor_client, owner_client, supersede_data, feature_enabled
):
    """The pool reads the live verdict: the level-1 claim a standard refuted is
    history, and the refutation one negative, as any rejection is."""
    sample_item_id = supersede_data["sample_item_id"]
    for body in (
        {
            "verdict": "confirmed",
            "evidence_level": "reference_standard",
            "independent_line": "msms",
            "claimed_inchikey": _GLUCOSE_INCHIKEY,
        },
        {"verdict": "rejected", "evidence_level": "reference_standard"},
    ):
        response = await _verify_body(
            editor_client,
            sample_item_id,
            peak_assignment_id=supersede_data["m0_assignment_id"],
            **body,
        )
        assert response.status_code == 201, response.text
    response = await owner_client.post(
        "/api/peak-assignments/calibration/tof/recalibrate"
    )
    assert response.status_code == 200, response.text
    assert (response.json()["n_pos"], response.json()["n_neg"]) == (0, 1)


# --- What a read serves of the snapshot (MAS-1577) -------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "curve",
    [{"provisional": True}, None],
    ids=["provisional-curve", "no-curve"],
)
async def test_a_verdict_off_an_unserved_curve_serves_no_p_correct(
    editor_client, supersede_data, feature_enabled, async_session_factory, curve
):
    """The verdict's own answer and the sample's list serve no ``p_correct``
    while its run's curve is provisional, or the run recorded none; the score
    the verdict judged is served, and the stored column keeps the value."""
    sample_item_id = supersede_data["sample_item_id"]
    await _set_curve(async_session_factory, supersede_data["run_id"], curve)

    body = await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "rejected",
        "visual",
    )
    (listed,) = await _verifications(editor_client, sample_item_id)

    for record in (body["data"][0], listed):
        assert record["p_correct"] is None
        assert (record["fit_score"], record["evidence"]) == (0.95, 0.87)
    assert await _stored_p_correct(async_session_factory, sample_item_id) == [0.93]


@pytest.mark.asyncio
async def test_a_verdict_off_a_served_curve_serves_its_p_correct(
    editor_client, supersede_data, feature_enabled, async_session_factory
):
    """A curve that says ``provisional: false`` serves the snapshot as stored."""
    sample_item_id = supersede_data["sample_item_id"]
    await _set_curve(
        async_session_factory, supersede_data["run_id"], {"provisional": False}
    )

    body = await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "rejected",
        "visual",
    )
    (listed,) = await _verifications(editor_client, sample_item_id)

    assert body["data"][0]["p_correct"] == 0.93
    assert listed["p_correct"] == 0.93


@pytest.mark.asyncio
async def test_a_verdict_whose_run_is_gone_serves_no_p_correct(
    editor_client, supersede_data, feature_enabled, async_session_factory
):
    """Once the run row is deleted nothing says which curve the value was
    read off, so it is withheld, though the run served it when judged."""
    sample_item_id = supersede_data["sample_item_id"]
    await _set_curve(
        async_session_factory, supersede_data["run_id"], {"provisional": False}
    )
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "rejected",
        "visual",
    )
    async with async_session_factory() as session:
        await session.execute(
            delete(PeakAssignment).where(
                PeakAssignment.sample_item_id == sample_item_id
            )
        )
        await session.execute(
            delete(PeakAssignmentRun).where(
                PeakAssignmentRun.peak_assignment_run_id == supersede_data["run_id"]
            )
        )
        await session.commit()

    (listed,) = await _verifications(editor_client, sample_item_id)

    assert listed["peak_assignment_run_id"] == supersede_data["run_id"]
    assert listed["p_correct"] is None
    assert await _stored_p_correct(async_session_factory, sample_item_id) == [0.93]


@pytest.mark.asyncio
async def test_the_label_pool_reads_the_verdicts_whatever_a_read_serves(
    editor_client, owner_client, supersede_data, feature_enabled, async_session_factory
):
    """The pool reads the stored verdicts, not the reads: the same labels
    whether the run's curve serves its values or not."""
    sample_item_id = supersede_data["sample_item_id"]
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["m0_assignment_id"],
        "confirmed",
        "visual",
    )
    await _verify(
        editor_client,
        sample_item_id,
        supersede_data["other_assignment_id"],
        "rejected",
        "visual",
    )
    pools = []
    for curve in ({"provisional": True}, {"provisional": False}):
        await _set_curve(async_session_factory, supersede_data["run_id"], curve)
        response = await owner_client.post(
            "/api/peak-assignments/calibration/tof/recalibrate"
        )
        assert response.status_code == 200, response.text
        pools.append((response.json()["n_pos"], response.json()["n_neg"]))
    assert pools == [(1, 1), (1, 1)]
