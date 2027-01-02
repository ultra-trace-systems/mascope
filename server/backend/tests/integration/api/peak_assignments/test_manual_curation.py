"""
Integration tests for manual curation of an assignment (the PATCH write path).

Two actions share one endpoint: promoting one of a row's stored runner-ups, and
committing a composition the caller names (the re-search case). Both edit the
row in place and mark it as human-made.

Every test here MUTATES assignment rows, so none of them may touch the
session-scoped ``pa_test_data`` ledger: ``curated_run`` seeds a run of its own
per test and deletes it afterwards.
"""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from mascope_backend.api.new.peak_assignments import curation, sample_inputs
from mascope_backend.api.new.peak_assignments.config import MAX_ALTERNATIVES_CEILING
from mascope_backend.api.new.peak_assignments.hand_claims import (
    _reads,
    claim_found_lines,
)
from mascope_backend.api.new.peak_assignments.hand_undo import (
    MAX_UNDONE,
    archived_lines,
)
from mascope_backend.api.new.peak_assignments.relevel import relevel_run
from mascope_backend.api.new.peak_assignments.row_archive import (
    MAX_UNDO_DEPTH,
    engine_verdict,
)
from mascope_backend.api.new.peak_assignments.tiering import (
    DETECT_DEFAULT,
    LineGate,
    predicted_envelope,
)
from mascope_backend.db import (
    AssignmentVerification,
    IonizationMechanism,
    PeakAssignment,
    PeakAssignmentRun,
    TargetCompound,
    TargetIon,
)
from mascope_backend.db.id import gen_id
from mascope_match.compute.axis import current_mz_shift
from mascope_tools.composition.custom_elements import label_purity


@pytest.fixture
def feature_disabled(monkeypatch):
    """Force the peak assignment feature off for the test."""
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "0")


@pytest.fixture(autouse=True)
def feature_enabled(monkeypatch):
    """Curation is a gated write, so every test here opts the environment in.

    Autouse rather than requested per test: the flag-off case overrides it, and
    a test that forgot it would report the feature gate's 403 as the role
    gate's - the two are indistinguishable in a sanitized error body.
    """
    monkeypatch.setenv("MASCOPE_PEAK_ASSIGNMENT", "1")


#: The bands this run tiered with. Deliberately not the engine defaults
#: (0.8 / 0.5), so a tier recomputed under *the run's* bands is distinguishable
#: from one recomputed under the defaults.
RUN_BANDS = {"assigned": 0.9, "candidate": 0.4}

#: The runner-up promoted by most tests. Its fit sits between the two bands, so
#: promoting it must land 'candidate' - neither the winner's 'assigned' tier
#: inherited, nor 'assigned' under the default bands. The mechanism is filled in
#: per test from the fixture's own, since it is a foreign key.
ALTERNATIVE = {
    "assigned_formula": "C7H16O5",
    "ion_formula": "C7H17O5+",
    "isotope_label": "M0",
    "fit_score": 0.62,
    "mz_error_ppm": 4.2,
    "plausibility": 0.5,
    "source": "database",
}


def _alternative(mechanism_id: str, **overrides) -> dict:
    """The stock runner-up, under a real mechanism, with fields overridden."""
    return {**ALTERNATIVE, "ionization_mechanism_id": mechanism_id, **overrides}


#: The peaks ``curated_run`` seeds on the shared sample. Named once because the
#: teardown has to reach rows keyed on them rather than on the run.
PEAK_IDS = ("cur-1", "cur-2", "cur-3", "cur-4", "cur-5")


@pytest_asyncio.fixture
async def curated_run(async_session_factory, pa_test_data):
    """A completed run of its own, with an M0, its isotopologue, and a blank peak.

    Function-scoped and self-deleting: these tests rewrite the rows they touch,
    and the shared ``pa_test_data`` ledger is read by every other module in the
    session.
    """
    now = datetime.now(timezone.utc)
    run_id = gen_id()
    m0_id = gen_id(32)
    child_id = gen_id(32)
    blank_id = gen_id(32)
    mechanism_id = gen_id()

    async with async_session_factory() as session:
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=mechanism_id,
                ionization_mechanism_polarity="+",
                # Unique per test: the notation carries a unique constraint.
                ionization_mechanism=f"+H+ ({mechanism_id})",
            )
        )
        session.add(
            PeakAssignmentRun(
                peak_assignment_run_id=run_id,
                sample_item_id=pa_test_data["sample_item_id"],
                engine_version="0.1.0-test",
                status="completed",
                config={"run_untargeted": True},
                tier_bands=dict(RUN_BANDS),
                peak_assignment_run_utc_created=now - timedelta(minutes=10),
                peak_assignment_run_utc_completed=now - timedelta(minutes=9),
            )
        )
        session.add(
            PeakAssignment(
                peak_assignment_id=m0_id,
                peak_assignment_run_id=run_id,
                sample_item_id=pa_test_data["sample_item_id"],
                sample_peak_id="cur-1",
                sample_peak_mz=181.0707,
                sample_peak_intensity=5000.0,
                role="M0",
                assigned_formula="C6H12O6",
                ion_formula="C6H13O6+",
                ionization_mechanism_id=mechanism_id,
                isotope_label="M0",
                source="database",
                fit_score=0.95,
                mz_error_ppm=1.2,
                abundance_error=0.05,
                tier="assigned",
                # As if this run had been published by an outside engine that
                # tiered it lower than this server's bands do - the disagreement
                # `engine_tier` exists to record, on the row every curation test
                # here edits.
                engine_tier="candidate",
                # ...and stated its own identification level, which follows the
                # formula through a hand edit as the engine's tier does.
                engine_level="4b",
                alternatives=[_alternative(mechanism_id)],
                provenance={
                    "plausibility": 0.9,
                    "confidence": 0.8,
                    "evidence": 0.87,
                    "calibrated": True,
                    "p_correct": 0.93,
                    "calibration": {"provisional": True},
                    "corroboration": {"n_adducts": 2, "adducts": ["[M+H]+", "[M+Na]+"]},
                },
            )
        )
        session.add(
            PeakAssignment(
                peak_assignment_id=child_id,
                peak_assignment_run_id=run_id,
                sample_item_id=pa_test_data["sample_item_id"],
                sample_peak_id="cur-2",
                sample_peak_mz=182.0741,
                sample_peak_intensity=350.0,
                role="iso_child",
                assigned_formula="C6H12O6",
                ion_formula="C6H13O6+",
                ionization_mechanism_id=mechanism_id,
                isotope_label="M+1",
                source="database",
                fit_score=0.88,
                tier="assigned",
                engine_tier="below_assignability",
                engine_level="5a",
                owner_peak_assignment_id=m0_id,
                # An isotopologue carries provenance of its own, and no column
                # holds it - so a restore that only put the columns back would
                # lose it. `score_version` is the one key here that no archived
                # winner snapshot repeats, which makes it the tell.
                provenance={
                    "plausibility": 0.9,
                    "evidence": 0.79,
                    "score_version": "v2-test",
                },
            )
        )
        session.add(
            PeakAssignment(
                peak_assignment_id=blank_id,
                peak_assignment_run_id=run_id,
                sample_item_id=pa_test_data["sample_item_id"],
                sample_peak_id="cur-3",
                sample_peak_mz=250.5,
                sample_peak_intensity=42.0,
                role="unassigned",
                tier="unassigned",
            )
        )
        await session.commit()

    yield {
        "sample_item_id": pa_test_data["sample_item_id"],
        "run_id": run_id,
        "m0_id": m0_id,
        "child_id": child_id,
        "blank_id": blank_id,
        "mechanism_id": mechanism_id,
    }

    async with async_session_factory() as session:
        # A verdict does NOT belong to the run - its identity is the peak plus
        # the formula and adduct judged, precisely so it outlives a re-run - so
        # deleting the run leaves any verdict these tests recorded standing on
        # the shared sample. There it joins the instrument's calibration pool
        # and is fitted by whatever runs next, which is a failure two files
        # away with nothing to point at this one.
        await session.execute(
            delete(AssignmentVerification).where(
                AssignmentVerification.sample_item_id == pa_test_data["sample_item_id"],
                AssignmentVerification.sample_peak_id.in_(PEAK_IDS),
            )
        )
        # The run cascades to its assignments; the mechanism is independent.
        await session.execute(
            delete(PeakAssignmentRun).where(
                PeakAssignmentRun.peak_assignment_run_id == run_id
            )
        )
        await session.execute(
            delete(IonizationMechanism).where(
                IonizationMechanism.ionization_mechanism_id == mechanism_id
            )
        )
        await session.commit()


def _undone(row: PeakAssignment) -> dict:
    """The newest hand edit undone on a row."""
    return row.provenance["undone"]["edits"][-1]


def _url(data: dict, assignment_id: str) -> str:
    return (
        f"/api/peak-assignments/sample/{data['sample_item_id']}"
        f"/assignment/{assignment_id}"
    )


async def _row(async_session_factory, assignment_id: str) -> PeakAssignment:
    async with async_session_factory() as session:
        return (
            await session.execute(
                select(PeakAssignment).where(
                    PeakAssignment.peak_assignment_id == assignment_id
                )
            )
        ).scalar_one()


# ---------------------------------------------------------------------------
# promote_alternative
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_promoting_a_runner_up_swaps_it_with_the_winner(
    editor_client, curated_run, async_session_factory
):
    """The chosen candidate becomes the assignment; the winner it beat becomes
    the first close alternative, which is what makes the change undoable."""
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C7H16O5",
        },
    )

    assert response.status_code == 200
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C7H16O5"
    assert row.ion_formula == "C7H17O5+"
    assert row.fit_score == pytest.approx(0.62)
    assert row.mz_error_ppm == pytest.approx(4.2)
    assert row.source == "manual"
    assert row.alternatives[0]["assigned_formula"] == "C6H12O6"
    assert row.alternatives[0]["fit_score"] == pytest.approx(0.95)
    # The promoted entry left the list rather than being duplicated in it.
    assert [alt["assigned_formula"] for alt in row.alternatives] == ["C6H12O6"]


@pytest.mark.asyncio
async def test_the_tier_is_recomputed_under_the_runs_own_bands(
    editor_client, curated_run, async_session_factory
):
    """0.62 is 'candidate' under this run's 0.9/0.4 bands.

    Inheriting the winner's tier would leave it 'assigned', and re-tiering
    under the engine's default 0.8/0.5 bands would too - so this pins both the
    recompute and the fact that it reads the run's bands rather than defaults.
    """
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.tier == "candidate"


@pytest.mark.asyncio
async def test_the_calibrated_fields_do_not_survive_the_override(
    editor_client, curated_run, async_session_factory
):
    """P(correct) belongs to the arbitration that produced the OLD winner.

    Carried across it would read as a calibrated probability for a formula the
    calibration never scored - the fabricated number the whole calibration
    layer exists to refuse. It is archived with the winner it describes.
    """
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    row = await _row(async_session_factory, curated_run["m0_id"])
    for key in (
        "p_correct",
        "calibrated",
        "calibration",
        "corroboration",
        "confidence",
    ):
        assert key not in row.provenance
    archived = row.provenance["manual"]["previous"]["engine_judgement"]
    assert archived["p_correct"] == pytest.approx(0.93)
    assert archived["corroboration"]["n_adducts"] == 2


@pytest.mark.asyncio
async def test_the_promoted_formulas_known_identity_comes_with_it(
    editor_client, curated_run, async_session_factory
):
    """`reference_identities` is the one provenance key that DOES cross over.

    It is not a judgement about the winner that was displaced - it names the
    formula the row now holds, so dropping it would leave a known compound
    unnamed in the inspector for no reason.
    """
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, curated_run["m0_id"])
        row.alternatives = [
            _alternative(
                curated_run["mechanism_id"],
                reference_identities=[{"name": "Xylitol pentanoate", "source": "test"}],
            )
        ]
        await session.commit()

    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.provenance["reference_identities"][0]["name"] == "Xylitol pentanoate"


@pytest.mark.asyncio
async def test_undoing_an_override_brings_the_known_identity_back_too(
    editor_client, curated_run, async_session_factory
):
    """The same key, in the other direction - the one nothing else covers.

    The test above proves an ENGINE alternative's identities cross over, because
    the engine writes them at the top level of the entry. The displaced winner's
    snapshot is written here instead, and `reference_identities` is one of the
    keys buried inside `previous.engine_judgement` - which nothing reads. So an
    undo would put the formula back and silently strip the compound's name off a
    row that had carried it all along, with only a re-run to restore it. The
    snapshot repeats the key at the top level for exactly this.
    """
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, curated_run["m0_id"])
        row.provenance = {
            **row.provenance,
            "reference_identities": [{"name": "D-Glucose", "source": "test"}],
        }
        await session.commit()

    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    overridden = await _row(async_session_factory, curated_run["m0_id"])
    # While the override stands the row is nameless, and rightly so: the
    # promoted formula is a different compound and carries no identities.
    assert "reference_identities" not in overridden.provenance
    # They went with the winner they name, where the undo can find them.
    assert overridden.alternatives[0]["reference_identities"][0]["name"] == "D-Glucose"

    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C6H12O6",
        },
    )

    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C6H12O6"
    assert row.provenance["reference_identities"][0]["name"] == "D-Glucose"


@pytest.mark.asyncio
async def test_the_override_records_who_changed_it_and_from_what(
    editor_client, curated_run, async_session_factory
):
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    assert response.json()["data"][0]["source"] == "manual"
    row = await _row(async_session_factory, curated_run["m0_id"])
    manual = row.provenance["manual"]
    assert manual["action"] == "promote_alternative"
    assert manual["scored_by"] == "run_alternative"
    assert manual["previous_formula"] == "C6H12O6"
    assert manual["user_id"] is not None
    assert manual["at"]
    # Plausibility is a property of the formula, so it is computed here rather
    # than carried from the candidate's own claim about itself.
    assert row.provenance["plausibility"] is not None


@pytest.mark.asyncio
async def test_isotopologues_of_the_replaced_formula_are_demoted(
    editor_client, curated_run, async_session_factory
):
    """An isotopologue is the same compound as its M0 seen through one heavy atom.

    Once a person has rejected that compound, the isotopologue has nothing left to
    claim - and leaving it assigned would let one isotopologue family show two
    different formulas.
    """
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    body = response.json()
    assert body["results"] == 2
    assert body["data"][1]["peak_assignment_id"] == curated_run["child_id"]

    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.assigned_formula is None
    assert child.role == "unassigned"
    assert child.tier == "unassigned"
    assert child.owner_peak_assignment_id is None
    assert child.fit_score is None
    # Nothing is thrown away: what it used to be is recoverable from the row.
    assert child.alternatives[0]["assigned_formula"] == "C6H12O6"
    assert child.provenance["manual"]["previous_owner_formula"] == "C6H12O6"


@pytest.mark.asyncio
async def test_a_curated_row_states_the_level_a_hand_assignment_can(
    editor_client, curated_run, async_session_factory
):
    """No run enumerated the competitors of a formula a person chose, so the
    curated row reads 5a (MAS-1634), and an isotopologue it strips states no
    level any more."""
    async with async_session_factory() as session:
        child = await session.get(PeakAssignment, curated_run["child_id"])
        child.level = "4a"
        await session.commit()

    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert m0.level == "5a"
    assert m0.provenance["identification_level"]["evidence"].startswith(
        "5a: competitors not enumerated"
    )
    assert m0.provenance["identification_level"]["lift"].startswith(
        "its competitors enumerated"
    )
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.level is None


async def _levelled_again(async_session_factory, data: dict, row_id: str) -> dict:
    """The level record a re-level of the run gives one of its rows; nothing
    of it is stored."""
    async with async_session_factory() as session:
        await relevel_run(session, data["run_id"])
        row = await session.get(PeakAssignment, row_id)
        return dict(row.provenance["identification_level"])


@pytest.mark.asyncio
async def test_a_curated_row_of_a_tof_run_is_not_assessed(
    editor_client, curated_run, async_session_factory
):
    """A TOF sample alone is not assessed, and the run recorded its
    instrument's class: a person's row in it reads NA, as the run's own rows
    do and as a re-level of the run states it (MAS-1634)."""
    await _set_run(
        async_session_factory,
        curated_run["run_id"],
        config={
            "run_untargeted": True,
            "measurement_model": {"instrument_class": {"class": "tof", "r200": 9e3}},
        },
    )
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    assert response.status_code == 200, response.text

    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert m0.level == "NA"
    assert m0.provenance["identification_level"] == await _levelled_again(
        async_session_factory, curated_run, curated_run["m0_id"]
    )


@pytest.mark.asyncio
async def test_a_reagent_molecule_assigned_by_hand_reads_reagent(
    editor_client, curated_run, async_session_factory
):
    """The channel tells the reagent's own molecule from an analyte, and the
    edit reads its notation: urea on the urea cluster (MAS-1634)."""
    notation = "[M+CH4N2O+H]+"
    async with async_session_factory() as session:
        # The notations are unique, and another suite may have stored this one.
        mechanism_id = (
            await session.execute(
                select(IonizationMechanism.ionization_mechanism_id).where(
                    IonizationMechanism.ionization_mechanism == notation
                )
            )
        ).scalar_one_or_none() or curated_run["mechanism_id"]
        mechanism = await session.get(IonizationMechanism, mechanism_id)
        mechanism.ionization_mechanism = notation
        await session.commit()
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "CH4N2O",
            "ion_formula": "C2H9N4O2+",
            "ionization_mechanism_id": mechanism_id,
            "isotope_label": "M0",
            "fit_score": 0.9,
        },
    )
    assert response.status_code == 200, response.text

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.level == "reagent"
    assert row.provenance["identification_level"] == await _levelled_again(
        async_session_factory, curated_run, curated_run["blank_id"]
    )


@pytest.mark.asyncio
async def test_a_family_left_standing_shows_the_curated_rows_level(
    editor_client, curated_run, async_session_factory
):
    """A re-commit of the same compound keeps its isotopologues, which show the
    level of the row they are lines of: the hand row's now."""
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C6H12O6",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "fit_score": 0.91,
        },
    )
    assert response.status_code == 200

    m0 = await _row(async_session_factory, curated_run["m0_id"])
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.role == "iso_child"
    assert child.level == m0.level == "5a"
    assert (
        child.provenance["identification_level"]["inherited_from"]
        == (curated_run["m0_id"])
    )


@pytest.mark.asyncio
async def test_a_stale_index_is_refused_rather_than_committed(
    editor_client, curated_run, async_session_factory
):
    """The guard exists for the second curator: between reading the card and
    clicking it, position 0 may hold a different candidate entirely."""
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C9H20O2",
        },
    )

    assert response.status_code == 409
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C6H12O6"
    assert row.source == "database"


@pytest.mark.asyncio
async def test_an_index_past_the_end_is_a_verdict_on_the_request(
    editor_client, curated_run
):
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 7},
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_a_stored_candidate_that_names_no_formula_is_refused(
    editor_client, curated_run, async_session_factory
):
    """A candidate with no formula in it is not a choice anyone can commit.

    The shape is real: the database stage builds a runner-up out of a target
    row, and that row's compound formula can be absent, while an imported run's
    alternatives are whatever the publishing client sent. Promoted as they
    stand they would blank the row's assignment and demote its family - an
    assignment destroyed by a click labelled "use this" - and mark the wreckage
    'manual', so nothing about the ledger would say it was an accident.
    """
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, curated_run["m0_id"])
        row.alternatives = [
            {
                "ion_formula": "C7H17O5+",
                "ionization_mechanism_id": curated_run["mechanism_id"],
                "fit_score": 0.62,
            },
            _alternative(curated_run["mechanism_id"], assigned_formula=""),
        ]
        await session.commit()

    for index in (0, 1):
        response = await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={"action": "promote_alternative", "alternative_index": index},
        )
        assert response.status_code == 422, f"alternative {index}"

    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C6H12O6"
    assert row.source == "database"
    # And the family of the formula that still stands is still standing.
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.owner_peak_assignment_id == curated_run["m0_id"]


@pytest.mark.asyncio
async def test_promoting_back_undoes_the_override(
    editor_client, curated_run, async_session_factory
):
    """The displaced winner sits at index 0, so the same action restores it -
    the property that makes an override reversible without a re-run."""
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C6H12O6",
        },
    )

    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C6H12O6"
    assert row.fit_score == pytest.approx(0.95)
    assert row.tier == "assigned"
    # The run's row again, not one more hand assignment.
    assert row.source == "database"
    assert "manual" not in row.provenance
    # And the whole family is back with it, not just the M0 - an undo that
    # left the isotopologues unassigned would be half an undo.
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.assigned_formula == "C6H12O6"
    assert child.owner_peak_assignment_id == curated_run["m0_id"]


# ---------------------------------------------------------------------------
# The demoted family, and putting it back
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_demoted_isotopologues_are_archived_on_their_owner(
    editor_client, curated_run, async_session_factory
):
    """Demoting a family is only half of what an override owes it.

    The isotopologues are stripped from the ledger's point of view, so the record
    of what they were has to live somewhere a later edit can find it by a
    primary-key read - which is the M0's own provenance, keyed by the compound
    they were isotopologues of.
    """
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    row = await _row(async_session_factory, curated_run["m0_id"])
    manual = row.provenance["manual"]
    assert len(manual["demoted"]) == 1
    entry = manual["demoted"][0]
    assert entry["peak_assignment_id"] == curated_run["child_id"]
    assert entry["sample_peak_id"] == "cur-2"
    # Keyed by the COMPOUND, which is a formula under an adduct: that pair is
    # what a later edit has to commit for this family to come back.
    assert entry["owner_formula"] == "C6H12O6"
    assert entry["owner_ionization_mechanism_id"] == curated_run["mechanism_id"]
    # One act, one instant. The isotopologue's own record carries the same
    # timestamp, which is how a restore tells an untouched demotion from a row
    # someone has curated since.
    assert entry["at"] == manual["at"]
    assert entry["previous"]["assigned_formula"] == "C6H12O6"
    assert entry["previous"]["isotope_label"] == "M+1"
    assert entry["previous"]["role"] == "iso_child"
    assert entry["previous"]["tier"] == "assigned"
    assert entry["previous"]["fit_score"] == pytest.approx(0.88)
    # The provenance blob too - it holds numbers no column does.
    assert entry["provenance"]["score_version"] == "v2-test"


@pytest.mark.asyncio
async def test_promoting_the_previous_compound_back_restores_the_family(
    editor_client, curated_run, async_session_factory
):
    """The undo the inspector promises, in full.

    Restoring only the M0 would leave the family as orphaned unassigned peaks:
    the isotopologue block would vanish from the inspector and the tier counts
    would carry two extra unassigned rows, with only a re-assignment of the
    whole sample to fix it.
    """
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    stripped = await _row(async_session_factory, curated_run["child_id"])
    assert stripped.role == "unassigned"  # it really was demoted first

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C6H12O6",
        },
    )

    assert response.status_code == 200
    assert {row["sample_peak_id"] for row in response.json()["data"]} == {
        "cur-1",
        "cur-2",
    }
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.assigned_formula == "C6H12O6"
    assert child.ion_formula == "C6H13O6+"
    assert child.ionization_mechanism_id == curated_run["mechanism_id"]
    assert child.isotope_label == "M+1"
    assert child.role == "iso_child"
    assert child.fit_score == pytest.approx(0.88)
    assert child.owner_peak_assignment_id == curated_run["m0_id"]
    # The tier it had, not one re-judged: 0.88 sits below this run's 0.9 band,
    # so a recompute would land 'candidate' and lose what the run decided.
    assert child.tier == "assigned"
    # And it reads as the engine's row again rather than a person's edit: the
    # demotion's manual block goes, the provenance it had comes back.
    assert child.source == "database"
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    # Its provenance as the run wrote it. The run stated no level, so neither
    # does the row put back.
    assert child.provenance == {
        "plausibility": 0.9,
        "evidence": 0.79,
        "score_version": "v2-test",
    }
    assert child.level is None
    # The snapshot the demotion pushed onto its alternatives is popped back
    # off, so a demote/restore round trip does not grow the list every time.
    assert child.alternatives is None
    # The owner stops offering a restore that has already happened, and says
    # what it did.
    assert "demoted" not in m0.provenance["undone"]
    assert _undone(m0)["restored"] == [curated_run["child_id"]]


@pytest.mark.asyncio
@pytest.mark.parametrize(("provisional", "served"), [(True, None), (False, 0.8)])
async def test_a_restored_row_is_answered_with_the_runs_calibration(
    editor_client, curated_run, async_session_factory, provisional, served
):
    """The edit answers with detail records, so a restored line's ``p_correct``
    comes with the run's curve, as the detail read serves it: withheld while
    the curve is provisional (MAS-1132)."""
    curve = {"method": "test", "provisional": provisional}
    async with async_session_factory() as session:
        run = await session.get(PeakAssignmentRun, curated_run["run_id"])
        run.confidence_calibration = curve
        child = await session.get(PeakAssignment, curated_run["child_id"])
        child.provenance = {**child.provenance, "p_correct": 0.8}
        await session.commit()
    # Away from the compound and back: the undo.
    for _ in range(2):
        response = await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={"action": "promote_alternative", "alternative_index": 0},
        )
        assert response.status_code == 200, response.text

    rows = {row["peak_assignment_id"]: row for row in response.json()["data"]}
    provenance = rows[curated_run["child_id"]]["provenance"]
    assert provenance["p_correct"] == served
    assert provenance["calibrated"] is True
    assert provenance["calibration"] == curve


@pytest.mark.asyncio
async def test_a_row_demoted_under_the_retired_action_name_is_still_restored(
    editor_client, curated_run, async_session_factory
):
    """A demotion recorded as ``demote_satellite`` is still a demotion.

    Rows demoted by earlier builds carry that name - retired because
    "satellite" is this codebase's word for a signal artifact. The restore
    reads the action to decide whether anyone has curated the row since, so a
    check against the current name alone would take each of those rows for a
    hand edit and leave it demoted, reporting a skip for an edit nobody made.
    """
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    async with async_session_factory() as session:
        child = await session.get(PeakAssignment, curated_run["child_id"])
        assert child.provenance["manual"]["action"] == "demote_isotopologue"
        provenance = deepcopy(child.provenance)
        provenance["manual"]["action"] = "demote_satellite"
        child.provenance = provenance
        await session.commit()

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C6H12O6",
        },
    )

    assert response.status_code == 200
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.assigned_formula == "C6H12O6"
    assert child.owner_peak_assignment_id == curated_run["m0_id"]
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert _undone(m0)["restored"] == [curated_run["child_id"]]
    assert "restore_skipped" not in _undone(m0)


@pytest.mark.asyncio
async def test_an_isotopologue_curated_by_hand_is_not_restored_over(
    editor_client, curated_run, async_session_factory
):
    """A person's judgement on the isotopologue is newer than the undo.

    Putting the engine's older row back over it would destroy a deliberate act
    in order to reverse an accidental one, so the row is left exactly as its
    curator left it and only reported as skipped.
    """
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    claimed = await editor_client.patch(
        _url(curated_run, curated_run["child_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C3H8O3",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "fit_score": 0.95,
        },
    )
    assert claimed.status_code == 200

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C6H12O6",
        },
    )

    assert response.status_code == 200
    assert response.json()["results"] == 1  # the M0 alone; nothing came back
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.assigned_formula == "C3H8O3"
    assert child.source == "manual"
    assert child.owner_peak_assignment_id is None
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert _undone(m0)["restore_skipped"] == [curated_run["child_id"]]
    assert "restored" not in _undone(m0)
    # Consumed either way: the row belongs to whoever claimed it now, so no
    # later edit gets a second attempt at overwriting them.
    assert "demoted" not in m0.provenance["undone"]


@pytest.mark.asyncio
async def test_an_isotopologue_whose_row_is_gone_is_reported_not_passed_over(
    editor_client, curated_run, async_session_factory
):
    """An undo that cannot reach an isotopologue has to say so.

    The archive names rows by id out of a JSON blob, and the row can be gone by
    the time the undo runs - deleted, or (in an imported run's provenance)
    never this run's to write in the first place. Passed over in silence the
    response would report a successful undo while the isotopologue stayed demoted,
    with nothing anywhere recording that anything was missed, and the archive
    entry gone too - an isotopologue permanently unrestorable and no trace of it.
    """
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    async with async_session_factory() as session:
        # Demoted, so nothing points at it any more and it deletes cleanly.
        await session.execute(
            delete(PeakAssignment).where(
                PeakAssignment.peak_assignment_id == curated_run["child_id"]
            )
        )
        await session.commit()

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C6H12O6",
        },
    )

    assert response.status_code == 200
    assert "could not be put back" in response.json()["message"]
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    edit = _undone(m0)
    assert edit["restore_failed"] == [curated_run["child_id"]]
    # Not a skip: that word means a row somebody else now owns was deliberately
    # left alone, which is the opposite of what happened here.
    assert "restore_skipped" not in edit
    assert "restored" not in edit
    # And the entry is consumed: no id ever names that row again, so keeping it
    # would hold an archive slot to offer an undo that can only fail.
    assert "demoted" not in m0.provenance["undone"]


@pytest.mark.asyncio
async def test_an_archive_entry_that_cannot_be_committed_is_reported_and_kept(
    editor_client, curated_run, async_session_factory
):
    """The other unreachable case, which deserves the other answer.

    ``provenance`` is JSON an import may have written, so an archived state can
    be unusable - a formula longer than its column, a fit score outside it.
    Refusing the whole curation over it would be the wrong verdict, since the
    request is fine, but restoring nothing and saying nothing is how an isotopologue
    goes missing quietly. Unlike a deleted row this one is still standing, so
    the entry stays archived: repair the provenance and the undo works again.
    """
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    async with async_session_factory() as session:
        m0 = await session.get(PeakAssignment, curated_run["m0_id"])
        provenance = deepcopy(m0.provenance)
        # Past the 256 the column holds. The demotion's own timestamp is left
        # alone, so the entry still passes the "nobody has curated this since"
        # gate and fails on the state itself.
        provenance["manual"]["demoted"][0]["previous"]["assigned_formula"] = "C" * 300
        m0.provenance = provenance
        await session.commit()

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C6H12O6",
        },
    )

    assert response.status_code == 200
    assert "could not be put back" in response.json()["message"]
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.assigned_formula is None  # left exactly as it was
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert _undone(m0)["restore_failed"] == [curated_run["child_id"]]
    # Kept, not consumed: the row it describes is still there to be restored.
    # The row has no manual block to keep it in.
    assert "manual" not in m0.provenance
    kept = m0.provenance["undone"]["demoted"]
    assert kept[0]["peak_assignment_id"] == curated_run["child_id"]

    # A later edit of the row carries it on.
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    archived = m0.provenance["manual"]["demoted"]
    assert curated_run["child_id"] in [e["peak_assignment_id"] for e in archived]


@pytest.mark.asyncio
async def test_a_restore_only_fires_for_the_compound_it_was_archived_under(
    editor_client, curated_run, async_session_factory
):
    """An isotopologue belongs to a compound, not to a row.

    Committing some third formula is not the compound coming back, so the
    family stays demoted - and the archive rides along to the edit that does
    put that compound back, rather than being lost because the row was edited
    twice in between.
    """
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C12H22O11",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "fit_score": 0.93,
        },
    )
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C9H20O2",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "fit_score": 0.7,
        },
    )

    assert response.json()["results"] == 1  # nothing demoted, nothing restored
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.assigned_formula is None
    assert child.owner_peak_assignment_id is None
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert m0.provenance["manual"]["demoted"][0]["owner_formula"] == "C6H12O6"

    # Its own compound, two edits later, still restores it: the alternatives
    # now read [C12H22O11, C6H12O6, C7H16O5], newest displacement first.
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 1,
            "expected_formula": "C6H12O6",
        },
    )

    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.assigned_formula == "C6H12O6"
    assert child.owner_peak_assignment_id == curated_run["m0_id"]


# ---------------------------------------------------------------------------
# set_assignment
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_searched_composition_lands_on_an_unassigned_peak(
    editor_client, curated_run, async_session_factory
):
    """The re-search case: the peak's row is an `unassigned` placeholder with
    no runner-ups, so there is nothing to promote."""
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C12H22O11",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "ion_formula": "C12H23O11+",
            "fit_score": 0.93,
            "mz_error_ppm": -0.8,
        },
    )

    assert response.status_code == 200
    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.assigned_formula == "C12H22O11"
    assert row.ionization_mechanism_id == curated_run["mechanism_id"]
    assert row.role == "M0"
    assert row.tier == "assigned"  # 0.93 clears this run's 0.9 band
    assert row.source == "manual"
    assert row.provenance["manual"]["scored_by"] == "composition_search"
    # There was no winner to displace, so nothing was archived as one.
    assert row.provenance["manual"].get("previous") is None


@pytest.mark.asyncio
async def test_a_source_ions_lines_go_with_it_when_its_peak_is_read_as_a_compound(
    editor_client, curated_run, async_session_factory
):
    """The reagent pass makes a source ion's isotope lines its family: each
    names the ion's row as its owner. A person reading the ion's peak as a
    compound takes the ion away, so its lines are demoted with it as an
    analyte's isotopologues are, and what they were is archived on the row
    that owned them."""
    ion_id, line_id = gen_id(32), gen_id(32)
    rows = {
        ion_id: {"sample_peak_id": "cur-4", "sample_peak_mz": 157.8367},
        line_id: {
            "sample_peak_id": "cur-5",
            "sample_peak_mz": 159.8347,
            "isotope_label": "81Br",
            "abundance_error": 0.02,
            "owner_peak_assignment_id": ion_id,
        },
    }
    async with async_session_factory() as session:
        for row_id, fields in rows.items():
            session.add(
                PeakAssignment(
                    peak_assignment_id=row_id,
                    peak_assignment_run_id=curated_run["run_id"],
                    sample_item_id=curated_run["sample_item_id"],
                    sample_peak_intensity=2.6e5,
                    role="reagent",
                    ion_formula="Br2-",
                    source="reagent",
                    tier="unassigned",
                    provenance={"reagent": {"ion": "[Br2]-", "family": "reagent"}},
                    **fields,
                )
            )
            # The owner first: the link is a foreign key checked per row.
            await session.flush()
        await session.commit()

    response = await editor_client.patch(
        _url(curated_run, ion_id),
        json={
            "action": "set_assignment",
            "assigned_formula": "C12H22O11",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "ion_formula": "C12H23O11+",
            "fit_score": 0.93,
            "mz_error_ppm": -0.8,
        },
    )

    assert response.status_code == 200
    assert line_id in {row["peak_assignment_id"] for row in response.json()["data"]}
    line = await _row(async_session_factory, line_id)
    assert (line.role, line.tier, line.source) == ("unassigned", "unassigned", "manual")
    assert line.ion_formula is None
    assert line.owner_peak_assignment_id is None
    assert line.provenance["manual"]["action"] == "demote_isotopologue"
    owner = await _row(async_session_factory, ion_id)
    (entry,) = owner.provenance["manual"]["demoted"]
    assert entry["peak_assignment_id"] == line_id
    assert entry["provenance"]["reagent"]["ion"] == "[Br2]-"


@pytest.mark.asyncio
async def test_an_isotopologue_is_not_committed_as_a_compounds_main_peak(
    editor_client, curated_run, async_session_factory
):
    """A hit labelled M+1 is a claim about an isotopologue. Recorded as an M0
    it would enter the compound's isotopologue as the compound itself, which every
    consumer that folds a family onto its M0 would then believe."""
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C12H22O11",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "isotope_label": "M+1",
            "fit_score": 0.93,
        },
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.role == "iso_child"
    assert row.isotope_label == "M+1"
    # No owner is invented for it: the run holds no M0 of this formula.
    assert row.owner_peak_assignment_id is None


@pytest.mark.asyncio
async def test_an_unknown_mechanism_is_refused_not_flushed(
    editor_client, curated_run, async_session_factory
):
    """It is a foreign key on the row, so an unchecked id would surface as a
    500 from the flush instead of a verdict on the request."""
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C12H22O11",
            "ionization_mechanism_id": "no-such-mech",
        },
    )

    assert response.status_code == 422
    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.assigned_formula is None


@pytest.mark.asyncio
async def test_an_unknown_action_is_refused(editor_client, curated_run):
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "delete_everything"},
    )

    assert response.status_code == 422


# ---------------------------------------------------------------------------
# The run's own yardstick, and the ceiling on its lists
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_run_without_tier_bands_falls_back_to_its_configs_thresholds(
    editor_client, curated_run, async_session_factory
):
    """``tier_bands`` is a later column, so a run computed before it recorded
    its thresholds only in the config blob.

    Without this fallback such a run's curated rows would be tiered by the
    engine defaults while every other row of the same ledger was tiered by the
    config's bands, and one row's 'assigned' would mean something different
    from its neighbour's.
    """
    async with async_session_factory() as session:
        run = await session.get(PeakAssignmentRun, curated_run["run_id"])
        run.tier_bands = None
        run.config = {"assigned_threshold": 0.6, "candidate_threshold": 0.3}
        await session.commit()

    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    # The candidate's 0.62 clears the config's 0.6 band and clears neither the
    # run's own 0.9 nor the engine's default 0.8, so 'assigned' can only have
    # come from the config.
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.tier == "assigned"


@pytest.mark.asyncio
async def test_the_configs_pre_rename_upper_threshold_is_read_too(
    editor_client, curated_run, async_session_factory
):
    """A run configured before the tier rename names its upper band
    ``identified_threshold``.

    ``normalize_tier_bands`` does not reach it - that renames tier KEYS in the
    bands column, not a config field that carries the same band under another
    name - so without the second spelling here a pre-rename run would silently
    drop to the engine defaults for exactly the rows a person curated.
    """
    async with async_session_factory() as session:
        run = await session.get(PeakAssignmentRun, curated_run["run_id"])
        run.tier_bands = None
        run.config = {"identified_threshold": 0.6, "candidate_threshold": 0.3}
        await session.commit()

    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.tier == "assigned"


@pytest.mark.asyncio
async def test_a_run_that_records_no_bands_at_all_uses_the_engine_defaults(
    editor_client, curated_run, async_session_factory
):
    """The oldest runs record their thresholds nowhere at all.

    Something still has to tier a row curated into one, and the engine defaults
    are what that run was itself computed under. The alternative is a float()
    of None out of the band lookup, which would make the rows of every such run
    uncurateable with a 500.
    """
    async with async_session_factory() as session:
        run = await session.get(PeakAssignmentRun, curated_run["run_id"])
        run.tier_bands = None
        run.config = None
        await session.commit()

    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C12H22O11",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "fit_score": 0.85,
        },
    )

    # 0.85 clears the default 0.8 band but not the run's own 0.9, so 'assigned'
    # here says the defaults were reached and RUN_BANDS was not.
    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.tier == "assigned"


@pytest.mark.asyncio
async def test_the_alternatives_list_is_truncated_at_its_ceiling(
    editor_client, curated_run, async_session_factory
):
    """Every override pushes the winner it displaced onto the head of the list.

    The list is a JSON blob on the highest-volume table, so without the ceiling
    a row curated back and forth would grow it by a candidate each time, and an
    imported row can arrive at the ceiling already with no override at all.
    """
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, curated_run["m0_id"])
        row.alternatives = [
            _alternative(
                curated_run["mechanism_id"], assigned_formula=f"C{n}H{2 * n}O2"
            )
            for n in range(1, MAX_ALTERNATIVES_CEILING + 1)
        ]
        await session.commit()

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C12H22O11",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "fit_score": 0.7,
        },
    )

    assert response.status_code == 200
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert len(row.alternatives) == MAX_ALTERNATIVES_CEILING
    formulas = [alternative["assigned_formula"] for alternative in row.alternatives]
    # The displaced winner takes the head and the loss comes off the tail, so
    # what falls out is the weakest runner-up rather than the formula a person
    # just replaced - which is the entry the undo needs.
    last = MAX_ALTERNATIVES_CEILING
    assert formulas[0] == "C6H12O6"
    assert f"C{last}H{2 * last}O2" not in formulas
    assert f"C{last - 1}H{2 * (last - 1)}O2" in formulas


# ---------------------------------------------------------------------------
# What a curated row looks like to the readers
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_curated_row_is_an_ordinary_ledger_row(editor_client, curated_run):
    """It reads back through the ledger like any other row, and the new source
    is filterable - which is also what lets a copied override survive an
    import, since one literal types the read filter and the import row alike."""
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    response = await editor_client.get(
        f"/api/peak-assignments/sample/{curated_run['sample_item_id']}",
        params={"peak_assignment_run_id": curated_run["run_id"], "source": "manual"},
    )

    assert response.status_code == 200
    rows = response.json()["data"]
    # The promoted M0 and the isotopologue the override demoted.
    assert {row["sample_peak_id"] for row in rows} == {"cur-1", "cur-2"}
    curated = next(row for row in rows if row["sample_peak_id"] == "cur-1")
    assert curated["assigned_formula"] == "C7H16O5"
    # No calibrated probability is flattened onto it, because it carries none.
    assert curated["p_correct"] is None
    # Which hand edit wrote each row is flattened onto the slim row, so the
    # ledger can say of a hand line which kind it is without the detail read.
    assert curated["manual_action"] == "promote_alternative"
    demoted = next(row for row in rows if row["sample_peak_id"] == "cur-2")
    assert demoted["manual_action"] == "demote_isotopologue"


@pytest.mark.asyncio
async def test_the_detail_endpoint_serves_the_override_record(
    editor_client, curated_run
):
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    response = await editor_client.get(_url(curated_run, curated_run["m0_id"]))

    assert response.status_code == 200
    record = response.json()["data"][0]
    assert record["provenance"]["manual"]["previous_formula"] == "C6H12O6"
    assert record["alternatives"][0]["assigned_formula"] == "C6H12O6"


async def _use_beside_a_same_ion_reading(
    editor_client, curated_run, async_session_factory, alternative_index: int
) -> tuple[dict, dict]:
    """Use one entry of a winner that has a rival of another ion (index 0) and
    a run's reading of its own ion (index 1, flagged ``same_ion``).

    :return: The ``same_ion`` of each entry by formula, as the detail serves
        them and as they are stored.
    """
    mechanism_id = curated_run["mechanism_id"]
    # C6H10O5 with an adduct of +H3O+ would be the same ion as the winner,
    # C6H12O6 with a proton: which mechanism names it does not matter here,
    # only the ion each entry states.
    reading = _alternative(
        mechanism_id,
        assigned_formula="C6H10O5",
        ion_formula="C6H13O6+",
        plausibility=0.6,
        same_ion=True,
    )
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, curated_run["m0_id"])
        row.alternatives = [_alternative(mechanism_id), reading]
        await session.commit()

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": alternative_index},
    )
    assert response.status_code == 200
    detail = await editor_client.get(_url(curated_run, curated_run["m0_id"]))
    assert detail.status_code == 200
    (record,) = detail.json()["data"]
    stored = await _row(async_session_factory, curated_run["m0_id"])

    def marks(entries: list) -> dict:
        return {entry["assigned_formula"]: entry.get("same_ion") for entry in entries}

    return marks(record["alternatives"]), marks(stored.alternatives)


@pytest.mark.asyncio
async def test_using_a_rival_of_another_ion_drops_the_old_ions_same_ion_marks(
    editor_client, curated_run, async_session_factory
):
    """Both entries left read the old ion, so both are rivals of the new
    winner: the detail marks neither *same ion*, though the run's flag is
    still stored on the one it wrote it on (mascope#3886)."""
    served, stored = await _use_beside_a_same_ion_reading(
        editor_client, curated_run, async_session_factory, alternative_index=0
    )

    assert served == {"C6H12O6": None, "C6H10O5": None}
    assert stored == {"C6H12O6": None, "C6H10O5": True}


@pytest.mark.asyncio
async def test_using_a_same_ion_reading_marks_the_displaced_winner_same_ion(
    editor_client, curated_run, async_session_factory
):
    """The displaced winner reads the new winner's ion, so it is no rival of
    it and the detail marks it *same ion*; the rival of another ion stays
    unmarked. The stored winner snapshot carries no flag (mascope#3886)."""
    served, stored = await _use_beside_a_same_ion_reading(
        editor_client, curated_run, async_session_factory, alternative_index=1
    )

    assert served == {"C6H12O6": True, "C7H16O5": None}
    assert stored == {"C6H12O6": None, "C7H16O5": None}


# ---------------------------------------------------------------------------
# Gating
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_guest_cannot_curate(guest_client, curated_run, async_session_factory):
    """Paired with the editor tests above on the same feature flag, so the 403
    is the role gate rather than the feature gate."""
    response = await guest_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    assert response.status_code == 403
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C6H12O6"


@pytest.mark.asyncio
async def test_curation_is_refused_when_the_feature_is_disabled(
    editor_client, curated_run, feature_disabled, async_session_factory
):
    """The same client and body that succeed above, refused on the flag alone.

    The error body is sanitized to an error_id, so the flag's authorship of
    this 403 is proven by the pairing rather than by its prose.
    """
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    assert response.status_code == 403
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C6H12O6"


@pytest.mark.asyncio
async def test_a_run_still_being_written_cannot_be_curated(
    editor_client, curated_run, async_session_factory
):
    """An edit into a run the engine is still writing would be overwritten by
    the writer, with neither side noticing.

    The same row is curated successfully once the run is marked completed, so
    the 409 is the status gate and nothing else about the request.
    """
    async with async_session_factory() as session:
        run = await session.get(PeakAssignmentRun, curated_run["run_id"])
        run.status = "running"
        await session.commit()

    refused = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    assert refused.status_code == 409

    async with async_session_factory() as session:
        run = await session.get(PeakAssignmentRun, curated_run["run_id"])
        run.status = "completed"
        await session.commit()

    accepted = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    assert accepted.status_code == 200


@pytest.mark.asyncio
async def test_an_assignment_of_another_sample_is_not_found(editor_client, curated_run):
    response = await editor_client.patch(
        _url(curated_run, "no-such-assignment-id"),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_the_promoted_candidates_adduct_comes_with_it(
    editor_client, curated_run, async_session_factory
):
    """A formula is half an assignment.

    Without the mechanism the row would land adductless, and a verification's
    identity - peak + formula + mechanism - would be incomplete. This is what
    the engine change recording ``ionization_mechanism_id`` on alternatives is
    for.
    """
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.ionization_mechanism_id == curated_run["mechanism_id"]


@pytest.mark.asyncio
async def test_a_candidate_that_names_no_adduct_cannot_be_committed(
    editor_client, curated_run, async_session_factory
):
    """The untargeted stage's `other_candidates` shortlist is formula names and
    a plausibility and nothing else.

    Committed as they stand they would give a row with a formula and no
    mechanism, which cannot carry a verification identity - the very thing
    ``SetAssignmentBody`` makes the mechanism mandatory to prevent. Refusing
    here is what makes the two actions agree; the way to commit such a formula
    is the re-search hand button, which supplies an adduct.
    """
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, curated_run["m0_id"])
        row.alternatives = [
            {
                "assigned_formula": "C9H12O3",
                "plausibility": 0.71,
                "source": "untargeted",
            }
        ]
        await session.commit()

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    assert response.status_code == 422
    # Refused before anything was written: the old winner still stands, adduct
    # and all, and its isotopologue was not demoted on the way to the refusal.
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C6H12O6"
    assert row.ionization_mechanism_id == curated_run["mechanism_id"]
    assert row.source == "database"
    assert row.tier == "assigned"
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.assigned_formula == "C6H12O6"
    assert child.owner_peak_assignment_id == curated_run["m0_id"]


@pytest.mark.asyncio
async def test_a_candidates_target_ion_supplies_the_adduct_it_omits(
    editor_client, curated_run, async_session_factory
):
    """The documented fallback, which is how an alternative written before
    alternatives carried ``ionization_mechanism_id`` still promotes to a
    complete assignment: a database candidate names the target ion it was
    scored against, and that ion knows its own mechanism.
    """
    compound_id = gen_id()
    ion_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            TargetCompound(
                target_compound_id=compound_id,
                target_compound_name="Curation fallback compound",
                target_compound_formula="C7H16O5",
            )
        )
        session.add(
            TargetIon(
                target_ion_id=ion_id,
                target_compound_id=compound_id,
                ionization_mechanism_id=curated_run["mechanism_id"],
                target_ion_formula="C7H17O5+",
            )
        )
        row = await session.get(PeakAssignment, curated_run["m0_id"])
        # No `ionization_mechanism_id` at all - the pre-mechanism shape.
        row.alternatives = [
            {**ALTERNATIVE, "target_ion_id": ion_id},
        ]
        await session.commit()

    try:
        response = await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={"action": "promote_alternative", "alternative_index": 0},
        )

        assert response.status_code == 200
        row = await _row(async_session_factory, curated_run["m0_id"])
        assert row.assigned_formula == "C7H16O5"
        assert row.ionization_mechanism_id == curated_run["mechanism_id"]
        assert row.target_ion_id == ion_id
    finally:
        async with async_session_factory() as session:
            # Cascades to the ion; the assignment's links are ON DELETE SET NULL.
            await session.execute(
                delete(TargetCompound).where(
                    TargetCompound.target_compound_id == compound_id
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_a_candidate_whose_target_ion_is_gone_is_told_which_it_is(
    editor_client, curated_run, async_session_factory
):
    """A refusal has to name the thing that is actually wrong.

    The inspector offers "use this" on a candidate that names a target ion
    without knowing whether the ion still exists, so this click is reachable.
    Answering it with the adductless refusal - "that candidate names no adduct,
    search this peak's composition" - would tell a person their candidate never
    had one, when it had one perfectly well until the target library moved on.
    """
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, curated_run["m0_id"])
        # Never inserted: the shape of a target ion deleted since the run, and
        # no mechanism of its own, so the dead ion is the only route to one.
        row.alternatives = [{**ALTERNATIVE, "target_ion_id": gen_id()}]
        await session.commit()

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    assert response.status_code == 422
    assert "no longer exists" in response.json()["error"]
    assert "names no adduct" not in response.json()["error"]
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C6H12O6"


@pytest.mark.asyncio
async def test_a_candidates_dead_target_links_are_dropped_not_flushed(
    editor_client, curated_run, async_session_factory
):
    """The target ids in a candidate were written when the run was computed,
    and the target library has moved on since.

    They are foreign keys on the assignment, so committing an id whose row has
    been deleted raises out of the flush - a 500 on a request that is otherwise
    perfectly good, and one nobody can fix except by editing the target
    library. Dropping them keeps the override a verdict on the chemistry rather
    than on the library's history.
    """
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, curated_run["m0_id"])
        row.alternatives = [
            _alternative(
                curated_run["mechanism_id"],
                # Never inserted: the shape of a target deleted since the run.
                target_compound_id=gen_id(),
                target_ion_id=gen_id(),
            )
        ]
        await session.commit()

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    assert response.status_code == 200
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C7H16O5"
    assert row.target_compound_id is None
    assert row.target_ion_id is None
    # The adduct is unaffected: it is the candidate's own, and only the
    # mechanism fallback would have had to read the dead ion.
    assert row.ionization_mechanism_id == curated_run["mechanism_id"]


@pytest.mark.asyncio
async def test_committing_the_formula_the_row_already_carries_keeps_the_family(
    editor_client, curated_run, async_session_factory
):
    """Demotion is about a compound being REPLACED, not about a write happening.

    A candidate entry naming the formula and adduct the row already carries
    leaves the family standing for exactly what it stood for before, so
    stripping it would destroy correct rows to record a change that did not
    happen.
    """
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, curated_run["m0_id"])
        row.alternatives = [
            _alternative(curated_run["mechanism_id"], assigned_formula="C6H12O6")
        ]
        await session.commit()

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    assert response.status_code == 200
    assert response.json()["results"] == 1  # the curated row alone
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.assigned_formula == "C6H12O6"
    assert child.role == "iso_child"
    assert child.owner_peak_assignment_id == curated_run["m0_id"]


@pytest.mark.asyncio
async def test_the_same_formula_under_another_adduct_still_demotes_the_family(
    editor_client, curated_run, async_session_factory
):
    """The other half of the rule the test above pins, and the half the
    (formula, mechanism) comparison was written for.

    A family belongs to a COMPOUND, and a compound is a formula under an adduct:
    the isotopologues of C6H12O6 as a protonated ion are not those of the same
    formula sodiated - a different ion at a different m/z, with different
    peaks. Comparing formulas alone would leave the old family standing under an
    adduct their M0 no longer carries, and the ledger would show an isotopologue
    block that no longer belongs to anything.
    """
    other_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=other_id,
                ionization_mechanism_polarity="+",
                ionization_mechanism=f"+Na+ ({other_id})",
            )
        )
        await session.commit()

    try:
        response = await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={
                "action": "set_assignment",
                # The formula the row already carries, under a different adduct.
                "assigned_formula": "C6H12O6",
                "ionization_mechanism_id": other_id,
                "fit_score": 0.93,
            },
        )

        assert response.status_code == 200
        assert response.json()["results"] == 2  # the row and its ex-isotopologue
        child = await _row(async_session_factory, curated_run["child_id"])
        assert child.assigned_formula is None
        assert child.role == "unassigned"
        assert child.owner_peak_assignment_id is None
        # Archived under the adduct they belonged to, so it is that adduct
        # coming back that brings them home - not the formula on its own.
        m0 = await _row(async_session_factory, curated_run["m0_id"])
        entry = m0.provenance["manual"]["demoted"][0]
        assert entry["owner_formula"] == "C6H12O6"
        assert entry["owner_ionization_mechanism_id"] == curated_run["mechanism_id"]
    finally:
        async with async_session_factory() as session:
            # The row's link is ON DELETE SET NULL, and the run is dropped by
            # the fixture's own teardown straight after.
            await session.execute(
                delete(IonizationMechanism).where(
                    IonizationMechanism.ionization_mechanism_id == other_id
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_an_isotopologue_row_can_be_curated_on_its_own(
    editor_client, curated_run, async_session_factory
):
    """Curation is about the row in hand, not the family M0 a verdict is
    redirected to - an alternative index only means something against one row's
    list. The isotopologue detaches from a family whose compound it no longer
    shares, and the M0 it left is untouched.
    """
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, curated_run["child_id"])
        row.alternatives = [_alternative(curated_run["mechanism_id"])]
        await session.commit()

    response = await editor_client.patch(
        _url(curated_run, curated_run["child_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    assert response.status_code == 200
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.assigned_formula == "C7H16O5"
    assert child.owner_peak_assignment_id is None
    assert child.role == "M0"
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert m0.assigned_formula == "C6H12O6"
    assert m0.source == "database"


@pytest.mark.asyncio
async def test_a_searched_composition_can_replace_an_existing_assignment(
    editor_client, curated_run, async_session_factory
):
    """``set_assignment`` is not only for blank peaks: the displaced winner is
    archived exactly as a promotion archives it.
    """
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C12H22O11",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "fit_score": 0.93,
        },
    )

    assert response.status_code == 200
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C12H22O11"
    assert row.alternatives[0]["assigned_formula"] == "C6H12O6"
    assert row.provenance["manual"]["previous_formula"] == "C6H12O6"
    # And the isotopologues of the formula it replaced are gone, as for a promote.
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.role == "unassigned"


@pytest.mark.asyncio
async def test_a_searched_composition_archives_the_winner_it_displaced(
    editor_client, curated_run, async_session_factory
):
    """The displaced-winner path in full, on the action that does not read the
    row for its candidate.

    ``set_assignment`` builds its winner from the request body, so it reaches
    the archive down a different branch than ``promote_alternative`` - which is
    where the snapshot, the calibrated-field archive and the family demotion
    are otherwise pinned. A regression that overwrote the row in place on this
    branch, keeping the engine's P(correct) beside a formula the caller typed
    and leaving the old family assigned, would pass every one of those.
    """
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C12H22O11",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "fit_score": 0.7,
        },
    )

    assert response.status_code == 200
    assert response.json()["results"] == 2  # the curated row and its isotopologue

    row = await _row(async_session_factory, curated_run["m0_id"])
    # The whole winner, not just its formula: promoting this entry back has to
    # restore the adduct and the numbers too, or the undo is a different row.
    displaced = row.alternatives[0]
    assert displaced["assigned_formula"] == "C6H12O6"
    assert displaced["ion_formula"] == "C6H13O6+"
    assert displaced["ionization_mechanism_id"] == curated_run["mechanism_id"]
    assert displaced["fit_score"] == pytest.approx(0.95)
    assert displaced["tier"] == "assigned"
    assert displaced["source"] == "database"
    # The engine's reading of that winner travels with it and not with the row:
    # stated beside a formula a person typed, P(correct) would be a calibrated
    # probability for a candidate nothing calibrated.
    assert displaced["engine_judgement"]["p_correct"] == pytest.approx(0.93)
    for key in ("p_correct", "calibrated", "calibration", "corroboration"):
        assert key not in row.provenance
    archived = row.provenance["manual"]["previous"]["engine_judgement"]
    assert archived["p_correct"] == pytest.approx(0.93)
    assert archived["corroboration"]["n_adducts"] == 2

    # The old formula's family goes with it, archived under the compound it
    # was a family of so that committing that compound back brings it home.
    entry = row.provenance["manual"]["demoted"][0]
    assert entry["peak_assignment_id"] == curated_run["child_id"]
    assert entry["owner_formula"] == "C6H12O6"
    assert entry["owner_ionization_mechanism_id"] == curated_run["mechanism_id"]
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.assigned_formula is None
    assert child.owner_peak_assignment_id is None


@pytest.mark.asyncio
async def test_a_malformed_stored_candidate_is_refused_not_flushed(
    editor_client, curated_run, async_session_factory
):
    """``alternatives`` is a bare JSON list that nothing validates on the way
    in, and an imported run's entries are whatever the publishing client sent.
    A candidate that cannot go in the columns has to be a 422 naming the field,
    not a class-22 data error surfacing as a 500.
    """
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, curated_run["m0_id"])
        row.alternatives = [
            _alternative(curated_run["mechanism_id"], assigned_formula="C" * 300),
            _alternative(curated_run["mechanism_id"], fit_score=7.5),
            _alternative(curated_run["mechanism_id"], mz_error_ppm="not a number"),
        ]
        await session.commit()

    for index in (0, 1, 2):
        response = await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={"action": "promote_alternative", "alternative_index": index},
        )
        assert response.status_code == 422, f"alternative {index}"

    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C6H12O6"


@pytest.mark.asyncio
async def test_an_adduct_of_the_wrong_polarity_is_refused(
    editor_client, curated_run, async_session_factory
):
    """The rule the import path enforces on the same column: a mechanism of the
    opposite polarity is not an adduct this measurement could have produced.
    The in-app engine satisfies it structurally by only searching the sample's
    own mechanisms, so a hand-supplied id is the one way in.
    """
    opposite_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=opposite_id,
                ionization_mechanism_polarity="-",
                ionization_mechanism=f"-H- ({opposite_id})",
            )
        )
        await session.commit()

    try:
        response = await editor_client.patch(
            _url(curated_run, curated_run["blank_id"]),
            json={
                "action": "set_assignment",
                "assigned_formula": "C12H22O11",
                "ionization_mechanism_id": opposite_id,
            },
        )

        assert response.status_code == 422
        row = await _row(async_session_factory, curated_run["blank_id"])
        assert row.assigned_formula is None
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(IonizationMechanism).where(
                    IonizationMechanism.ionization_mechanism_id == opposite_id
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_an_adduct_reached_through_a_target_ion_is_polarity_checked_too(
    editor_client, curated_run, async_session_factory
):
    """The fallback is the untested half of the rule, and the reachable half.

    A hand-supplied id is not the only way an opposite-polarity adduct gets in:
    ``alternatives`` is untyped JSON that nothing validates on the way in, an
    imported run's entries are whatever the publishing client sent, and a target
    compound ordinarily carries ions in both polarities - so a candidate
    pointing at a negative-mode ion is an ordinary route for an adduct this
    measurement could not have produced. Checking only the id a caller states
    leaves that door open while the docstring says it is shut.
    """
    opposite_id = gen_id()
    compound_id = gen_id()
    ion_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=opposite_id,
                ionization_mechanism_polarity="-",
                ionization_mechanism=f"-H- ({opposite_id})",
            )
        )
        session.add(
            TargetCompound(
                target_compound_id=compound_id,
                target_compound_name="Opposite polarity compound",
                target_compound_formula="C7H16O5",
            )
        )
        session.add(
            TargetIon(
                target_ion_id=ion_id,
                target_compound_id=compound_id,
                ionization_mechanism_id=opposite_id,
                target_ion_formula="C7H15O5-",
            )
        )
        row = await session.get(PeakAssignment, curated_run["m0_id"])
        # No mechanism of its own, so the ion's is the one that would land.
        row.alternatives = [{**ALTERNATIVE, "target_ion_id": ion_id}]
        await session.commit()

    try:
        response = await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={"action": "promote_alternative", "alternative_index": 0},
        )

        assert response.status_code == 422
        # The polarity refusal specifically, not the adductless one: the
        # fallback did resolve a mechanism, and that mechanism is the problem.
        detail = response.json()["detail"]
        assert detail["mechanism_polarity"] == "-"
        assert detail["sample_polarity"] != "-"
        # Refused before anything was written, the family included.
        row = await _row(async_session_factory, curated_run["m0_id"])
        assert row.assigned_formula == "C6H12O6"
        assert row.ionization_mechanism_id == curated_run["mechanism_id"]
        assert row.source == "database"
        child = await _row(async_session_factory, curated_run["child_id"])
        assert child.owner_peak_assignment_id == curated_run["m0_id"]
    finally:
        async with async_session_factory() as session:
            # The compound cascades to its ion, which frees the mechanism.
            await session.execute(
                delete(TargetCompound).where(
                    TargetCompound.target_compound_id == compound_id
                )
            )
            await session.execute(
                delete(IonizationMechanism).where(
                    IonizationMechanism.ionization_mechanism_id == opposite_id
                )
            )
            await session.commit()


# ---------------------------------------------------------------------------
# The verification layer is left alone
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_curating_writes_no_verification(editor_client, curated_run):
    """Choosing a candidate and vouching for one are different acts.

    A ``confirmed`` verdict requires an evidence level by design, which an
    automatic one would have to fabricate, and verdicts are the confidence
    calibration's training labels - so an override must not manufacture one.
    """
    before = await editor_client.get(
        f"/api/peak-assignments/sample/{curated_run['sample_item_id']}/verifications"
    )

    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    after = await editor_client.get(
        f"/api/peak-assignments/sample/{curated_run['sample_item_id']}/verifications"
    )
    assert after.json()["results"] == before.json()["results"]


@pytest.mark.asyncio
async def test_an_existing_verdict_stays_with_the_formula_it_judged(
    editor_client, curated_run
):
    """A verdict's identity is peak + formula + mechanism, so an override
    CHANGES the identity rather than re-pointing the verdict.

    The old verdict is neither destroyed nor inherited: it stays in the
    append-only history attached to the formula a person actually judged, and
    the row reads unverified until someone judges the new one. This is why
    nothing here has to touch the verification table at all.
    """
    verdict = await editor_client.post(
        f"/api/peak-assignments/sample/{curated_run['sample_item_id']}/verify",
        json={
            "peak_assignment_id": curated_run["m0_id"],
            "verdict": "confirmed",
            "evidence_level": "msms",
            "evidence_detail": "fragments",
            "claimed_inchikey": "WQZGKKKJIJFFOK-GASJEMHNSA-N",
        },
    )
    assert verdict.status_code == 201

    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    verifications = await editor_client.get(
        f"/api/peak-assignments/sample/{curated_run['sample_item_id']}/verifications"
    )
    records = [
        record
        for record in verifications.json()["data"]
        if record["sample_peak_id"] == "cur-1"
    ]
    assert len(records) == 1
    # Still against C6H12O6 - the formula it was recorded on, not the new one.
    assert records[0]["assigned_formula"] == "C6H12O6"
    assert records[0]["verdict"] == "confirmed"


# ---------------------------------------------------------------------------
# The producing engine's own tier, through a hand edit
# ---------------------------------------------------------------------------


class TestTheEnginesOwnTierSurvivesExactlyItsOwnFormula:
    """`engine_tier` is a verdict about a FORMULA, not about a row.

    Which is the whole rule: it stands while the row still holds the formula
    that engine judged, is archived with that formula when a person displaces
    it, and comes back with it. Left on a curated row it would report an engine
    disagreeing about a formula that engine never saw - and would do so on
    exactly the rows someone looked at hardest.
    """

    @pytest.mark.asyncio
    async def test_a_new_formula_clears_it_and_archives_it_with_the_old_one(
        self, editor_client, curated_run, async_session_factory
    ):
        response = await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={
                "action": "set_assignment",
                "assigned_formula": "C3H8O3",
                "ionization_mechanism_id": curated_run["mechanism_id"],
                "fit_score": 0.95,
            },
        )
        assert response.status_code == 200

        row = await _row(async_session_factory, curated_run["m0_id"])
        assert row.engine_tier is None
        assert row.engine_level is None
        # Not lost - archived on the winner it was a verdict about, which is
        # where the undo below reads it back from.
        assert row.alternatives[0]["assigned_formula"] == "C6H12O6"
        assert row.alternatives[0]["engine_tier"] == "candidate"
        assert row.alternatives[0]["engine_level"] == "4b"

    @pytest.mark.asyncio
    async def test_the_undo_puts_it_back(
        self, editor_client, curated_run, async_session_factory
    ):
        """The inspector's "use this to undo" has to be an undo.

        Without this the round trip is lossy on exactly one field: the formula,
        adduct, fit and targets all come back, the row drops out of
        `?tier_disagrees=true` forever, and the archived entry has been consumed
        off the head of `alternatives` - so the verdict is gone from both the
        column and the archive.
        """
        await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={
                "action": "set_assignment",
                "assigned_formula": "C3H8O3",
                "ionization_mechanism_id": curated_run["mechanism_id"],
                "fit_score": 0.95,
            },
        )
        response = await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={"action": "promote_alternative", "alternative_index": 0},
        )
        assert response.status_code == 200

        row = await _row(async_session_factory, curated_run["m0_id"])
        assert row.assigned_formula == "C6H12O6"
        assert row.engine_tier == "candidate"
        assert row.engine_level == "4b"

    @pytest.mark.asyncio
    async def test_re_committing_the_same_composition_leaves_it_standing(
        self, editor_client, curated_run, async_session_factory
    ):
        """Nothing the engine said has been displaced.

        The same reason `stays_m0` leaves the isotopologue family standing:
        the row holds the formula it held, under the adduct it held, so the
        verdict about that formula is still a verdict about this row.
        """
        response = await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={
                "action": "set_assignment",
                "assigned_formula": "C6H12O6",
                "ionization_mechanism_id": curated_run["mechanism_id"],
                "fit_score": 0.91,
            },
        )
        assert response.status_code == 200

        row = await _row(async_session_factory, curated_run["m0_id"])
        assert row.assigned_formula == "C6H12O6"
        assert row.engine_tier == "candidate"
        assert row.engine_level == "4b"

    @pytest.mark.asyncio
    async def test_an_engine_alternative_promoted_carries_no_verdict(
        self, editor_client, curated_run, async_session_factory
    ):
        """The engine tiered its winner, not its runner-up.

        The stock alternative is one the engine considered and did not commit,
        so it carries no `engine_tier` key - and the promotion must not inherit
        the displaced winner's.
        """
        response = await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={"action": "promote_alternative", "alternative_index": 0},
        )
        assert response.status_code == 200

        row = await _row(async_session_factory, curated_run["m0_id"])
        assert row.assigned_formula != "C6H12O6"
        assert row.engine_tier is None
        assert row.engine_level is None

    @pytest.mark.asyncio
    async def test_a_demoted_isotopologue_loses_it_and_gets_it_back(
        self, editor_client, curated_run, async_session_factory
    ):
        """The isotopologue path, which archives and restores the same way."""
        await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={
                "action": "set_assignment",
                "assigned_formula": "C3H8O3",
                "ionization_mechanism_id": curated_run["mechanism_id"],
                "fit_score": 0.95,
            },
        )
        demoted = await _row(async_session_factory, curated_run["child_id"])
        assert demoted.engine_tier is None
        assert demoted.engine_level is None

        await editor_client.patch(
            _url(curated_run, curated_run["m0_id"]),
            json={
                "action": "set_assignment",
                "assigned_formula": "C6H12O6",
                "ionization_mechanism_id": curated_run["mechanism_id"],
                "fit_score": 0.95,
            },
        )
        restored = await _row(async_session_factory, curated_run["child_id"])
        assert restored.role == "iso_child"
        assert restored.engine_tier == "below_assignability"
        assert restored.engine_level == "5a"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("first_edit", ["another_formula", "its_own_isotope"])
    @pytest.mark.parametrize(
        "verdict", [("candidate", "4b"), (None, "4b")], ids=["tier", "level_only"]
    )
    async def test_the_archived_winner_brings_it_back_onto_its_own_m0(
        self, editor_client, curated_run, async_session_factory, first_edit, verdict
    ):
        """Assigned again as the M0 it was, the row has no verdict: no engine
        judged that hand commit. Promoting the archived winner, which is no
        longer the head of the list, puts the engine's verdict back, though
        the row keeps its compound. Otherwise nothing would hold it any more:
        the promoted entry leaves the list (mascope#3808). A level with no
        tier, as an imported row can carry, is a verdict too."""
        m0_id = curated_run["m0_id"]
        async with async_session_factory() as session:
            row = await session.get(PeakAssignment, m0_id)
            row.engine_tier, row.engine_level = verdict
            await session.commit()
        first = (
            _hand_line(curated_run)
            if first_edit == "its_own_isotope"
            else {
                "action": "set_assignment",
                "assigned_formula": "C3H8O3",
                "ionization_mechanism_id": curated_run["mechanism_id"],
                "fit_score": 0.95,
            }
        )
        await _edit(editor_client, curated_run, m0_id, first)
        await _edit(editor_client, curated_run, m0_id, _glucose_m0(curated_run))
        row = await _row(async_session_factory, m0_id)
        assert (row.role, row.engine_tier, row.engine_level) == ("M0", None, None)
        index = _engine_winner_index(row)
        assert index > 0

        await _edit(
            editor_client,
            curated_run,
            m0_id,
            {"action": "promote_alternative", "alternative_index": index},
        )
        row = await _row(async_session_factory, m0_id)
        assert (row.role, row.assigned_formula) == ("M0", "C6H12O6")
        assert (row.engine_tier, row.engine_level) == verdict
        assert _engine_winner_index(row) is None

    @pytest.mark.asyncio
    async def test_an_engine_alternative_of_the_same_compound_leaves_it_standing(
        self, editor_client, curated_run, async_session_factory
    ):
        """The engine's runner-up of the row's own formula and adduct carries
        no verdict, so promoting it keeps the one the row holds."""
        m0_id = curated_run["m0_id"]
        async with async_session_factory() as session:
            row = await session.get(PeakAssignment, m0_id)
            row.alternatives = [
                *row.alternatives,
                _alternative(
                    curated_run["mechanism_id"],
                    assigned_formula="C6H12O6",
                    ion_formula="C6H13O6+",
                    isotope_label="M0",
                    fit_score=0.9,
                ),
            ]
            await session.commit()

        await _edit(
            editor_client,
            curated_run,
            m0_id,
            {"action": "promote_alternative", "alternative_index": 1},
        )
        row = await _row(async_session_factory, m0_id)
        assert (row.role, row.assigned_formula, row.fit_score) == (
            "M0",
            "C6H12O6",
            0.9,
        )
        assert (row.engine_tier, row.engine_level) == ("candidate", "4b")

    @pytest.mark.asyncio
    async def test_an_archived_winner_of_another_compound_brings_it_back(
        self, editor_client, curated_run, async_session_factory
    ):
        """Not the head of the list, so a hand assignment and no undo: the
        row changes compound and takes the winner's verdict, as before."""
        m0_id = curated_run["m0_id"]
        for formula in ("C3H8O3", "C5H10O5"):
            await _edit(
                editor_client,
                curated_run,
                m0_id,
                {
                    "action": "set_assignment",
                    "assigned_formula": formula,
                    "ionization_mechanism_id": curated_run["mechanism_id"],
                    "fit_score": 0.95,
                },
            )
        row = await _row(async_session_factory, m0_id)
        index = _engine_winner_index(row)
        assert index > 0

        await _edit(
            editor_client,
            curated_run,
            m0_id,
            {"action": "promote_alternative", "alternative_index": index},
        )
        row = await _row(async_session_factory, m0_id)
        assert row.assigned_formula == "C6H12O6"
        assert (row.engine_tier, row.engine_level) == ("candidate", "4b")


def _engine_winner_index(row: PeakAssignment) -> int | None:
    """Where the engine's archived winner, the entry with its verdict, sits."""
    return next(
        (
            position
            for position, entry in enumerate(row.alternatives or [])
            if engine_verdict(entry) != (None, None)
        ),
        None,
    )


# ---------------------------------------------------------------------------
# An expected isotope line that is absent (step 3.4e)
# ---------------------------------------------------------------------------

#: A bromine compound under the fixture's protonating mechanism: its 81Br line,
#: two mass units up, is 97% of its own, and its 13C lines 6.5 and 6.4%.
BROMO = {"assigned_formula": "C6H11BrO5", "ion_formula": "C6H12BrO5+"}

#: The gate a rule-set-11 run asked its own rows' lines at: a 5 ppm window, a
#: 1% floor, an expected signal-to-noise of 3 (a share of 10% on a peak with
#: none), on an Orbitrap.
ORBITRAP_GATE = LineGate(5.0, 0.01, 3.0, DETECT_DEFAULT, 0.1, False)


def _bromo_line(label: str) -> float:
    mzs, _, labels = predicted_envelope(BROMO["ion_formula"], 0.01, None)
    return float(mzs[list(labels).index(label)])


class _Spectrum:
    """The sample's peaks as the curation path reads them, handed in.

    Each read records the axis shift and the labelled purity it was read
    under, which the run's own read is made at.
    """

    def __init__(self):
        self.peaks: list[tuple] = []
        self.reads: list[dict] = []
        self.fails = False

    def load(self, sample):
        self.reads.append(
            {
                "sample_item_id": sample.sample_item_id,
                "shift": current_mz_shift(),
                "purity": label_purity("^N"),
            }
        )
        if self.fails:
            raise OSError("the peak store is gone")
        return pd.DataFrame(
            self.peaks,
            columns=["sample_peak_id", "mz", "intensity", "signal_to_noise"],
        )


def _bromo_peaks(*, br81: bool = True, br81_peak: str = "cur-2") -> list[tuple]:
    """Every line of the bromine compound on the blank row's peak, `cur-3`.

    The 81Br line sits on the isotopologue row's peak, `cur-2`, by default, so
    a read that took every row of the run for an artifact's would find none.
    """
    peaks = [
        ("cur-3", _bromo_line("M0"), 1000.0, 100.0),
        ("cur-4", _bromo_line("13C"), 65.0, 6.5),
        ("cur-5", _bromo_line("13C+81Br"), 63.0, 6.3),
        ("cur-high", 400.0, 30.0, 3.0),
    ]
    if br81:
        peaks.append((br81_peak, _bromo_line("81Br"), 970.0, 97.0))
    return peaks


@pytest_asyncio.fixture
async def asks_lines(curated_run, async_session_factory, monkeypatch):
    """The run asked its rows' lines, and the sample's peaks are the test's."""
    async with async_session_factory() as session:
        run = await session.get(PeakAssignmentRun, curated_run["run_id"])
        run.config = {
            **run.config,
            "tiering": {
                "version": 11,
                "absent_line": {"spectrum": True, **ORBITRAP_GATE.record()},
            },
        }
        await session.commit()

    spectrum = _Spectrum()

    async def no_resolution(sample):
        return None

    monkeypatch.setattr(curation, "load_sample_peaks", spectrum.load)
    monkeypatch.setattr(sample_inputs, "_resolution_of", no_resolution)
    return spectrum


async def _set_run(async_session_factory, run_id: str, **fields):
    async with async_session_factory() as session:
        run = await session.get(PeakAssignmentRun, run_id)
        for key, value in fields.items():
            setattr(run, key, value)
        await session.commit()


def _assign_bromo(data: dict, **overrides) -> dict:
    return {
        "action": "set_assignment",
        **BROMO,
        "ionization_mechanism_id": data["mechanism_id"],
        "isotope_label": "M0",
        "fit_score": 0.99,
        "mz_error_ppm": 0.3,
        **overrides,
    }


@pytest.mark.asyncio
async def test_a_hand_assignment_runs_the_person_s_choice_path(
    editor_client, curated_run, asks_lines, monkeypatch
):
    """The hand assignment is the stage list's PERSONS_CHOICE path, which the
    batch's *Use this* runs too (``test_batch_curation_api``): every stage,
    with the person's formula proposed and the spectrum's rules asked."""
    from mascope_backend.api.new.peak_assignments import pipeline

    passes = []
    run_stages = pipeline.run_stages

    async def recording(ctx):
        passes.append(ctx)
        return await run_stages(ctx)

    monkeypatch.setattr(curation, "run_stages", recording)
    asks_lines.peaks = _bromo_peaks()
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )

    assert response.status_code == 200
    (ctx,) = passes
    assert ctx.path is pipeline.PERSONS_CHOICE
    assert ctx.path.rules is pipeline.Rules.SPECTRUM
    assert ctx.ran == list(pipeline.STAGES)


@pytest.mark.asyncio
async def test_a_hand_assignment_is_tiered_on_the_evidence_it_stores(
    editor_client, curated_run, async_session_factory, monkeypatch
):
    """The context's windows are the run's matrix prior, which a person's
    choice is not asked (decision MAS-979): its tier is the one the evidence
    it stores earns. C10H4O2, H/C 0.4, sits outside ambient air's windows,
    whose grade would hold it below this run's candidate band."""
    from mascope_backend.api.new.peak_assignments import pipeline, stage_resolve
    from mascope_backend.api.new.peak_assignments.profiles import NamedContext

    async def ambient_air(sample_batch_id, session=None):
        return NamedContext(batch="ambient-air")

    passes = []
    run_stages = pipeline.run_stages

    async def recording(ctx):
        passes.append(ctx)
        return await run_stages(ctx)

    monkeypatch.setattr(stage_resolve, "named_context_for", ambient_air)
    monkeypatch.setattr(curation, "run_stages", recording)
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C10H4O2",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "ion_formula": "C10H5O2+",
            "fit_score": 0.95,
            "mz_error_ppm": 0.4,
        },
    )

    assert response.status_code == 200
    (ctx,) = passes
    assert ctx.resolved_profile.context.name == "ambient-air"
    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.provenance["evidence"] == pytest.approx(0.95)
    assert row.tier == "assigned"  # 0.95 clears this run's 0.9 band


@pytest.mark.asyncio
async def test_a_hand_assignment_whose_81br_line_is_absent_is_held_at_candidate(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """Asked as the run asked its own rows: whoever named the formula, the
    spectrum holds the same lines. 0.99 clears the run's 0.9 band; the missing
    81Br line, almost as tall as the row's own, takes the top tier."""
    asks_lines.peaks = _bromo_peaks(br81=False)
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )

    assert response.status_code == 200
    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.tier == "candidate"
    (reason,) = row.provenance["tier_reasons"]
    assert (reason["rule"], reason["line"], reason["caps"]) == (
        "absent_line",
        "81Br",
        True,
    )
    record = row.provenance["predicted_envelope"]
    assert {line["line"]: line["state"] for line in record["lines"]} == {
        "13C": "found",
        "81Br": "absent",
        "13C+81Br": "found",
    }
    assert record["detect_snr"] == 3.0
    # The record the detail serves is the one the response carries.
    assert response.json()["data"][0]["provenance"]["predicted_envelope"] == record
    assert (
        "Its 81Br isotope is not in the spectrum, which holds it at candidate at most."
        in response.json()["message"]
    )
    assert asks_lines.reads[0]["sample_item_id"] == curated_run["sample_item_id"]
    # The rest of the hand row's record is as an edit writes it.
    assert row.provenance["manual"]["scored_by"] == "composition_search"


@pytest.mark.asyncio
async def test_a_hand_assignment_whose_lines_are_there_keeps_its_tier(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """And lists no reason: the one a hand row can list is a missing line.

    The 81Br line is on the isotopologue row's peak, which is no artifact's.
    """
    asks_lines.peaks = _bromo_peaks()
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.tier == "assigned"
    assert "tier_reasons" not in row.provenance
    br81 = next(
        line
        for line in row.provenance["predicted_envelope"]["lines"]
        if line["line"] == "81Br"
    )
    assert (br81["state"], br81["peak_id"]) == ("found", "cur-2")
    assert "isotope is not in the spectrum" not in response.json()["message"]


@pytest.mark.asyncio
async def test_a_promoted_runner_up_is_asked_too(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The other hand action. Under bands the 0.62 runner-up clears, its 13C
    line, 7.6% of its own at a signal-to-noise of 100, is asked and missing."""
    await _set_run(
        async_session_factory,
        curated_run["run_id"],
        tier_bands={"assigned": 0.5, "candidate": 0.2},
    )
    asks_lines.peaks = [("cur-1", 181.10705, 1000.0, 100.0), ("cur-high", 400.0, 1, 1)]
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )

    assert response.status_code == 200
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.assigned_formula == "C7H16O5"
    assert row.tier == "candidate"
    assert [reason["line"] for reason in row.provenance["tier_reasons"]] == ["13C"]


@pytest.mark.asyncio
async def test_a_hand_row_its_evidence_puts_lower_keeps_that_tier(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The rule holds a row at candidate at most and never lifts one: a fit
    under the run's candidate band stays below it, and still says why."""
    asks_lines.peaks = _bromo_peaks(br81=False)
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run, fit_score=0.2),
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.tier == "below_assignability"
    assert [r["rule"] for r in row.provenance["tier_reasons"]] == ["absent_line"]


@pytest.mark.asyncio
async def test_a_window_only_the_runs_artifact_row_holds_is_not_tested(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """An artifact confirms no line and refutes none, on a hand row as on the
    run's own: the 81Br window holds only a peak the run claimed as ringing."""
    async with async_session_factory() as session:
        session.add(
            PeakAssignment(
                peak_assignment_id=gen_id(32),
                peak_assignment_run_id=curated_run["run_id"],
                sample_item_id=curated_run["sample_item_id"],
                sample_peak_id="cur-lobe",
                sample_peak_mz=_bromo_line("81Br"),
                sample_peak_intensity=40.0,
                role="artifact",
                source="artifact",
                tier="unassigned",
            )
        )
        await session.commit()
    asks_lines.peaks = _bromo_peaks(br81=True, br81_peak="cur-lobe")

    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.tier == "assigned"
    br81 = next(
        line
        for line in row.provenance["predicted_envelope"]["lines"]
        if line["line"] == "81Br"
    )
    assert (br81["state"], br81["untestable"]) == ("untestable", "artifact")
    # Named, and capping nothing: the row keeps its tier on it (MAS-1288).
    (reason,) = row.provenance["tier_reasons"]
    assert (reason["rule"], reason["caps"]) == ("unread_line", False)


@pytest.mark.asyncio
async def test_another_runs_artifact_rows_are_not_this_runs(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """What the run claimed as an artifact is the run's: a peak another run of
    the sample set aside is a line here."""
    other_run = gen_id()
    async with async_session_factory() as session:
        session.add(
            PeakAssignmentRun(
                peak_assignment_run_id=other_run,
                sample_item_id=curated_run["sample_item_id"],
                engine_version="0.1.0-test",
                status="completed",
                config={},
            )
        )
        await session.flush()
        session.add(
            PeakAssignment(
                peak_assignment_id=gen_id(32),
                peak_assignment_run_id=other_run,
                sample_item_id=curated_run["sample_item_id"],
                sample_peak_id="cur-2",
                sample_peak_mz=_bromo_line("81Br"),
                sample_peak_intensity=970.0,
                role="artifact",
                source="artifact",
                tier="unassigned",
            )
        )
        await session.commit()
    asks_lines.peaks = _bromo_peaks()
    try:
        await editor_client.patch(
            _url(curated_run, curated_run["blank_id"]),
            json=_assign_bromo(curated_run),
        )
        row = await _row(async_session_factory, curated_run["blank_id"])
        br81 = next(
            line
            for line in row.provenance["predicted_envelope"]["lines"]
            if line["line"] == "81Br"
        )
        assert (br81["state"], br81["peak_id"]) == ("found", "cur-2")
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(PeakAssignmentRun).where(
                    PeakAssignmentRun.peak_assignment_run_id == other_run
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_a_peak_with_no_signal_to_noise_is_asked_from_the_runs_share(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The share the run recorded, not the fit's constant as it reads today:
    from 5% the 13C lines at 6.5 and 6.4% are asked, which 10% would leave."""
    async with async_session_factory() as session:
        run = await session.get(PeakAssignmentRun, curated_run["run_id"])
        gate = replace(ORBITRAP_GATE, rel_detect_no_snr=0.05)
        run.config = {
            **run.config,
            "tiering": {
                "version": 11,
                "absent_line": {"spectrum": True, **gate.record()},
            },
        }
        await session.commit()
    asks_lines.peaks = [
        ("cur-3", _bromo_line("M0"), 1000.0, None),
        ("cur-2", _bromo_line("81Br"), 970.0, None),
        ("cur-high", 400.0, 30.0, None),
    ]
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    record = row.provenance["predicted_envelope"]
    assert record["asks_share"] == 0.05
    assert {line["line"]: line["state"] for line in record["lines"]} == {
        "13C": "absent",
        "81Br": "found",
        "13C+81Br": "absent",
    }
    # MAS-1368: a hand M0's record names the lines the gate left from 0.1 %
    # of M0, counts those under it, and holds the pattern's total, as the
    # run's own rows do. Each line left out adds less than 0.1 % to the total.
    assert record["not_asked"]
    assert all(0.001 <= line["predicted_share"] < 0.05 for line in record["not_asked"])
    named = (
        1.0
        + sum(line["predicted_share"] for line in record["lines"])
        + sum(line["predicted_share"] for line in record["not_asked"])
    )
    left_out = record["not_asked_left_out"]
    assert (
        named - 1e-5 <= record["pattern_share_total"] <= named + 0.001 * left_out + 1e-5
    )
    assert row.tier == "candidate"
    assert [reason["line"] for reason in row.provenance["tier_reasons"]] == ["13C"]


@pytest.mark.asyncio
async def test_a_run_that_asked_no_line_asks_none_of_its_hand_assignments(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """A run tiered before rule set 11 records no gate: its hand rows are tiered
    on their band alone, as before, and the sample's peaks are not read."""
    await _set_run(async_session_factory, curated_run["run_id"], config={})
    asks_lines.peaks = _bromo_peaks(br81=False)
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.tier == "assigned"
    assert "predicted_envelope" not in row.provenance
    assert asks_lines.reads == []


@pytest.mark.asyncio
async def test_an_imported_runs_configuration_is_its_engines_own(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """Even one that names a gate: an import's configuration is opaque."""
    await _set_run(async_session_factory, curated_run["run_id"], engine="outside")
    asks_lines.peaks = _bromo_peaks(br81=False)
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.tier == "assigned"
    assert asks_lines.reads == []


@pytest.mark.asyncio
async def test_an_isotope_line_by_hand_stores_the_line_as_its_ion(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The hit names its ion at the monoisotopic line; the row stores the line
    it was read at, as an untargeted run's line does, so the batch fold does
    not read a hand line as the monoisotopic ion at the line's m/z
    (mascope#3661)."""
    asks_lines.peaks = _bromo_peaks(br81=False)
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(
            curated_run, isotope_label="M+2", isotope_formula="[81Br]C6H12O5+"
        ),
    )
    assert response.status_code == 200, response.text

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert (row.role, row.isotope_label) == ("iso_child", "M+2")
    assert row.ion_formula == "[81Br]C6H12O5+"
    assert row.isotope_formula == "[81Br]C6H12O5+"
    assert row.owner_peak_assignment_id is None


@pytest.mark.asyncio
async def test_an_isotope_line_by_hand_with_no_line_formula_names_no_ion(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """Without the line's formula the row stores no ion: the monoisotopic one
    would name the wrong ion at the line's m/z."""
    asks_lines.peaks = _bromo_peaks(br81=False)
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run, isotope_label="M+2"),
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.role == "iso_child"
    assert row.ion_formula is None


@pytest.mark.asyncio
async def test_a_main_line_by_hand_keeps_the_hit_s_ion(
    editor_client, curated_run, asks_lines, async_session_factory
):
    asks_lines.peaks = _bromo_peaks(br81=False)
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run, isotope_formula="C6H12BrO5+"),
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.role == "M0"
    assert row.ion_formula == "C6H12BrO5+"


async def _promote_isotope(client, factory, data: dict, **fields):
    """Promote a runner-up read at an isotope of a compound the run holds no M0
    of, and return the response."""
    async with factory() as session:
        row = await session.get(PeakAssignment, data["m0_id"])
        row.alternatives = [
            _alternative(
                data["mechanism_id"],
                **{
                    "assigned_formula": "C6H11BrO5",
                    "ion_formula": "C6H12BrO5+",
                    "isotope_label": "M+2",
                    **fields,
                },
            )
        ]
        await session.commit()
    return await client.patch(
        _url(data, data["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )


_ION_NOT_NAMED = "The isotope's formula was not recorded, so the peak names no ion."


@pytest.mark.asyncio
async def test_a_runner_up_promoted_at_an_isotope_stores_it_as_its_ion(
    editor_client, curated_run, async_session_factory
):
    """As `set_assignment` does: the entry's ion names the monoisotopic peak,
    and the row names no owner the batch fold could read it through
    (mascope#3682). The undo puts the displaced winner back with its own ion."""
    response = await _promote_isotope(
        editor_client,
        async_session_factory,
        curated_run,
        isotope_formula="[81Br]C6H12O5+",
    )
    assert response.status_code == 200, response.text
    assert _ION_NOT_NAMED not in response.json()["message"]

    row = await _row(async_session_factory, curated_run["m0_id"])
    assert (row.role, row.isotope_label) == ("iso_child", "M+2")
    assert row.ion_formula == "[81Br]C6H12O5+"
    assert row.isotope_formula == "[81Br]C6H12O5+"
    assert row.owner_peak_assignment_id is None

    undo = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C6H12O6",
        },
    )
    assert undo.status_code == 200, undo.text
    assert _ION_NOT_NAMED not in undo.json()["message"]
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert (row.role, row.assigned_formula) == ("M0", "C6H12O6")
    assert row.ion_formula == "C6H13O6+"
    assert row.isotope_formula is None


@pytest.mark.asyncio
async def test_a_runner_up_at_an_isotope_with_no_formula_of_it_stores_no_ion(
    editor_client, curated_run, async_session_factory
):
    """A run from before the engine recorded it: its ion is the monoisotopic
    one, and the label does not say which isotope the peak is."""
    response = await _promote_isotope(editor_client, async_session_factory, curated_run)
    assert response.status_code == 200, response.text
    assert _ION_NOT_NAMED in response.json()["message"]

    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.role == "iso_child"
    assert row.ion_formula is None
    assert row.isotope_formula is None


@pytest.mark.asyncio
async def test_a_runner_up_whose_ion_names_its_isotope_keeps_it(
    editor_client, curated_run, async_session_factory
):
    """The untargeted stage and an envelope claim name the isotope in the ion
    and write no separate formula: that ion is the isotope's own."""
    response = await _promote_isotope(
        editor_client,
        async_session_factory,
        curated_run,
        isotope_label="81Br",
        ion_formula="[81Br]C6H12O5+",
    )
    assert response.status_code == 200, response.text
    assert _ION_NOT_NAMED not in response.json()["message"]

    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.role == "iso_child"
    assert row.ion_formula == "[81Br]C6H12O5+"


@pytest.mark.asyncio
async def test_a_runner_up_whose_ion_is_marked_unnamed_stores_no_ion(
    editor_client, curated_run, async_session_factory
):
    """The finder writes `[]` before an ion whose isotope it could not name."""
    response = await _promote_isotope(
        editor_client,
        async_session_factory,
        curated_run,
        isotope_label="14N",
        ion_formula="[]C6H12NO5+",
    )
    assert response.status_code == 200, response.text
    assert _ION_NOT_NAMED in response.json()["message"]

    row = await _row(async_session_factory, curated_run["m0_id"])
    assert (row.role, row.ion_formula) == ("iso_child", None)


async def _edit_and_undo_child(client, data: dict):
    """Assign another formula to the run's isotope row, then undo it."""
    edit = await client.patch(
        _url(data, data["child_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C7H16O5",
            "ion_formula": "C7H17O5+",
            "ionization_mechanism_id": data["mechanism_id"],
            "fit_score": 0.6,
        },
    )
    assert edit.status_code == 200, edit.text
    return await _use_glucose(client, data)


async def _use_glucose(client, data: dict):
    undo = await client.patch(
        _url(data, data["child_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C6H12O6",
        },
    )
    assert undo.status_code == 200, undo.text
    return undo


@pytest.mark.asyncio
@pytest.mark.parametrize("isotope_formula", [None, "[13C]C5H13O6+"])
async def test_the_undo_of_a_linked_isotope_row_keeps_the_ion_it_had(
    editor_client, curated_run, async_session_factory, isotope_formula
):
    """A run's isotope row stores the monoisotopic ion and is read through its
    owner. Undo links it again, so it gets that ion back, as the batch's other
    samples have it. The second undo restores what the first one wrote."""
    async with async_session_factory() as session:
        child = await session.get(PeakAssignment, curated_run["child_id"])
        child.isotope_formula = isotope_formula
        await session.commit()

    for _ in range(2):
        undo = await _edit_and_undo_child(editor_client, curated_run)
        assert _ION_NOT_NAMED not in undo.json()["message"]
        row = await _row(async_session_factory, curated_run["child_id"])
        assert row.owner_peak_assignment_id == curated_run["m0_id"]
        assert (row.role, row.isotope_label) == ("iso_child", "M+1")
        assert row.ion_formula == "C6H13O6+"
        assert row.isotope_formula == isotope_formula
        assert undo.json()["data"][0]["ion_formula"] == "C6H13O6+"


@pytest.mark.asyncio
@pytest.mark.parametrize("isotope_formula", [None, "[13C]C5H13O6+"])
async def test_the_undo_of_an_isotope_row_whose_m0_is_gone_names_the_isotope(
    editor_client, curated_run, async_session_factory, isotope_formula
):
    """With no owner the fold reads the row by its ion, so the monoisotopic ion
    does not come back."""
    async with async_session_factory() as session:
        child = await session.get(PeakAssignment, curated_run["child_id"])
        child.isotope_formula = isotope_formula
        child.owner_peak_assignment_id = None
        m0 = await session.get(PeakAssignment, curated_run["m0_id"])
        m0.assigned_formula, m0.ion_formula = "C7H16O5", "C7H17O5+"
        await session.commit()

    undo = await _edit_and_undo_child(editor_client, curated_run)
    assert (_ION_NOT_NAMED in undo.json()["message"]) == (isotope_formula is None)
    row = await _row(async_session_factory, curated_run["child_id"])
    assert row.owner_peak_assignment_id is None
    assert row.ion_formula == isotope_formula


@pytest.mark.asyncio
@pytest.mark.parametrize("isotope_formula", [None, "[13C]C5H13O6+"])
async def test_a_linked_runner_up_is_not_given_the_monoisotopic_ion(
    editor_client, curated_run, async_session_factory, isotope_formula
):
    """Only a winner put back has an ion to keep: a run's runner-up stores its
    isotope's formula, or no ion, linked or not."""
    async with async_session_factory() as session:
        child = await session.get(PeakAssignment, curated_run["child_id"])
        child.assigned_formula, child.owner_peak_assignment_id = "C7H16O5", None
        child.alternatives = [
            _alternative(
                curated_run["mechanism_id"],
                assigned_formula="C6H12O6",
                ion_formula="C6H13O6+",
                isotope_label="M+1",
                isotope_formula=isotope_formula,
            )
        ]
        await session.commit()

    use = await _use_glucose(editor_client, curated_run)
    assert (_ION_NOT_NAMED in use.json()["message"]) == (isotope_formula is None)
    row = await _row(async_session_factory, curated_run["child_id"])
    assert row.owner_peak_assignment_id == curated_run["m0_id"]
    assert row.ion_formula == isotope_formula


@pytest.mark.asyncio
async def test_a_promoted_main_peak_with_no_ion_says_nothing_of_an_isotope(
    editor_client, curated_run, async_session_factory
):
    response = await _promote_isotope(
        editor_client,
        async_session_factory,
        curated_run,
        isotope_label="M0",
        ion_formula=None,
    )
    assert response.status_code == 200, response.text
    assert _ION_NOT_NAMED not in response.json()["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("length", "status"), [(256, 200), (257, 422)])
async def test_a_promoted_isotopes_formula_is_held_to_its_column(
    editor_client, curated_run, async_session_factory, length, status
):
    line = "[81Br]".ljust(length, "C")
    response = await _promote_isotope(
        editor_client, async_session_factory, curated_run, isotope_formula=line
    )
    assert response.status_code == status, response.text
    row = await _row(async_session_factory, curated_run["m0_id"])
    assert row.ion_formula == (line if status == 200 else "C6H13O6+")


@pytest.mark.asyncio
async def test_an_isotopologue_by_hand_is_not_asked(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The rule reads a formula's lines from its main one, and a hand
    isotopologue has no M0 on the run."""
    asks_lines.peaks = _bromo_peaks(br81=False)
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run, isotope_label="M+1"),
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.role == "iso_child"
    assert asks_lines.reads == []
    assert "predicted_envelope" not in row.provenance


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ppm", "da"), [(25.0, None), (None, 0.35)], ids=["relative", "absolute"]
)
async def test_a_decoy_run_reads_its_peaks_where_it_read_them(
    editor_client,
    curated_run,
    asks_lines,
    async_session_factory,
    monkeypatch,
    ppm,
    da,
):
    """On the decoy's shifted axis, at the setup's labelled purity: the run's
    own read, so its lines are where the run looked for them."""
    async with async_session_factory() as session:
        run = await session.get(PeakAssignmentRun, curated_run["run_id"])
        run.config = {
            **run.config,
            "decoy": {"mz_shift_ppm": ppm, "mz_shift_da": da},
        }
        await session.commit()

    async def purity(sample_item_id):
        return 0.9

    monkeypatch.setattr(curation, "sample_label_purity", purity)
    asks_lines.peaks = _bromo_peaks()
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )

    (read,) = asks_lines.reads
    assert (read["shift"].ppm, read["shift"].da) == (ppm or 0.0, da or 0.0)
    assert read["purity"] == 0.9


@pytest.mark.asyncio
async def test_unreadable_peaks_leave_the_edit_standing_and_say_so(
    editor_client, curated_run, asks_lines, async_session_factory
):
    asks_lines.fails = True
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )

    assert response.status_code == 200
    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.assigned_formula == "C6H11BrO5"
    assert row.tier == "assigned"
    assert "predicted_envelope" not in row.provenance
    assert (
        "Its isotopes were not checked: the sample's peaks could not be read."
        in response.json()["message"]
    )


@pytest.mark.asyncio
async def test_the_window_follows_the_hand_rows_own_mass_error(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """Two lines of one ion are one measurement of one axis: a row read 4 ppm
    off finds its 81Br line 8 ppm off, outside the window about the line but
    inside the one its own error moves there."""
    peaks = _bromo_peaks(br81=False)
    peaks.append(("cur-2", _bromo_line("81Br") * (1 + 8e-6), 970.0, 97.0))
    asks_lines.peaks = peaks
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run, mz_error_ppm=4.0),
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.tier == "assigned"
    br81 = next(
        line
        for line in row.provenance["predicted_envelope"]["lines"]
        if line["line"] == "81Br"
    )
    # Read against the row's own peak as the run recorded it, 42 counts.
    assert br81["observed_share"] == pytest.approx(970.0 / 42.0)


@pytest.mark.asyncio
async def test_the_files_resolving_power_shapes_the_prediction(
    editor_client, curated_run, asks_lines, async_session_factory, monkeypatch
):
    """At a resolving power of 5000 the 18O line is one peak with the 81Br
    line, whose predicted share then holds both, and the 13C2, 13C+17O and
    13C+2H lines the same peak holds (mascope#3024)."""

    async def tof_resolution(sample):
        return lambda mz: 5000.0

    monkeypatch.setattr(sample_inputs, "_resolution_of", tof_resolution)
    asks_lines.peaks = _bromo_peaks()
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    br81 = next(
        line
        for line in row.provenance["predicted_envelope"]["lines"]
        if line["line"] == "81Br"
    )
    assert br81["predicted_share"] == pytest.approx(0.9851, abs=1e-4)


# ---------------------------------------------------------------------------
# An isotope line assigned by hand, and the run's M0 it folds under (MAS-1317)
# ---------------------------------------------------------------------------

#: The level the fixture's M0 is given here, so a line that shows it is told
#: from one that shows the level of a line with no M0 (5a).
M0_LEVEL = {"level": "3a", "evidence": "a test's M0 level", "lift": "a test's lift"}


async def _give_m0_a_level(async_session_factory, data: dict) -> None:
    async with async_session_factory() as session:
        m0 = await session.get(PeakAssignment, data["m0_id"])
        m0.provenance = {**m0.provenance, "identification_level": dict(M0_LEVEL)}
        m0.level = M0_LEVEL["level"]
        await session.commit()


def _hand_line(data: dict, formula: str = "C6H12O6", **overrides) -> dict:
    """A hand M+1 of a formula under the fixture's adduct. Its fit sits between
    the run's bands, so the hand path tiers it 'candidate' while the M0 it is
    linked under is 'assigned'."""
    return {
        "action": "set_assignment",
        "assigned_formula": formula,
        "ionization_mechanism_id": data["mechanism_id"],
        "isotope_label": "M+1",
        "isotope_formula": f"[13C]{formula}",
        "fit_score": 0.62,
        **overrides,
    }


async def _add_row(async_session_factory, data: dict, peak: str, **fields) -> str:
    row_id = gen_id(32)
    async with async_session_factory() as session:
        session.add(
            PeakAssignment(
                peak_assignment_id=row_id,
                peak_assignment_run_id=data["run_id"],
                sample_item_id=data["sample_item_id"],
                sample_peak_id=peak,
                sample_peak_intensity=80.0,
                **{
                    "sample_peak_mz": 300.25,
                    "role": "unassigned",
                    "tier": "unassigned",
                    **fields,
                },
            )
        )
        await session.commit()
    return row_id


@pytest.mark.asyncio
async def test_a_hand_line_folds_under_the_runs_m0_of_its_compound(
    editor_client, curated_run, async_session_factory
):
    """MAS-1312's option D: the run holds the M0 of the formula and adduct, so
    the line is that M0's, shows its level, and keeps the tier the hand path
    gave it."""
    await _give_m0_a_level(async_session_factory, curated_run)

    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]), json=_hand_line(curated_run)
    )
    assert response.status_code == 200, response.text

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.role == "iso_child"
    assert row.owner_peak_assignment_id == curated_run["m0_id"]
    assert row.level == "3a"
    level = row.provenance["identification_level"]
    assert level["inherited_from"] == curated_run["m0_id"]
    assert level["evidence"] == M0_LEVEL["evidence"]
    assert row.tier == "candidate"
    assert (
        response.json()["data"][0]["owner_peak_assignment_id"] == (curated_run["m0_id"])
    )
    assert "Linked under C6H12O6's M0 at m/z 181.0707." in response.json()["message"]


@pytest.mark.asyncio
async def test_a_hand_line_with_no_m0_of_its_compound_stands_on_its_own(
    editor_client, curated_run, async_session_factory
):
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_hand_line(curated_run, formula="C12H22O11"),
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.owner_peak_assignment_id is None
    # A line with no monoisotopic row states no level (MAS-1634).
    assert row.level is None
    assert "No M0 of C12H22O11 in this run" in response.json()["message"]


@pytest.mark.asyncio
async def test_a_hand_line_is_linked_by_its_adduct_as_well_as_its_formula(
    editor_client, curated_run, async_session_factory
):
    """The same formula's M0 under another adduct is another compound's."""
    other = gen_id()
    async with async_session_factory() as session:
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=other,
                ionization_mechanism_polarity="+",
                ionization_mechanism=f"+Na+ ({other})",
            )
        )
        await session.commit()
    try:
        response = await editor_client.patch(
            _url(curated_run, curated_run["blank_id"]),
            json=_hand_line(curated_run, ionization_mechanism_id=other),
        )
        assert response.status_code == 200, response.text
        row = await _row(async_session_factory, curated_run["blank_id"])
        assert row.owner_peak_assignment_id is None
        assert "No M0 of C6H12O6 in this run" in response.json()["message"]
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(PeakAssignment).where(
                    PeakAssignment.peak_assignment_id == curated_run["blank_id"]
                )
            )
            await session.execute(
                delete(IonizationMechanism).where(
                    IonizationMechanism.ionization_mechanism_id == other
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_a_hand_line_with_two_m0_rows_of_its_compound_is_left_on_its_own(
    editor_client, curated_run, async_session_factory
):
    """Which of two M0 rows a line is of, the run cannot say."""
    await _add_row(
        async_session_factory,
        curated_run,
        "cur-4",
        role="M0",
        tier="assigned",
        assigned_formula="C6H12O6",
        ion_formula="C6H13O6+",
        ionization_mechanism_id=curated_run["mechanism_id"],
        isotope_label="M0",
        source="database",
    )

    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]), json=_hand_line(curated_run)
    )

    row = await _row(async_session_factory, curated_run["blank_id"])
    assert row.owner_peak_assignment_id is None
    assert "2 M0 rows of C6H12O6, left on its own." in response.json()["message"]


@pytest.mark.asyncio
async def test_overriding_the_m0_detaches_a_hand_line_and_the_undo_links_it_again(
    editor_client, curated_run, async_session_factory
):
    """A person's choice is never undone as a side effect: the hand line keeps
    its formula and stands on its own, while the run's own line is demoted and
    archived as before. Committing the M0 back restores the run's line and
    links the hand line under it again."""
    await _give_m0_a_level(async_session_factory, curated_run)
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]), json=_hand_line(curated_run)
    )

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    assert response.status_code == 200, response.text
    message = response.json()["message"]
    assert (
        "1 isotope peak of 'C6H12O6', at m/z 182.0741, demoted to unassigned."
        in message
    )
    assert (
        "1 isotope peak of C6H12O6 assigned by hand, at m/z 250.5000, detached"
        in message
    )
    returned = [record["peak_assignment_id"] for record in response.json()["data"]]
    assert curated_run["blank_id"] in returned

    line = await _row(async_session_factory, curated_run["blank_id"])
    assert line.role == "iso_child"
    assert line.assigned_formula == "C6H12O6"
    assert line.owner_peak_assignment_id is None
    assert line.level is None
    assert line.provenance["manual"]["action"] == "set_assignment"
    assert line.provenance["manual"]["detached_from"] == curated_run["m0_id"]
    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.role == "unassigned"
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    archived = [
        entry["peak_assignment_id"] for entry in m0.provenance["manual"]["demoted"]
    ]
    assert archived == [curated_run["child_id"]]

    undo = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C6H12O6",
        },
    )
    assert undo.status_code == 200, undo.text
    assert (
        "1 isotope peak assigned by hand linked under it, at m/z 250.5000."
        in (undo.json()["message"])
    )
    returned = [record["peak_assignment_id"] for record in undo.json()["data"]]
    assert curated_run["blank_id"] in returned
    child = await _row(async_session_factory, curated_run["child_id"])
    assert (child.role, child.owner_peak_assignment_id) == (
        "iso_child",
        curated_run["m0_id"],
    )
    line = await _row(async_session_factory, curated_run["blank_id"])
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert line.owner_peak_assignment_id == curated_run["m0_id"]
    assert line.level == m0.level
    assert (
        line.provenance["identification_level"]["inherited_from"]
        == (curated_run["m0_id"])
    )


@pytest.mark.asyncio
async def test_a_hand_line_promoted_back_from_its_alternatives_is_detached_too(
    editor_client, curated_run, async_session_factory
):
    """A line a person promoted back from its own row's alternatives is that
    person's choice as much as one they typed: its M0's override detaches it,
    and the undo links it again."""
    blank = _url(curated_run, curated_run["blank_id"])
    await editor_client.patch(blank, json=_hand_line(curated_run))
    # Re-read twice, the first reading is second among the alternatives.
    # Promoting the newest would undo the last edit; this one is a new choice.
    await editor_client.patch(blank, json=_hand_line(curated_run, formula="C12H22O11"))
    await editor_client.patch(blank, json=_hand_line(curated_run, formula="C3H8O3"))
    response = await editor_client.patch(
        blank,
        json={
            "action": "promote_alternative",
            "alternative_index": 1,
            "expected_formula": "C6H12O6",
        },
    )
    assert response.status_code == 200, response.text
    line = await _row(async_session_factory, curated_run["blank_id"])
    assert line.provenance["manual"]["action"] == "promote_alternative"
    assert (line.role, line.owner_peak_assignment_id) == (
        "iso_child",
        curated_run["m0_id"],
    )

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    assert response.status_code == 200, response.text
    assert "assigned by hand, at m/z 250.5000, detached" in response.json()["message"]
    line = await _row(async_session_factory, curated_run["blank_id"])
    assert line.role == "iso_child"
    assert line.assigned_formula == "C6H12O6"
    assert line.owner_peak_assignment_id is None
    assert line.provenance["manual"]["detached_from"] == curated_run["m0_id"]
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    archived = [
        entry["peak_assignment_id"] for entry in m0.provenance["manual"]["demoted"]
    ]
    assert curated_run["blank_id"] not in archived

    undo = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C6H12O6",
        },
    )
    assert undo.status_code == 200, undo.text
    line = await _row(async_session_factory, curated_run["blank_id"])
    assert line.owner_peak_assignment_id == curated_run["m0_id"]


@pytest.mark.asyncio
async def test_a_hand_m0_takes_the_runs_ownerless_hand_lines_of_its_compound(
    editor_client, curated_run, async_session_factory
):
    """The other direction: the line came first, its M0 second."""
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_hand_line(curated_run, formula="C12H22O11"),
    )
    m0_id = await _add_row(async_session_factory, curated_run, "cur-4")
    # Hand lines of another formula, and of the formula under no adduct: not
    # this compound's.
    hand = {
        "role": "iso_child",
        "tier": "candidate",
        "isotope_label": "M+1",
        "source": "manual",
        "provenance": {"manual": {"action": "set_assignment"}},
    }
    others = [
        await _add_row(
            async_session_factory,
            curated_run,
            "cur-6",
            assigned_formula="C6H12O6",
            ionization_mechanism_id=curated_run["mechanism_id"],
            **hand,
        ),
        await _add_row(
            async_session_factory,
            curated_run,
            "cur-7",
            assigned_formula="C12H22O11",
            **hand,
        ),
    ]

    response = await editor_client.patch(
        _url(curated_run, m0_id),
        json={
            "action": "set_assignment",
            "assigned_formula": "C12H22O11",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "fit_score": 0.95,
        },
    )
    assert response.status_code == 200, response.text

    line = await _row(async_session_factory, curated_run["blank_id"])
    m0 = await _row(async_session_factory, m0_id)
    assert line.owner_peak_assignment_id == m0_id
    assert line.level == m0.level
    assert line.provenance["identification_level"]["inherited_from"] == m0_id
    for other in others:
        assert (
            await _row(async_session_factory, other)
        ).owner_peak_assignment_id is None
    assert (
        "1 isotope peak assigned by hand linked under it"
        in (response.json()["message"])
    )


@pytest.mark.asyncio
async def test_a_second_m0_of_the_compound_takes_no_hand_line(
    editor_client, curated_run, async_session_factory
):
    """The run already holds an M0 of the compound, so a line cannot be told
    to be the new one's."""
    blank = curated_run["blank_id"]
    # Ownerless, as if left so before the run's M0 was there.
    await _add_row(
        async_session_factory,
        curated_run,
        "cur-5",
        role="iso_child",
        tier="candidate",
        assigned_formula="C6H12O6",
        ionization_mechanism_id=curated_run["mechanism_id"],
        isotope_label="M+1",
        source="manual",
        provenance={"manual": {"action": "set_assignment"}},
    )

    response = await editor_client.patch(
        _url(curated_run, blank),
        json={
            "action": "set_assignment",
            "assigned_formula": "C6H12O6",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "fit_score": 0.95,
        },
    )
    assert response.status_code == 200, response.text
    assert "linked under it" not in response.json()["message"]
    async with async_session_factory() as session:
        line = (
            await session.execute(
                select(PeakAssignment).where(
                    PeakAssignment.peak_assignment_run_id == curated_run["run_id"],
                    PeakAssignment.sample_peak_id == "cur-5",
                )
            )
        ).scalar_one()
    assert line.owner_peak_assignment_id is None


@pytest.mark.asyncio
async def test_a_manual_line_no_person_assigned_on_its_own_row_is_demoted(
    editor_client, curated_run, async_session_factory
):
    """A hand line is told by the action on its own row, not by its source: a
    'manual' line that came with its M0's click goes with that M0, and an
    ownerless one is not linked under a new M0."""
    async with async_session_factory() as session:
        child = await session.get(PeakAssignment, curated_run["child_id"])
        child.source = "manual"
        child.provenance = {"manual": {"action": "claim_isotope_peak"}}
        await session.commit()
    stray = await _add_row(
        async_session_factory,
        curated_run,
        "cur-4",
        role="iso_child",
        tier="candidate",
        assigned_formula="C7H16O5",
        ionization_mechanism_id=curated_run["mechanism_id"],
        isotope_label="M+1",
        source="manual",
        provenance={"manual": {"action": "claim_isotope_peak"}},
    )

    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    assert response.status_code == 200, response.text

    child = await _row(async_session_factory, curated_run["child_id"])
    assert child.role == "unassigned"
    assert (await _row(async_session_factory, stray)).owner_peak_assignment_id is None


# ---------------------------------------------------------------------------
# A hand M0 claims the isotope peaks it finds on free rows (MAS-1318)
# ---------------------------------------------------------------------------


def _follows_m0(*, caps: bool) -> dict:
    """The reason a run writes on a line it gives an owner."""
    return {
        "rule": "inherited_from_owner",
        "detail": "an isotopologue of a reading judged on its own monoisotopic row",
        "caps": caps,
    }


async def _at_spectrum_height(async_session_factory, row_id: str) -> None:
    """Give the row the M0 is written on its peak's height in `_bromo_peaks`,
    which the line check reads its lines' shares against."""
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, row_id)
        row.sample_peak_intensity = 1000.0
        await session.commit()


async def _line_row(async_session_factory, data: dict, peak: str, label: str, **fields):
    """A row of the run on the peak a bromine line of the spectrum sits on."""
    return await _add_row(
        async_session_factory,
        data,
        peak,
        sample_peak_mz=_bromo_line(label),
        **fields,
    )


@pytest.mark.asyncio
async def test_a_hand_m0_claims_its_found_lines_on_free_rows(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """MAS-1312's option C: the 13C lines sit on rows the run left unassigned,
    so the hand M0 takes them as a run writes its lines. The 81Br line sits on
    another formula's line, which it names and leaves."""
    asks_lines.peaks = _bromo_peaks()
    await _at_spectrum_height(async_session_factory, curated_run["blank_id"])
    c13 = await _line_row(
        async_session_factory,
        curated_run,
        "cur-4",
        "13C",
        source="untargeted",
        engine_tier="below_assignability",
        alternatives=[{"assigned_formula": "C9H10", "fit_score": 0.1}],
    )
    c13_81br = await _line_row(async_session_factory, curated_run, "cur-5", "13C+81Br")
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )
    assert response.status_code == 200, response.text

    m0 = await _row(async_session_factory, curated_run["blank_id"])
    assert m0.tier == "assigned"
    line = await _row(async_session_factory, c13)
    assert (line.role, line.owner_peak_assignment_id, line.source) == (
        "iso_child",
        curated_run["blank_id"],
        "manual",
    )
    assert line.isotope_label == "13C"
    assert line.assigned_formula == BROMO["assigned_formula"]
    assert line.ion_formula == line.isotope_formula == "[13C]C5H12BrO5+"
    assert line.ionization_mechanism_id == curated_run["mechanism_id"]
    assert line.fit_score == m0.fit_score
    assert line.tier == m0.tier
    assert (line.engine_tier, line.engine_level) == (None, None)
    assert line.level == m0.level
    assert (
        line.provenance["identification_level"]["inherited_from"]
        == curated_run["blank_id"]
    )
    for key in ("plausibility", "evidence", "score_version"):
        assert line.provenance[key] == m0.provenance[key]
    # As a run writes an owned line: it follows an M0 no rule holds down.
    assert line.provenance["tier_reasons"] == [_follows_m0(caps=False)]
    manual = line.provenance["manual"]
    assert manual["action"] == "claim_isotope_peak"
    assert manual["claimed_by"] == curated_run["blank_id"]
    assert manual["at"] == m0.provenance["manual"]["at"]
    # An unassigned row has no winner to archive; its runner-ups stay.
    assert line.alternatives == [{"assigned_formula": "C9H10", "fit_score": 0.1}]
    # The line check's own reading, carried on its record and on the row.
    record = {
        entry["line"]: entry for entry in m0.provenance["predicted_envelope"]["lines"]
    }
    assert line.mz_error_ppm == record["13C"]["mz_error_ppm"]
    assert line.mz_error_ppm == pytest.approx(0.0, abs=1e-3)
    assert line.abundance_error == record["13C"]["abundance_error"]
    assert line.abundance_error == pytest.approx(
        record["13C"]["observed_share"] / record["13C"]["predicted_share"] - 1,
        abs=1e-4,
    )
    second = await _row(async_session_factory, c13_81br)
    assert (second.role, second.owner_peak_assignment_id) == (
        "iso_child",
        curated_run["blank_id"],
    )
    assert second.isotope_label == "13C+81Br"

    held = await _row(async_session_factory, curated_run["child_id"])
    assert (held.assigned_formula, held.owner_peak_assignment_id) == (
        "C6H12O6",
        curated_run["m0_id"],
    )
    message = response.json()["message"]
    assert (
        f"Claimed 2 isotope peaks of it: 13C at m/z {_bromo_line('13C'):.4f}, "
        f"13C+81Br at m/z {_bromo_line('13C+81Br'):.4f}." in message
    )
    assert (
        "81Br isotope found at m/z 182.0741, not claimed: it reads the M+1 isotope peak of "
        "C6H12O6." in message
    )
    returned = [record["peak_assignment_id"] for record in response.json()["data"]]
    assert {c13, c13_81br} <= set(returned)


@pytest.mark.asyncio
async def test_a_line_on_a_row_someone_decided_is_named_not_claimed(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """A row left unassigned by hand is decided, and so is another formula's
    M0: both are named with what they read, and both stay as they were."""
    asks_lines.peaks = _bromo_peaks()
    await _at_spectrum_height(async_session_factory, curated_run["blank_id"])
    by_hand = await _line_row(
        async_session_factory, curated_run, "cur-4", "13C", source="manual"
    )
    other = await _line_row(
        async_session_factory,
        curated_run,
        "cur-5",
        "13C+81Br",
        role="M0",
        tier="candidate",
        assigned_formula="C9H9N",
        source="untargeted",
    )
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )
    assert response.status_code == 200, response.text

    left = await _row(async_session_factory, by_hand)
    assert (left.role, left.owner_peak_assignment_id) == ("unassigned", None)
    kept = await _row(async_session_factory, other)
    assert (kept.role, kept.assigned_formula, kept.owner_peak_assignment_id) == (
        "M0",
        "C9H9N",
        None,
    )
    message = response.json()["message"]
    assert "Claimed" not in message
    assert (
        f"13C isotope found at m/z {_bromo_line('13C'):.4f}, not claimed: unassigned, "
        "left so by hand or by an override." in message
    )
    assert (
        f"13C+81Br isotope found at m/z {_bromo_line('13C+81Br'):.4f}, not claimed: it "
        "reads C9H9N." in message
    )


@pytest.mark.asyncio
async def test_a_found_line_the_runs_match_would_not_take_is_left(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The line check reads a line in a window the M0's own mass error widens,
    at any height. A run takes a line only within its match window of the
    line, and at a height the line model admits: the 13C peak 6 ppm off the
    line, and the 13C+81Br peak at five times its share, are both named."""
    off = _bromo_line("13C") * (1 + 6e-6)
    asks_lines.peaks = [
        ("cur-3", _bromo_line("M0"), 1000.0, 100.0),
        ("cur-2", _bromo_line("81Br"), 970.0, 97.0),
        ("cur-4", off, 65.0, 6.5),
        ("cur-5", _bromo_line("13C+81Br"), 320.0, 32.0),
        ("cur-high", 400.0, 30.0, 3.0),
    ]
    await _at_spectrum_height(async_session_factory, curated_run["blank_id"])
    c13 = await _line_row(async_session_factory, curated_run, "cur-4", "13C")
    tall = await _line_row(async_session_factory, curated_run, "cur-5", "13C+81Br")
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run, mz_error_ppm=3.0),
    )
    assert response.status_code == 200, response.text

    m0 = await _row(async_session_factory, curated_run["blank_id"])
    states = {
        entry["line"]: entry["state"]
        for entry in m0.provenance["predicted_envelope"]["lines"]
    }
    assert states["13C"] == states["13C+81Br"] == "found"
    for row_id in (c13, tall):
        row = await _row(async_session_factory, row_id)
        assert (row.role, row.owner_peak_assignment_id) == ("unassigned", None)
    message = response.json()["message"]
    assert "Claimed" not in message
    assert (
        "13C isotope found at m/z "
        f"{_bromo_line('13C'):.4f}, not claimed: its peak is +6.0 ppm off the "
        "isotope's m/z, outside the run's 5 ppm window." in message
    )
    assert (
        "13C+81Br isotope found at m/z "
        f"{_bromo_line('13C+81Br'):.4f}, not claimed: its peak is 32.0% of the "
        "M0's" in message
    )


@pytest.mark.asyncio
async def test_an_absent_line_writes_no_row_and_the_claims_stay_under_the_m0s_tier(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The missing 81Br line holds the M0 at candidate, as before; the lines
    it found are claimed at no higher a tier."""
    asks_lines.peaks = _bromo_peaks(br81=False)
    await _at_spectrum_height(async_session_factory, curated_run["blank_id"])
    c13 = await _line_row(async_session_factory, curated_run, "cur-4", "13C")
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )
    assert response.status_code == 200, response.text

    m0 = await _row(async_session_factory, curated_run["blank_id"])
    assert m0.tier == "candidate"
    line = await _row(async_session_factory, c13)
    assert (line.role, line.tier) == ("iso_child", "candidate")
    # The reason the card reads the M0's hold through: a rule caps its M0.
    assert line.provenance["tier_reasons"] == [_follows_m0(caps=True)]
    async with async_session_factory() as session:
        owned = (
            (
                await session.execute(
                    select(PeakAssignment.sample_peak_id).where(
                        PeakAssignment.owner_peak_assignment_id
                        == curated_run["blank_id"]
                    )
                )
            )
            .scalars()
            .all()
        )
    assert owned == ["cur-4"]
    assert "Its 81Br isotope is not in the spectrum" in response.json()["message"]


@pytest.mark.asyncio
async def test_overriding_a_hand_m0_demotes_its_claimed_lines_and_the_undo_restores_them(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """A claimed line is part of the M0's click: replaced, the M0 takes it
    down with it, archived; promoted back, it comes back as it was, a
    person's doing still."""
    asks_lines.peaks = _bromo_peaks()
    await _at_spectrum_height(async_session_factory, curated_run["blank_id"])
    c13 = await _line_row(async_session_factory, curated_run, "cur-4", "13C")
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )

    override = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C7H16O5",
            "ion_formula": "C7H17O5+",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "isotope_label": "M0",
            "fit_score": 0.95,
        },
    )
    assert override.status_code == 200, override.text
    assert (
        f"1 isotope peak of 'C6H11BrO5', at m/z {_bromo_line('13C'):.4f}, "
        "demoted to unassigned." in override.json()["message"]
    )
    demoted = await _row(async_session_factory, c13)
    assert (demoted.role, demoted.owner_peak_assignment_id) == ("unassigned", None)
    assert demoted.provenance["manual"]["action"] == "demote_isotopologue"
    m0 = await _row(async_session_factory, curated_run["blank_id"])
    assert [
        entry["peak_assignment_id"] for entry in m0.provenance["manual"]["demoted"]
    ] == [c13]

    undo = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": BROMO["assigned_formula"],
        },
    )
    assert undo.status_code == 200, undo.text
    assert "1 isotopologue of 'C6H11BrO5' restored." in undo.json()["message"]
    restored = await _row(async_session_factory, c13)
    assert (restored.role, restored.owner_peak_assignment_id, restored.source) == (
        "iso_child",
        curated_run["blank_id"],
        "manual",
    )
    assert restored.provenance["manual"]["action"] == "claim_isotope_peak"
    assert "Claimed" not in undo.json()["message"]


@pytest.mark.asyncio
async def test_promoting_a_runner_up_claims_its_lines_too(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The other hand action: the M0's stored bromine runner-up, promoted,
    claims the free row its 13C line is found on, under the target the
    runner-up was scored against."""
    compound_id = gen_id()
    ion_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            TargetCompound(
                target_compound_id=compound_id,
                target_compound_name="Curation claim compound",
                target_compound_formula=BROMO["assigned_formula"],
            )
        )
        session.add(
            TargetIon(
                target_ion_id=ion_id,
                target_compound_id=compound_id,
                ionization_mechanism_id=curated_run["mechanism_id"],
                target_ion_formula=BROMO["ion_formula"],
            )
        )
        m0 = await session.get(PeakAssignment, curated_run["m0_id"])
        m0.alternatives = [
            _alternative(
                curated_run["mechanism_id"],
                **BROMO,
                fit_score=0.99,
                mz_error_ppm=0.3,
                target_compound_id=compound_id,
                target_ion_id=ion_id,
            )
        ]
        await session.commit()
    try:
        claimed = await _promote_and_check_the_claim(
            editor_client, curated_run, asks_lines, async_session_factory
        )
        line = await _row(async_session_factory, claimed)
        assert (line.target_compound_id, line.target_ion_id) == (compound_id, ion_id)
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(TargetCompound).where(
                    TargetCompound.target_compound_id == compound_id
                )
            )
            await session.commit()


async def _promote_and_check_the_claim(
    editor_client, curated_run, asks_lines, async_session_factory
) -> str:
    """Promote the M0's bromine runner-up over a free 13C row; the row's id."""
    asks_lines.peaks = [
        ("cur-1", _bromo_line("M0"), 1000.0, 100.0),
        ("cur-4", _bromo_line("13C"), 65.0, 6.5),
        ("cur-high", 400.0, 30.0, 3.0),
    ]
    await _at_spectrum_height(async_session_factory, curated_run["m0_id"])
    c13 = await _line_row(async_session_factory, curated_run, "cur-4", "13C")
    response = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={"action": "promote_alternative", "alternative_index": 0},
    )
    assert response.status_code == 200, response.text

    line = await _row(async_session_factory, c13)
    assert (line.role, line.owner_peak_assignment_id, line.source) == (
        "iso_child",
        curated_run["m0_id"],
        "manual",
    )
    assert line.provenance["manual"]["action"] == "claim_isotope_peak"
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert line.tier == m0.tier == "candidate"
    return c13


@pytest.mark.asyncio
async def test_re_committing_the_compound_claims_only_the_lines_it_does_not_hold(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The family a first commit claimed stands; a second commit of the same
    compound takes a free row since, and says nothing of the lines it holds."""
    asks_lines.peaks = _bromo_peaks()
    await _at_spectrum_height(async_session_factory, curated_run["blank_id"])
    first = await _line_row(async_session_factory, curated_run, "cur-4", "13C")
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )
    later = await _line_row(async_session_factory, curated_run, "cur-5", "13C+81Br")

    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )
    assert response.status_code == 200, response.text
    for row_id in (first, later):
        row = await _row(async_session_factory, row_id)
        assert row.owner_peak_assignment_id == curated_run["blank_id"]
    message = response.json()["message"]
    assert (
        f"Claimed 1 isotope peak of it: 13C+81Br at m/z "
        f"{_bromo_line('13C+81Br'):.4f}." in message
    )
    assert "13C isotope found" not in message


#: What the 13C peaks of the two-peak spectra below sit off the line by: one
#: nearer, one further, both in the run's 5 ppm window.
NEAR_PPM, FAR_PPM = 0.2, 4.0


async def _two_13c_peaks(
    async_session_factory, data: dict, asks_lines, near_height: float, **near_row
) -> tuple[str, str]:
    """A spectrum with a taller peak beside the 13C line's nearest one, and a
    row on each; the nearest one's id, then the taller one's, which is free."""
    line = _bromo_line("13C")
    near, far = line * (1 + NEAR_PPM * 1e-6), line * (1 + FAR_PPM * 1e-6)
    asks_lines.peaks = [
        ("cur-3", _bromo_line("M0"), 1000.0, 100.0),
        ("cur-near", near, near_height, near_height / 10),
        ("cur-4", far, 65.0, 6.5),
        ("cur-high", 400.0, 30.0, 3.0),
    ]
    await _at_spectrum_height(async_session_factory, data["blank_id"])
    near_id = await _add_row(
        async_session_factory, data, "cur-near", sample_peak_mz=near, **near_row
    )
    far_id = await _add_row(async_session_factory, data, "cur-4", sample_peak_mz=far)
    return near_id, far_id


@pytest.mark.asyncio
@pytest.mark.parametrize("near_height", [60.0, 10.0])
async def test_a_found_line_whose_nearest_peak_is_another_is_left(
    editor_client, curated_run, asks_lines, async_session_factory, near_height
):
    """The line check reads the tallest peak in its window and a run matches
    the nearest one. The free taller peak passes the mass and height tests,
    and is still not claimed: the message names the peak a run would take,
    whatever that one's height, and what it reads."""
    near_id, far_id = await _two_13c_peaks(
        async_session_factory,
        curated_run,
        asks_lines,
        near_height,
        role="M0",
        tier="candidate",
        assigned_formula="C9H9N",
        source="untargeted",
    )
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )
    assert response.status_code == 200, response.text

    m0 = await _row(async_session_factory, curated_run["blank_id"])
    record = {
        entry["line"]: entry for entry in m0.provenance["predicted_envelope"]["lines"]
    }["13C"]
    # What the check found stands; the record adds the run's own match.
    assert (record["state"], record["peak_id"]) == ("found", "cur-4")
    assert record["nearest_peak_id"] == "cur-near"
    far = await _row(async_session_factory, far_id)
    assert (far.role, far.owner_peak_assignment_id) == ("unassigned", None)
    near = await _row(async_session_factory, near_id)
    assert (near.assigned_formula, near.owner_peak_assignment_id) == ("C9H9N", None)
    message = response.json()["message"]
    assert "Claimed" not in message
    assert (
        f"13C isotope found at m/z {far.sample_peak_mz:.4f}, not claimed: a run "
        f"matches the isotope to the nearer peak at m/z {near.sample_peak_mz:.4f}: it "
        "reads C9H9N." in message
    )


@pytest.mark.asyncio
async def test_a_free_nearest_peak_is_named_not_claimed_in_the_found_ones_place(
    editor_client, curated_run, asks_lines, async_session_factory
):
    near_id, far_id = await _two_13c_peaks(
        async_session_factory, curated_run, asks_lines, 60.0
    )
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )
    assert response.status_code == 200, response.text
    for row_id in (near_id, far_id):
        row = await _row(async_session_factory, row_id)
        assert (row.role, row.owner_peak_assignment_id) == ("unassigned", None)
    near_mz = (await _row(async_session_factory, near_id)).sample_peak_mz
    assert (
        f"the nearer peak at m/z {near_mz:.4f}: unassigned. "
        in response.json()["message"] + " "
    )


@pytest.mark.asyncio
async def test_a_line_the_m0_holds_at_its_nearest_peak_is_not_claimed_twice(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The M0 holds its 13C line where the run matched it; the taller free
    peak beside it is neither claimed as a second one nor named."""
    _, far_id = await _two_13c_peaks(
        async_session_factory,
        curated_run,
        asks_lines,
        60.0,
        role="iso_child",
        owner_peak_assignment_id=curated_run["blank_id"],
        tier="assigned",
        source="untargeted",
        assigned_formula=BROMO["assigned_formula"],
        ionization_mechanism_id=curated_run["mechanism_id"],
        isotope_label="13C",
    )
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, curated_run["blank_id"])
        row.role = "M0"
        row.assigned_formula = BROMO["assigned_formula"]
        row.ionization_mechanism_id = curated_run["mechanism_id"]
        await session.commit()
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )
    assert response.status_code == 200, response.text
    far = await _row(async_session_factory, far_id)
    assert (far.role, far.owner_peak_assignment_id) == ("unassigned", None)
    assert "13C isotope found" not in response.json()["message"]
    assert "Claimed" not in response.json()["message"]


@pytest.mark.asyncio
async def test_a_found_peak_the_m0_already_holds_is_passed_over(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The M0 holds the taller peak as its line, as a person may have assigned
    it. Another formula on the nearer one is no conflict to name."""
    _, far_id = await _two_13c_peaks(
        async_session_factory,
        curated_run,
        asks_lines,
        60.0,
        role="M0",
        tier="candidate",
        assigned_formula="C9H9N",
        source="untargeted",
    )
    async with async_session_factory() as session:
        line = await session.get(PeakAssignment, far_id)
        line.role = "iso_child"
        line.owner_peak_assignment_id = curated_run["blank_id"]
        line.assigned_formula = BROMO["assigned_formula"]
        row = await session.get(PeakAssignment, curated_run["blank_id"])
        row.role = "M0"
        row.assigned_formula = BROMO["assigned_formula"]
        row.ionization_mechanism_id = curated_run["mechanism_id"]
        await session.commit()
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )
    assert response.status_code == 200, response.text
    assert "13C isotope found" not in response.json()["message"]


@pytest.mark.asyncio
async def test_re_committing_at_a_lower_fit_takes_the_claimed_lines_down_with_it(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """A claimed line never stands above its M0: a re-commit of the compound
    gives the ones it keeps its tier, fit, evidence and reason, and answers
    them. A run's own line in the family keeps what its run gave it."""
    asks_lines.peaks = _bromo_peaks()
    await _at_spectrum_height(async_session_factory, curated_run["blank_id"])
    c13 = await _line_row(async_session_factory, curated_run, "cur-4", "13C")
    await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]), json=_assign_bromo(curated_run)
    )
    assert (await _row(async_session_factory, c13)).tier == "assigned"
    runs_own = await _line_row(
        async_session_factory,
        curated_run,
        "cur-5",
        "13C+81Br",
        role="iso_child",
        owner_peak_assignment_id=curated_run["blank_id"],
        tier="assigned",
        fit_score=0.99,
        source="untargeted",
        assigned_formula=BROMO["assigned_formula"],
    )
    # The spectrum loses the 81Br line, so the re-commit is capped too.
    asks_lines.peaks = _bromo_peaks(br81=False)
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run, fit_score=0.4),
    )
    assert response.status_code == 200, response.text

    m0 = await _row(async_session_factory, curated_run["blank_id"])
    assert m0.tier != "assigned"
    line = await _row(async_session_factory, c13)
    assert (line.tier, line.fit_score, line.level) == (m0.tier, 0.4, m0.level)
    for key in ("plausibility", "evidence", "score_version"):
        assert line.provenance[key] == m0.provenance[key]
    assert line.provenance["tier_reasons"] == [_follows_m0(caps=True)]
    assert line.provenance["manual"]["action"] == "claim_isotope_peak"
    kept = await _row(async_session_factory, runs_own)
    assert (kept.tier, kept.fit_score) == ("assigned", 0.99)
    assert "tier_reasons" not in (kept.provenance or {})
    returned = [record["peak_assignment_id"] for record in response.json()["data"]]
    assert returned == [curated_run["blank_id"], c13]


@pytest.mark.asyncio
async def test_an_undo_gives_the_claimed_lines_the_tier_its_m0_comes_back_at(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The archive holds the tier the line was claimed at. The M0 is judged
    again when it comes back, and its claimed line follows that."""
    asks_lines.peaks = _bromo_peaks()
    await _at_spectrum_height(async_session_factory, curated_run["blank_id"])
    c13 = await _line_row(async_session_factory, curated_run, "cur-4", "13C")
    url = _url(curated_run, curated_run["blank_id"])
    await editor_client.patch(url, json=_assign_bromo(curated_run))
    await editor_client.patch(
        url,
        json={
            "action": "set_assignment",
            "assigned_formula": "C7H16O5",
            "ion_formula": "C7H17O5+",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "isotope_label": "M0",
            "fit_score": 0.95,
        },
    )
    back = await editor_client.patch(
        url, json=_assign_bromo(curated_run, fit_score=0.4)
    )
    assert back.status_code == 200, back.text
    m0 = await _row(async_session_factory, curated_run["blank_id"])
    line = await _row(async_session_factory, c13)
    assert line.owner_peak_assignment_id == curated_run["blank_id"]
    assert m0.tier != "assigned"
    assert (line.tier, line.fit_score) == (m0.tier, 0.4)


@pytest.mark.asyncio
@pytest.mark.parametrize("flip", [False, True])
async def test_a_found_peak_another_row_holds_names_the_nearer_peak_too(
    editor_client, curated_run, asks_lines, async_session_factory, flip
):
    """Both peaks are named: what holds the one the check read, and the one a
    run would take. An artifact's peak can only be the nearer one, as the
    check never reads it."""
    role = "artifact" if flip else "reagent"
    held = {"role": role, "source": role, "tier": "unassigned"}
    other = {
        "role": "M0",
        "source": "untargeted",
        "tier": "candidate",
        "assigned_formula": "C9H9N",
    }
    near_fields, far_fields = (held, other) if flip else (other, held)
    near_id, far_id = await _two_13c_peaks(
        async_session_factory, curated_run, asks_lines, 60.0, **near_fields
    )
    async with async_session_factory() as session:
        far = await session.get(PeakAssignment, far_id)
        for field, value in far_fields.items():
            setattr(far, field, value)
        await session.commit()
    response = await editor_client.patch(
        _url(curated_run, curated_run["blank_id"]),
        json=_assign_bromo(curated_run),
    )
    assert response.status_code == 200, response.text
    near = await _row(async_session_factory, near_id)
    far = await _row(async_session_factory, far_id)
    source, formula = f"it reads a{'n' if flip else ''} {role} row", "it reads C9H9N"
    reads_far, reads_near = (formula, source) if flip else (source, formula)
    assert (
        f"13C isotope found at m/z {far.sample_peak_mz:.4f}, not claimed: {reads_far}, "
        "and a run matches the isotope to the nearer peak at m/z "
        f"{near.sample_peak_mz:.4f}: {reads_near}." in response.json()["message"]
    )


@pytest.mark.parametrize(
    ("role", "reads"),
    [("artifact", "it reads an artifact row"), ("reagent", "it reads a reagent row")],
)
def test_the_message_names_a_source_row(role, reads):
    assert _reads(PeakAssignment(role=role)) == reads


def _found(line: str, share: float, peak: str, error: float = 0.0, **fields) -> dict:
    """A found line's entry in the line check's record, at its own share."""
    return {
        "line": line,
        "predicted_mz": _bromo_line("13C"),
        "predicted_share": share,
        "expected_snr": 20.0,
        "state": "found",
        "peak_id": peak,
        "observed_share": share,
        "mz_error_ppm": error,
        "abundance_error": 0.0,
        **fields,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize(
    ("lines", "claims_line", "left"),
    [
        pytest.param(
            [_found("2H", 0.05, "cur-4"), _found("13C", 0.06, "cur-4")],
            "13C",
            "2H isotope found at m/z {near:.4f}, not claimed: a run matches its peak "
            "to the 13C isotope.",
            id="one peak, two lines",
        ),
        pytest.param(
            [
                _found("2H", 0.05, "cur-q", 4.0, nearest_peak_id="cur-4"),
                _found("13C", 0.06, "cur-4"),
            ],
            "13C",
            "2H isotope found at m/z {far:.4f}, not claimed: a run matches the isotope "
            "to the nearer peak at m/z {near:.4f}: it reads the 13C isotope peak of "
            "{formula}.",
            id="the nearer peak claimed in the same edit",
        ),
        pytest.param(
            [_found("2H", 0.05, "cur-4", 1.0), _found("13C", 0.06, "cur-4", 9.0)],
            "2H",
            "13C isotope found at m/z {near:.4f}, not claimed: its peak is +9.0 ppm "
            "off the isotope's m/z, outside the run's 5 ppm window.",
            id="the more abundant line matches no peak",
        ),
        pytest.param(
            [
                _found("2H", 0.05, "cur-4", 1.0),
                _found("13C", 0.06, "cur-4", None),
            ],
            "2H",
            "13C isotope found at m/z {near:.4f}, not claimed: its peak is unknown "
            "off the isotope's m/z, outside the run's 5 ppm window.",
            id="the more abundant line has no mass error",
        ),
    ],
)
async def test_two_lines_of_an_ion_on_one_peak_are_told_apart_in_any_order(
    curated_run, asks_lines, async_session_factory, lines, claims_line, left, flip
):
    """A run's match gives a peak to the most abundant of the lines that match
    it, and a line outside the match window matches none. One line is claimed
    and the other named, whichever the record lists first."""
    near_id = await _line_row(async_session_factory, curated_run, "cur-4", "13C")
    near = _bromo_line("13C")
    far = near * (1 + FAR_PPM * 1e-6)
    far_id = await _add_row(
        async_session_factory, curated_run, "cur-q", sample_peak_mz=far
    )
    async with async_session_factory() as session:
        m0 = await session.get(PeakAssignment, curated_run["m0_id"])
        run = await session.get(PeakAssignmentRun, curated_run["run_id"])
        m0.provenance = {
            "predicted_envelope": {"lines": lines[::-1] if flip else lines}
        }
        claims = await claim_found_lines(
            session, m0, run, user_id=None, at="now", push_previous=lambda row: None
        )
        assert [
            (row.peak_assignment_id, row.isotope_label) for row in claims.claimed
        ] == [(near_id, claims_line)]
        said = left.format(near=near, far=far, formula=m0.assigned_formula)
        assert claims.note == (
            f" Claimed 1 isotope peak of it: {claims_line} at m/z {near:.4f}. {said}"
        )
        far_row = await session.get(PeakAssignment, far_id)
        assert far_row.owner_peak_assignment_id is None


# ---------------------------------------------------------------------------
# An undo is a restore (MAS-1477)
# ---------------------------------------------------------------------------

HAND = {
    "action": "set_assignment",
    "assigned_formula": "C7H16O5",
    "ion_formula": "C7H17O5+",
    "isotope_label": "M0",
    "fit_score": 0.95,
}


def _stored(row: PeakAssignment) -> dict:
    """Every stored column of a row, but for the record of the edits undone."""
    values = {
        column.name: deepcopy(getattr(row, column.name))
        for column in PeakAssignment.__table__.columns
    }
    if values["provenance"]:
        values["provenance"].pop("undone", None)
    return values


async def _states(async_session_factory, *ids: str) -> list[dict]:
    return [_stored(await _row(async_session_factory, row_id)) for row_id in ids]


async def _undo(client, data: dict, row_id: str, formula: str):
    response = await client.patch(
        _url(data, row_id),
        json={
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": formula,
        },
    )
    assert response.status_code == 200, response.text
    return response


#: The rules' version a level of this scale names, as every run's does.
THIS_SCALE = {"rules_version": 10}


async def _give_run_levels(async_session_factory, data: dict, scale=THIS_SCALE) -> None:
    """The run states its rows' levels, the child's its M0's, and a reason."""
    record = {"level": "4a", "evidence": "listed", "lift": "a standard", **scale}
    async with async_session_factory() as session:
        m0 = await session.get(PeakAssignment, data["m0_id"])
        m0.level = "4a"
        m0.provenance = {
            **m0.provenance,
            "score_version": "v2-test",
            "tier_reasons": [{"rule": "listed", "caps": False}],
            "identification_level": record,
        }
        child = await session.get(PeakAssignment, data["child_id"])
        child.level = "4a"
        child.provenance = {
            **child.provenance,
            "identification_level": {**record, "inherited_from": data["m0_id"]},
        }
        await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["promote_alternative", "set_assignment"])
async def test_an_undo_leaves_the_rows_equal_to_the_runs(
    editor_client, curated_run, async_session_factory, action
):
    await _give_run_levels(async_session_factory, curated_run)
    ids = (curated_run["m0_id"], curated_run["child_id"])
    before = await _states(async_session_factory, *ids)
    body = (
        {"action": action, "alternative_index": 0}
        if action == "promote_alternative"
        else {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    )
    edit = await editor_client.patch(_url(curated_run, ids[0]), json=body)
    assert edit.status_code == 200, edit.text
    assert (await _row(async_session_factory, ids[0])).source == "manual"

    response = await _undo(editor_client, curated_run, ids[0], "C6H12O6")

    assert await _states(async_session_factory, *ids) == before
    data = response.json()["data"]
    assert [row["peak_assignment_id"] for row in data] == list(ids)
    assert data[0]["source"] == "database"
    message = response.json()["message"]
    assert message.startswith("Undid 'C7H16O5'")
    assert "'C6H12O6' is back, as the run assigned it." in message
    assert "1 isotopologue of 'C6H12O6' restored." in message
    # The ledger marks no hand edit on it either.
    listing = await editor_client.get(
        f"/api/peak-assignments/sample/{curated_run['sample_item_id']}",
        params={"peak_assignment_run_id": curated_run["run_id"]},
    )
    (slim,) = [
        row for row in listing.json()["data"] if row["peak_assignment_id"] == ids[0]
    ]
    assert (slim["source"], slim["manual_action"]) == ("database", None)


@pytest.mark.asyncio
async def test_an_undo_brings_no_level_of_an_older_scale_back(
    editor_client, curated_run, async_session_factory
):
    """The edit was made before peaky's scale, and the undo comes after it: the
    row's old level is kept apart, as a re-level keeps one, and its isotope
    line shows that the row states none (MAS-1634)."""
    await _give_run_levels(async_session_factory, curated_run, scale={})
    ids = (curated_run["m0_id"], curated_run["child_id"])
    body = {"action": "promote_alternative", "alternative_index": 0}
    edit = await editor_client.patch(_url(curated_run, ids[0]), json=body)
    assert edit.status_code == 200, edit.text

    await _undo(editor_client, curated_run, ids[0], "C6H12O6")

    m0, child = [await _row(async_session_factory, row_id) for row_id in ids]
    assert (m0.source, m0.assigned_formula, m0.tier) == (
        "database",
        "C6H12O6",
        "assigned",
    )
    assert m0.level is None and child.level is None
    assert m0.provenance["identification_level_before"] == {
        "level": "4a",
        "evidence": "listed",
        "lift": "a standard",
    }
    for row in (m0, child):
        record = row.provenance["identification_level"]
        assert (
            record["evidence"] == "no level: put back with a level of an earlier scale"
        )
        assert record["lift"] == "assign the sample again"


def _archived_readings(record: dict) -> dict:
    """The earlier readings a hand edit keeps on a detail record (MAS-1581)."""
    manual = record["provenance"]["manual"]
    previous = manual["previous"]["engine_judgement"]
    replaced = manual["replaced"]["provenance"]
    head = record["alternatives"][0]["engine_judgement"]
    return {
        "previous": previous["p_correct"],
        "previous boost": previous["corroboration"]["boost"],
        "replaced": replaced["p_correct"],
        "replaced boost": replaced["corroboration"]["boost"],
        "head": head["p_correct"],
        "head boost": head["corroboration"]["boost"],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("provisional", [True, False])
async def test_a_hand_edits_archives_serve_no_value_off_a_provisional_curve(
    editor_client, curated_run, async_session_factory, provisional
):
    """MAS-1581: the detail and the edit's answer withhold the value in both
    archives while the run's curve is provisional, and the stored row keeps it,
    so an undo puts it back."""
    m0 = curated_run["m0_id"]
    async with async_session_factory() as session:
        run = await session.get(PeakAssignmentRun, curated_run["run_id"])
        run.confidence_calibration = {"method": "test", "provisional": provisional}
        row = await session.get(PeakAssignment, m0)
        # A row written after the curve moved to the run: no block of its own.
        provenance = {
            k: v
            for k, v in row.provenance.items()
            if k not in ("calibrated", "calibration")
        }
        provenance["corroboration"] = {**provenance["corroboration"], "boost": 0.04}
        row.provenance = provenance
        await session.commit()
    stored = deepcopy(provenance)

    edit = await editor_client.patch(
        _url(curated_run, m0),
        json={**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]},
    )
    assert edit.status_code == 200, edit.text
    detail = await editor_client.get(_url(curated_run, m0))
    assert detail.status_code == 200, detail.text

    value, boost = (None, None) if provisional else (0.93, 0.04)
    expected = {
        "previous": value,
        "previous boost": boost,
        "replaced": value,
        "replaced boost": boost,
        "head": value,
        "head boost": boost,
    }
    (answered,) = [r for r in edit.json()["data"] if r["peak_assignment_id"] == m0]
    assert _archived_readings(answered) == expected
    assert _archived_readings(detail.json()["data"][0]) == expected
    # The archives themselves were not scrubbed.
    archived = (await _row(async_session_factory, m0)).provenance["manual"]
    assert archived["previous"]["engine_judgement"]["p_correct"] == pytest.approx(0.93)
    assert archived["replaced"]["provenance"]["p_correct"] == pytest.approx(0.93)

    await _undo(editor_client, curated_run, m0, "C6H12O6")
    row = await _row(async_session_factory, m0)
    assert row.provenance["p_correct"] == pytest.approx(0.93)
    assert row.provenance["corroboration"] == stored["corroboration"]


@pytest.mark.asyncio
async def test_the_undone_edit_stays_on_record(
    editor_client, curated_run, async_session_factory
):
    """Who made it and who undid it, and a later hand edit carries it on."""
    m0 = curated_run["m0_id"]
    url = _url(curated_run, m0)
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    await editor_client.patch(url, json=body)
    manual = (await _row(async_session_factory, m0)).provenance["manual"]
    await _undo(editor_client, curated_run, m0, "C6H12O6")

    row = await _row(async_session_factory, m0)
    entry = _undone(row)
    assert {k: entry[k] for k in ("action", "scored_by", "user_id", "at")} == {
        k: manual[k] for k in ("action", "scored_by", "user_id", "at")
    }
    assert entry["assigned_formula"] == "C7H16O5"
    assert entry["ionization_mechanism_id"] == curated_run["mechanism_id"]
    assert entry["previous_formula"] == "C6H12O6"
    assert entry["undone_by"] == manual["user_id"]
    assert entry["undone_at"] > entry["at"]

    await editor_client.patch(url, json={**body, "assigned_formula": "C8H18O4"})
    row = await _row(async_session_factory, m0)
    assert row.provenance["undone"]["edits"] == [entry]
    # It is the row's, not the state's: undone again, it is there once.
    assert "undone" not in row.provenance["manual"]["replaced"]["provenance"]
    await _undo(editor_client, curated_run, m0, "C6H12O6")
    row = await _row(async_session_factory, m0)
    assert [e["assigned_formula"] for e in row.provenance["undone"]["edits"]] == [
        "C7H16O5",
        "C8H18O4",
    ]


@pytest.mark.asyncio
async def test_the_record_of_undone_edits_keeps_the_newest_only(
    editor_client, curated_run, async_session_factory
):
    """A row undone over and over keeps the last MAX_UNDONE edits undone."""
    m0 = curated_run["m0_id"]
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, m0)
        row.provenance = {
            **row.provenance,
            "undone": {"edits": [{"at": f"old-{i}"} for i in range(MAX_UNDONE)]},
        }
        await session.commit()
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    await editor_client.patch(_url(curated_run, m0), json=body)
    await _undo(editor_client, curated_run, m0, "C6H12O6")

    edits = (await _row(async_session_factory, m0)).provenance["undone"]["edits"]
    assert len(edits) == MAX_UNDONE
    assert edits[0] == {"at": "old-1"}
    assert edits[-2] == {"at": f"old-{MAX_UNDONE - 1}"}
    assert edits[-1]["assigned_formula"] == "C7H16O5"


@pytest.mark.asyncio
async def test_undoing_a_second_hand_edit_restores_the_first_and_then_the_run(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The first edit comes back with its own note and the line it claimed;
    undone in turn, it gives the row and the line back to the run."""
    asks_lines.peaks = _bromo_peaks()
    m0 = curated_run["blank_id"]
    await _at_spectrum_height(async_session_factory, m0)
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, m0)
        row.role, row.tier, row.source = "M0", "candidate", "untargeted"
        row.assigned_formula, row.ion_formula = "C9H9N", "C9H10N+"
        row.ionization_mechanism_id = curated_run["mechanism_id"]
        row.isotope_label, row.fit_score, row.level = "M0", 0.6, "5b"
        row.provenance = {
            "evidence": 0.5,
            "identification_level": {"level": "5b", **THIS_SCALE},
        }
        await session.commit()
    c13 = await _line_row(
        async_session_factory,
        curated_run,
        "cur-4",
        "13C",
        source="untargeted",
        alternatives=[{"assigned_formula": "C9H10", "fit_score": 0.1}],
    )
    ids = (m0, c13)
    run_rows = await _states(async_session_factory, *ids)
    url = _url(curated_run, m0)
    await editor_client.patch(url, json=_assign_bromo(curated_run))
    first = await _states(async_session_factory, *ids)
    assert first[1]["owner_peak_assignment_id"] == m0

    await editor_client.patch(
        url, json={**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    )
    response = await _undo(editor_client, curated_run, m0, "C6H11BrO5")
    assert "is back, as it was assigned by hand." in response.json()["message"]
    assert await _states(async_session_factory, *ids) == first

    response = await _undo(editor_client, curated_run, m0, "C9H9N")
    assert await _states(async_session_factory, *ids) == run_rows
    assert (
        "1 isotope peak it had claimed is as the run left it."
        in response.json()["message"]
    )
    assert c13 in [row["peak_assignment_id"] for row in response.json()["data"]]
    assert _undone(await _row(async_session_factory, m0))["released"] == [c13]


@pytest.mark.asyncio
@pytest.mark.parametrize("levels", [True, False])
async def test_undoing_a_re_commit_gives_the_family_its_level_back(
    editor_client, curated_run, async_session_factory, levels
):
    """A re-commit keeps the family and shows it the new level; the undo shows
    it the run's, or none where the run stated none."""
    if levels:
        await _give_run_levels(async_session_factory, curated_run)
    ids = (curated_run["m0_id"], curated_run["child_id"])
    before = await _states(async_session_factory, *ids)
    await editor_client.patch(
        _url(curated_run, ids[0]),
        json={
            **HAND,
            "assigned_formula": "C6H12O6",
            "ionization_mechanism_id": curated_run["mechanism_id"],
        },
    )
    assert (await _states(async_session_factory, ids[1]))[0] != before[1]
    await _undo(editor_client, curated_run, ids[0], "C6H12O6")
    assert await _states(async_session_factory, *ids) == before


@pytest.mark.asyncio
async def test_undoing_an_edit_of_a_runs_isotope_row_puts_it_under_its_m0(
    editor_client, curated_run, async_session_factory
):
    """Its ion is the run's own, the monoisotopic one, and so is its owner."""
    child = curated_run["child_id"]
    before = await _states(async_session_factory, child)
    await editor_client.patch(
        _url(curated_run, child),
        json={**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]},
    )
    assert (await _row(async_session_factory, child)).owner_peak_assignment_id is None
    await _undo(editor_client, curated_run, child, "C6H12O6")
    assert await _states(async_session_factory, child) == before


@pytest.mark.asyncio
async def test_undoing_an_isotope_row_made_its_m0_releases_its_family(
    editor_client, curated_run, async_session_factory
):
    """The run's isotope row assigned as the M0 of its own formula, then given
    an isotope peak. The undo puts it back as an isotope, which owns none
    (MAS-1393): the formula is the same, but the row is no longer the M0.
    The run states levels, and the demoted peak takes none of them."""
    await _give_run_levels(async_session_factory, curated_run)
    child, blank = curated_run["child_id"], curated_run["blank_id"]
    body = {
        **HAND,
        "assigned_formula": "C6H12O6",
        "ion_formula": "C6H13O6+",
        "ionization_mechanism_id": curated_run["mechanism_id"],
    }
    edit = await editor_client.patch(_url(curated_run, child), json=body)
    assert edit.status_code == 200, edit.text
    async with async_session_factory() as session:
        line = await session.get(PeakAssignment, blank)
        line.role, line.assigned_formula = "iso_child", "C6H12O6"
        line.ionization_mechanism_id = curated_run["mechanism_id"]
        line.isotope_label, line.source = "M+2", "database"
        line.owner_peak_assignment_id = child
        await session.commit()

    response = await _undo(editor_client, curated_run, child, "C6H12O6")
    row = await _row(async_session_factory, child)
    assert (row.role, row.owner_peak_assignment_id) == (
        "iso_child",
        curated_run["m0_id"],
    )
    line = await _row(async_session_factory, blank)
    assert (line.role, line.owner_peak_assignment_id) == ("unassigned", None)
    assert line.level is None
    assert "identification_level" not in (line.provenance or {})
    assert "demoted to unassigned" in response.json()["message"]


@pytest.mark.asyncio
async def test_an_isotope_row_whose_m0_changed_stands_on_its_own(
    editor_client, curated_run, async_session_factory
):
    child = curated_run["child_id"]
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    await editor_client.patch(_url(curated_run, child), json=body)
    await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={**body, "assigned_formula": "C3H8O3"},
    )
    response = await _undo(editor_client, curated_run, child, "C6H12O6")
    row = await _row(async_session_factory, child)
    assert (row.role, row.source) == ("iso_child", "database")
    assert row.owner_peak_assignment_id is None
    assert (
        "Its main peak no longer holds C6H12O6, so it stands on its own."
        in response.json()["message"]
    )


@pytest.mark.asyncio
async def test_an_edit_of_an_unassigned_peak_has_nothing_to_undo(
    editor_client, curated_run, async_session_factory
):
    """Promoting the head of its list is an ordinary hand assignment."""
    blank = curated_run["blank_id"]
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, blank)
        row.alternatives = [_alternative(curated_run["mechanism_id"])]
        await session.commit()
    await editor_client.patch(
        _url(curated_run, blank), json={**body, "assigned_formula": "C3H8O3"}
    )
    await _undo(editor_client, curated_run, blank, "C7H16O5")
    row = await _row(async_session_factory, blank)
    assert row.source == "manual"
    assert row.provenance["manual"]["previous_formula"] == "C3H8O3"


async def _forget_state(async_session_factory, row_id: str, **state) -> None:
    """Make a row's last edit one from before states were kept, or change the
    state it kept."""
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, row_id)
        provenance = deepcopy(row.provenance)
        if state:
            provenance["manual"]["replaced"].update(state)
        else:
            del provenance["manual"]["replaced"]
        row.provenance = provenance
        await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("promoted", [True, False])
async def test_an_edit_that_kept_no_state_is_undone_from_its_archived_winner(
    editor_client, curated_run, async_session_factory, promoted
):
    """The winner, its tier, source and the engine's judgement. Its level was
    not archived, so the row states none."""
    await _give_run_levels(async_session_factory, curated_run)
    m0 = curated_run["m0_id"]
    (before,) = await _states(async_session_factory, m0)
    await editor_client.patch(
        _url(curated_run, m0),
        json={"action": "promote_alternative", "alternative_index": 0}
        if promoted
        else {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]},
    )
    await _forget_state(async_session_factory, m0)
    await _undo(editor_client, curated_run, m0, "C6H12O6")

    (after,) = await _states(async_session_factory, m0)
    expected = {**before, "level": None}
    provenance, alternatives = after.pop("provenance"), after.pop("alternatives")
    expected.pop("provenance"), expected.pop("alternatives")
    assert after == expected
    assert provenance["p_correct"] == 0.93
    assert provenance["plausibility"] == 0.9
    assert "manual" not in provenance
    # The runner-up it promoted is offered again, once.
    assert [entry["assigned_formula"] for entry in alternatives] == ["C7H16O5"]


@pytest.mark.asyncio
@pytest.mark.parametrize("row_key", ["m0_id", "child_id"])
async def test_without_a_state_a_hand_winner_or_an_isotope_stays_a_hand_edit(
    editor_client, curated_run, async_session_factory, row_key
):
    """The archive holds neither the first edit's note nor the row's owner."""
    row_id = curated_run[row_key]
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    await editor_client.patch(_url(curated_run, row_id), json=body)
    formula = "C6H12O6"
    if row_key == "m0_id":
        formula = "C7H16O5"
        await editor_client.patch(
            _url(curated_run, row_id), json={**body, "assigned_formula": "C3H8O3"}
        )
    await _forget_state(async_session_factory, row_id)
    await _undo(editor_client, curated_run, row_id, formula)
    row = await _row(async_session_factory, row_id)
    assert (row.assigned_formula, row.source) == (formula, "manual")
    assert row.provenance["manual"]["action"] == "promote_alternative"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state",
    [
        {"tier": "excellent"},
        {"role": "reagent"},
        {"source": "elsewhere"},
        {"source": "manual"},
        {"assigned_formula": "C9H20"},
        {"provenance": "text"},
        {"alternatives": "text"},
    ],
)
async def test_a_state_that_cannot_be_the_rows_is_not_restored(
    editor_client, curated_run, async_session_factory, state
):
    m0 = curated_run["m0_id"]
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    await editor_client.patch(_url(curated_run, m0), json=body)
    await _forget_state(async_session_factory, m0, **state)
    await _undo(editor_client, curated_run, m0, "C6H12O6")
    row = await _row(async_session_factory, m0)
    assert (row.assigned_formula, row.source) == ("C6H12O6", "manual")
    assert row.tier == "assigned"
    # One more hand assignment, with a note of its own.
    assert row.provenance["manual"]["action"] == "promote_alternative"
    assert row.provenance["manual"]["previous_formula"] == "C7H16O5"


@pytest.mark.asyncio
async def test_a_restored_row_drops_references_and_levels_that_do_not_hold(
    editor_client, curated_run, async_session_factory
):
    m0 = curated_run["m0_id"]
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    await editor_client.patch(_url(curated_run, m0), json=body)
    await _forget_state(
        async_session_factory,
        m0,
        ionization_mechanism_id="gone",
        target_compound_id="gone",
        target_ion_id="gone",
        level="9z",
        engine_tier="excellent",
        engine_level="9z",
    )
    await _undo(editor_client, curated_run, m0, "C6H12O6")
    row = await _row(async_session_factory, m0)
    assert row.source == "database"
    assert row.ionization_mechanism_id is None
    assert (row.target_compound_id, row.target_ion_id) == (None, None)
    assert (row.level, row.engine_tier, row.engine_level) == (None, None, None)


@pytest.mark.asyncio
async def test_a_row_is_undone_in_full_only_so_far_back(
    editor_client, curated_run, async_session_factory
):
    """The states are nested, so their depth is bounded."""
    m0 = curated_run["m0_id"]
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    for carbons in range(1, MAX_UNDO_DEPTH + 3):
        edit = await editor_client.patch(
            _url(curated_run, m0),
            json={**body, "assigned_formula": f"C{carbons}H{2 * carbons + 2}O"},
        )
        assert edit.status_code == 200, edit.text
    provenance = (await _row(async_session_factory, m0)).provenance
    depth = 0
    while "replaced" in provenance.get("manual", {}):
        state = provenance["manual"]["replaced"]
        # One archive of demoted rows a row, not one a state.
        provenance = state["provenance"]
        assert "demoted" not in provenance.get("manual", {})
        depth += 1
    assert depth == MAX_UNDO_DEPTH


@pytest.mark.asyncio
async def test_a_head_that_is_not_the_displaced_winner_is_assigned_by_hand(
    editor_client, curated_run, async_session_factory
):
    m0 = curated_run["m0_id"]
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    await editor_client.patch(_url(curated_run, m0), json=body)
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, m0)
        other = _alternative(
            curated_run["mechanism_id"], assigned_formula="C3H8O3", ion_formula=None
        )
        row.alternatives = [other, *row.alternatives]
        await session.commit()
    await _undo(editor_client, curated_run, m0, "C3H8O3")
    row = await _row(async_session_factory, m0)
    assert (row.assigned_formula, row.source) == ("C3H8O3", "manual")


@pytest.mark.asyncio
async def test_two_undos_bring_back_the_family_the_first_edit_stripped(
    editor_client, curated_run, async_session_factory
):
    """The archive of the run's family stays with the row in between."""
    ids = (curated_run["m0_id"], curated_run["child_id"])
    before = await _states(async_session_factory, *ids)
    url = _url(curated_run, ids[0])
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    await editor_client.patch(url, json=body)
    await editor_client.patch(url, json={**body, "assigned_formula": "C3H8O3"})
    await _undo(editor_client, curated_run, ids[0], "C7H16O5")
    row = await _row(async_session_factory, ids[0])
    archived = row.provenance["manual"]["demoted"]
    assert [entry["peak_assignment_id"] for entry in archived] == [ids[1]]
    await _undo(editor_client, curated_run, ids[0], "C6H12O6")
    assert await _states(async_session_factory, *ids) == before


@pytest.mark.asyncio
async def test_undoing_a_re_commit_keeps_the_line_an_earlier_edit_claimed(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """Only the undone edit's own claims are given back. The earlier one takes
    its M0's tier and fit again."""
    asks_lines.peaks = _bromo_peaks()
    m0 = curated_run["blank_id"]
    await _at_spectrum_height(async_session_factory, m0)
    c13 = await _line_row(async_session_factory, curated_run, "cur-4", "13C")
    url = _url(curated_run, m0)
    await editor_client.patch(url, json=_assign_bromo(curated_run))
    first = await _states(async_session_factory, m0, c13)
    await editor_client.patch(url, json=_assign_bromo(curated_run, fit_score=0.4))
    assert (await _row(async_session_factory, c13)).fit_score == 0.4

    await _undo(editor_client, curated_run, m0, BROMO["assigned_formula"])
    assert await _states(async_session_factory, m0, c13) == first


@pytest.mark.asyncio
async def test_the_undo_of_an_edit_that_restored_a_family_archives_it_again(
    editor_client, curated_run, async_session_factory
):
    """The run's formula is used again two edits later, which brings its family
    back; each undo from there leaves the family where that edit had it."""
    ids = (curated_run["m0_id"], curated_run["child_id"])
    before = await _states(async_session_factory, *ids)
    url = _url(curated_run, ids[0])
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    await editor_client.patch(url, json=body)
    await editor_client.patch(url, json={**body, "assigned_formula": "C3H8O3"})
    again = await editor_client.patch(
        url,
        json={
            "action": "promote_alternative",
            "alternative_index": 1,
            "expected_formula": "C6H12O6",
        },
    )
    assert again.status_code == 200, again.text
    assert (await _row(async_session_factory, ids[0])).source == "manual"
    assert (await _row(async_session_factory, ids[1])).role == "iso_child"

    await _undo(editor_client, curated_run, ids[0], "C3H8O3")
    assert (await _row(async_session_factory, ids[1])).role == "unassigned"
    await _undo(editor_client, curated_run, ids[0], "C7H16O5")
    await _undo(editor_client, curated_run, ids[0], "C6H12O6")
    assert await _states(async_session_factory, *ids) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["adduct", "run", "role"])
async def test_an_isotope_row_goes_back_only_under_its_compounds_m0_of_the_run(
    editor_client, curated_run, async_session_factory, pa_test_data, changed
):
    child, m0 = curated_run["child_id"], curated_run["m0_id"]
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    await editor_client.patch(_url(curated_run, child), json=body)
    other_run = None
    async with async_session_factory() as session:
        owner = await session.get(PeakAssignment, m0)
        if changed == "adduct":
            owner.ionization_mechanism_id = None
        elif changed == "role":
            owner.role = "reagent"
        else:
            other_run = gen_id()
            now = datetime.now(timezone.utc)
            session.add(
                PeakAssignmentRun(
                    peak_assignment_run_id=other_run,
                    sample_item_id=pa_test_data["sample_item_id"],
                    engine_version="0.1.0-test",
                    status="completed",
                    peak_assignment_run_utc_created=now - timedelta(hours=1),
                )
            )
            await session.flush()
            owner.peak_assignment_run_id = other_run
        await session.commit()
    try:
        await _undo(editor_client, curated_run, child, "C6H12O6")
        row = await _row(async_session_factory, child)
        assert (row.source, row.owner_peak_assignment_id) == ("database", None)
    finally:
        if other_run:
            async with async_session_factory() as session:
                await session.execute(
                    delete(PeakAssignmentRun).where(
                        PeakAssignmentRun.peak_assignment_run_id == other_run
                    )
                )
                await session.commit()


@pytest.mark.asyncio
async def test_an_isotope_row_shows_the_level_its_m0_was_committed_again_at(
    editor_client, curated_run, async_session_factory
):
    await _give_run_levels(async_session_factory, curated_run)
    child, m0 = curated_run["child_id"], curated_run["m0_id"]
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    await editor_client.patch(_url(curated_run, child), json=body)
    await editor_client.patch(
        _url(curated_run, m0), json={**body, "assigned_formula": "C6H12O6"}
    )
    owner = await _row(async_session_factory, m0)
    assert owner.level != "4a"
    await _undo(editor_client, curated_run, child, "C6H12O6")
    row = await _row(async_session_factory, child)
    assert (row.owner_peak_assignment_id, row.level) == (m0, owner.level)


@pytest.mark.asyncio
async def test_a_hand_line_put_back_is_linked_under_its_m0_again(
    editor_client, curated_run, async_session_factory
):
    """Its M0 was edited and undone while it read another compound, so its
    link is settled now and not read from its state."""
    blank, m0 = curated_run["blank_id"], curated_run["m0_id"]
    url = _url(curated_run, blank)
    await editor_client.patch(url, json=_hand_line(curated_run))
    await editor_client.patch(
        _url(curated_run, m0),
        json={**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]},
    )
    # Detached, so its state names no owner.
    await editor_client.patch(url, json=_hand_line(curated_run, formula="C12H22O11"))
    await _undo(editor_client, curated_run, m0, "C6H12O6")

    response = await _undo(editor_client, curated_run, blank, "C6H12O6")
    row = await _row(async_session_factory, blank)
    assert (row.source, row.owner_peak_assignment_id) == ("manual", m0)
    assert "Linked under C6H12O6's M0" in response.json()["message"]


@pytest.mark.asyncio
async def test_an_undo_says_which_hand_lines_it_detached(
    editor_client, curated_run, async_session_factory
):
    m0, blank = curated_run["m0_id"], curated_run["blank_id"]
    body = {**HAND, "ionization_mechanism_id": curated_run["mechanism_id"]}
    await editor_client.patch(_url(curated_run, m0), json=body)
    line = _hand_line(curated_run, formula="C7H16O5")
    await editor_client.patch(_url(curated_run, blank), json=line)
    assert (await _row(async_session_factory, blank)).owner_peak_assignment_id == m0

    response = await _undo(editor_client, curated_run, m0, "C6H12O6")
    row = await _row(async_session_factory, blank)
    assert (row.assigned_formula, row.owner_peak_assignment_id) == ("C7H16O5", None)
    assert "at m/z 250.5000, detached" in response.json()["message"]


# ---------------------------------------------------------------------------
# An M0's peak assigned by hand as one of its own isotope peaks (MAS-1393)
# ---------------------------------------------------------------------------


async def _edit(client, data: dict, row_id: str, body: dict) -> dict:
    response = await client.patch(_url(data, row_id), json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _glucose_m0(data: dict) -> dict:
    """The fixture's M0, committed by hand as the M0 it is."""
    return {
        "action": "set_assignment",
        "assigned_formula": "C6H12O6",
        "ion_formula": "C6H13O6+",
        "ionization_mechanism_id": data["mechanism_id"],
        "isotope_label": "M0",
        "fit_score": 0.95,
    }


def _archived_ids(row: PeakAssignment) -> list[str]:
    return [entry["peak_assignment_id"] for entry in archived_lines(row.provenance)]


async def _owned_by(async_session_factory, owner_id: str) -> set[str]:
    async with async_session_factory() as session:
        return set(
            (
                await session.execute(
                    select(PeakAssignment.peak_assignment_id).where(
                        PeakAssignment.owner_peak_assignment_id == owner_id
                    )
                )
            ).scalars()
        )


@pytest.mark.asyncio
async def test_a_hand_m0_assigned_as_its_own_isotope_releases_its_claimed_peak(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """#3741: the claimed 13C peak stayed under a row that is itself an
    isotope peak. It is demoted with the M0 it was claimed for, and comes
    back, still a claimed peak, when that M0 is assigned again."""
    asks_lines.peaks = _bromo_peaks()
    blank = curated_run["blank_id"]
    await _at_spectrum_height(async_session_factory, blank)
    c13 = await _line_row(async_session_factory, curated_run, "cur-4", "13C")
    await _edit(editor_client, curated_run, blank, _assign_bromo(curated_run))
    assert await _owned_by(async_session_factory, blank) == {c13}

    edit = await _edit(
        editor_client,
        curated_run,
        blank,
        _assign_bromo(curated_run, isotope_label="13C"),
    )
    assert (
        f"1 isotope peak of 'C6H11BrO5', at m/z {_bromo_line('13C'):.4f}, "
        "demoted to unassigned." in edit["message"]
    )
    assert [record["peak_assignment_id"] for record in edit["data"]] == [blank, c13]
    row = await _row(async_session_factory, blank)
    assert (row.role, row.owner_peak_assignment_id) == ("iso_child", None)
    assert await _owned_by(async_session_factory, blank) == set()
    assert _archived_ids(row) == [c13]
    released = await _row(async_session_factory, c13)
    assert (released.role, released.tier, released.assigned_formula) == (
        "unassigned",
        "unassigned",
        None,
    )

    undo = await _edit(editor_client, curated_run, blank, _assign_bromo(curated_run))
    assert "1 isotopologue of 'C6H11BrO5' restored." in undo["message"]
    m0 = await _row(async_session_factory, blank)
    assert (m0.role, _archived_ids(m0)) == ("M0", [])
    restored = await _row(async_session_factory, c13)
    assert (restored.role, restored.owner_peak_assignment_id, restored.source) == (
        "iso_child",
        blank,
        "manual",
    )
    assert restored.provenance["manual"]["action"] == "claim_isotope_peak"
    assert (restored.tier, restored.level) == (m0.tier, m0.level)


@pytest.mark.asyncio
@pytest.mark.parametrize("undo_by", ["promote_alternative", "set_assignment"])
async def test_a_runs_m0_assigned_as_its_own_isotope_releases_its_family(
    editor_client, curated_run, async_session_factory, undo_by
):
    """A run's isotope peak is demoted and archived, one a person assigned is
    detached and keeps its formula, and the engine's verdict on the M0 goes.
    The M0 assigned again brings the family back; only promoting the displaced
    winner brings its verdict back."""
    m0_id, child_id = curated_run["m0_id"], curated_run["child_id"]
    hand = curated_run["blank_id"]
    await _edit(editor_client, curated_run, hand, _hand_line(curated_run))
    assert await _owned_by(async_session_factory, m0_id) == {child_id, hand}

    edit = await _edit(editor_client, curated_run, m0_id, _hand_line(curated_run))
    assert (
        "1 isotope peak of 'C6H12O6', at m/z 182.0741, demoted to unassigned. "
        "1 isotope peak of C6H12O6 assigned by hand, at m/z 250.5000, detached"
        in edit["message"]
    )
    assert "No M0 of C6H12O6 in this run" in edit["message"]
    assert [record["peak_assignment_id"] for record in edit["data"]] == [
        m0_id,
        child_id,
        hand,
    ]
    row = await _row(async_session_factory, m0_id)
    assert (row.role, row.owner_peak_assignment_id) == ("iso_child", None)
    assert (row.engine_tier, row.engine_level) == (None, None)
    assert _archived_ids(row) == [child_id]
    assert await _owned_by(async_session_factory, m0_id) == set()
    child = await _row(async_session_factory, child_id)
    assert (child.role, child.assigned_formula, child.level) == (
        "unassigned",
        None,
        None,
    )
    line = await _row(async_session_factory, hand)
    # A line with no M0 in the run states no level of its own (peaky's
    # isotope children carry none, MAS-1634).
    assert (line.role, line.assigned_formula, line.level) == (
        "iso_child",
        "C6H12O6",
        None,
    )
    assert line.provenance["manual"]["detached_from"] == m0_id
    assert line.provenance["identification_level"]["inherited_from"] is None

    body = (
        {
            "action": "promote_alternative",
            "alternative_index": 0,
            "expected_formula": "C6H12O6",
        }
        if undo_by == "promote_alternative"
        else _glucose_m0(curated_run)
    )
    undo = await _edit(editor_client, curated_run, m0_id, body)
    assert "1 isotopologue of 'C6H12O6' restored." in undo["message"]
    assert "1 isotope peak assigned by hand linked under it" in undo["message"]
    row = await _row(async_session_factory, m0_id)
    assert (row.role, _archived_ids(row)) == ("M0", [])
    assert (row.engine_tier, row.engine_level) == (
        ("candidate", "4b") if undo_by == "promote_alternative" else (None, None)
    )
    assert await _owned_by(async_session_factory, m0_id) == {child_id, hand}
    child = await _row(async_session_factory, child_id)
    assert (child.role, child.source) == ("iso_child", "database")


@pytest.mark.asyncio
async def test_an_archived_family_waits_for_its_m0_not_its_isotope(
    editor_client, curated_run, async_session_factory
):
    """Replaced, the compound comes back as one of its own isotope peaks: its
    archived family stays archived, and comes back with the M0."""
    m0_id, child_id = curated_run["m0_id"], curated_run["child_id"]
    await _edit(
        editor_client,
        curated_run,
        m0_id,
        {"action": "promote_alternative", "alternative_index": 0},
    )

    edit = await _edit(editor_client, curated_run, m0_id, _hand_line(curated_run))
    assert "restored" not in edit["message"]
    row = await _row(async_session_factory, m0_id)
    assert (row.role, _archived_ids(row)) == ("iso_child", [child_id])
    child = await _row(async_session_factory, child_id)
    assert (child.role, child.owner_peak_assignment_id) == ("unassigned", None)

    await _edit(editor_client, curated_run, m0_id, _glucose_m0(curated_run))
    row = await _row(async_session_factory, m0_id)
    assert (row.role, _archived_ids(row)) == ("M0", [])
    assert await _owned_by(async_session_factory, m0_id) == {child_id}


@pytest.mark.asyncio
async def test_an_isotope_row_assigned_as_the_m0_drops_the_isotopes_verdict(
    editor_client, curated_run, async_session_factory
):
    """The engine judged the row as an isotope peak, not as the M0 it is
    assigned as now, so its verdict goes."""
    child_id = curated_run["child_id"]
    await _edit(editor_client, curated_run, child_id, _glucose_m0(curated_run))
    row = await _row(async_session_factory, child_id)
    assert (row.role, row.engine_tier, row.engine_level) == ("M0", None, None)


@pytest.mark.asyncio
async def test_a_family_an_earlier_build_left_under_an_isotope_row_stays_with_its_m0(
    editor_client, curated_run, async_session_factory
):
    """Before MAS-1393 an M0 assigned as its own isotope kept its family and
    verdict. Assigning it as the M0 again, the way out of that state, keeps
    them rather than stripping the family first."""
    m0_id, child_id = curated_run["m0_id"], curated_run["child_id"]
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, m0_id)
        row.role, row.isotope_label = "iso_child", "M+1"
        await session.commit()

    edit = await _edit(editor_client, curated_run, m0_id, _glucose_m0(curated_run))
    assert "demoted" not in edit["message"]
    row = await _row(async_session_factory, m0_id)
    assert (row.role, row.engine_tier, row.engine_level) == ("M0", "candidate", "4b")
    assert await _owned_by(async_session_factory, m0_id) == {child_id}


@pytest.mark.asyncio
async def test_an_m0_with_no_family_assigned_again_keeps_its_verdict(
    editor_client, curated_run, async_session_factory
):
    """The row's role says it was the M0, where no family does."""
    m0_id = curated_run["m0_id"]
    async with async_session_factory() as session:
        await session.delete(await session.get(PeakAssignment, curated_run["child_id"]))
        await session.commit()

    await _edit(editor_client, curated_run, m0_id, _glucose_m0(curated_run))
    row = await _row(async_session_factory, m0_id)
    assert (row.role, row.engine_tier, row.engine_level) == ("M0", "candidate", "4b")


@pytest.mark.asyncio
async def test_an_archived_family_waits_for_its_own_adduct(
    editor_client, curated_run, async_session_factory
):
    """The same formula's M0 under another adduct is another compound: the
    family archived under the first stays archived."""
    m0_id, child_id = curated_run["m0_id"], curated_run["child_id"]
    await _edit(
        editor_client,
        curated_run,
        m0_id,
        {"action": "promote_alternative", "alternative_index": 0},
    )
    other_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=other_id,
                ionization_mechanism_polarity="+",
                ionization_mechanism=f"+Na+ ({other_id})",
            )
        )
        await session.commit()
    try:
        await _edit(
            editor_client,
            curated_run,
            m0_id,
            {**_glucose_m0(curated_run), "ionization_mechanism_id": other_id},
        )
        row = await _row(async_session_factory, m0_id)
        assert (row.role, _archived_ids(row)) == ("M0", [child_id])
        assert await _owned_by(async_session_factory, m0_id) == set()
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(IonizationMechanism).where(
                    IonizationMechanism.ionization_mechanism_id == other_id
                )
            )
            await session.commit()


# ---------------------------------------------------------------------------
# A corrected formula claims the old one's isotope peaks it finds (MAS-1366)
# ---------------------------------------------------------------------------

#: The fixture's M0 peak read as the bromine compound's, its 81Br line on the
#: peak of the fixture's M+1 row of C6H12O6, `cur-2`, and its 13C lines absent.
CORRECTED_PEAKS = [
    ("cur-1", _bromo_line("M0"), 1000.0, 100.0),
    ("cur-2", _bromo_line("81Br"), 970.0, 97.0),
    ("cur-high", 400.0, 30.0, 3.0),
]

GLUCOSE_BACK = {
    "action": "promote_alternative",
    "alternative_index": 0,
    "expected_formula": "C6H12O6",
}


async def _correct_to_bromo(editor_client, data, asks_lines, factory, peaks=None):
    """Correct the fixture's C6H12O6 M0 to the bromine compound by hand."""
    asks_lines.peaks = CORRECTED_PEAKS if peaks is None else peaks
    await _at_spectrum_height(factory, data["m0_id"])
    response = await editor_client.patch(
        _url(data, data["m0_id"]), json=_assign_bromo(data)
    )
    assert response.status_code == 200, response.text
    return response


def _undone(row: PeakAssignment) -> dict:
    """The record of the last edit undone on a row."""
    return row.provenance["undone"]["edits"][-1]


def _answered(response) -> list[str]:
    return [record["peak_assignment_id"] for record in response.json()["data"]]


async def _assert_claimed_by_the_correction(factory, data) -> None:
    """`cur-2` is the corrected M0's 81Br peak, claimed by this edit, and the
    M0 still keeps the old isotope peak's archive entry."""
    m0 = await _row(factory, data["m0_id"])
    line = await _row(factory, data["child_id"])
    assert (line.role, line.owner_peak_assignment_id, line.source) == (
        "iso_child",
        data["m0_id"],
        "manual",
    )
    assert (line.assigned_formula, line.isotope_label) == (
        BROMO["assigned_formula"],
        "81Br",
    )
    at = m0.provenance["manual"]["at"]
    claim = dict(line.provenance["manual"])
    # The row the claim took: the old formula's peak, demoted by this edit.
    assert claim.pop("replaced")["provenance"]["manual"]["at"] == at
    assert claim == {
        "action": "claim_isotope_peak",
        "claimed_by": data["m0_id"],
        "user_id": line.provenance["manual"]["user_id"],
        "at": at,
    }
    # The old isotope peak, once: the demotion pushed it, the claim did not.
    assert [entry["assigned_formula"] for entry in line.alternatives] == ["C6H12O6"]
    archived = [
        (entry["peak_assignment_id"], entry["owner_formula"], entry["at"])
        for entry in m0.provenance["manual"]["demoted"]
    ]
    assert archived == [(data["child_id"], "C6H12O6", at)]


@pytest.mark.asyncio
async def test_a_corrected_formula_claims_the_old_formulas_peak_it_finds(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """The reviewer's repro: the 81Br isotope of the new formula sits on the
    peak the same click took from C6H12O6. That peak was free for this edit,
    and the message names it once, as claimed."""
    response = await _correct_to_bromo(
        editor_client, curated_run, asks_lines, async_session_factory
    )
    await _assert_claimed_by_the_correction(async_session_factory, curated_run)
    message = response.json()["message"]
    assert "Claimed 1 isotope peak of it: 81Br at m/z 182.0741." in message
    assert "not claimed" not in message
    assert "demoted to unassigned" not in message
    assert _answered(response).count(curated_run["child_id"]) == 1


@pytest.mark.asyncio
async def test_the_undo_puts_the_claimed_peak_back_and_a_new_correction_claims_it(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """Promoting C6H12O6 back returns `cur-2` as the run's isotope peak it
    was, not demoted as the bromine compound's. Correcting once more claims
    it again."""
    await _correct_to_bromo(
        editor_client, curated_run, asks_lines, async_session_factory
    )
    undo = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]), json=GLUCOSE_BACK
    )
    assert undo.status_code == 200, undo.text

    child = await _row(async_session_factory, curated_run["child_id"])
    assert (child.role, child.owner_peak_assignment_id, child.source) == (
        "iso_child",
        curated_run["m0_id"],
        "database",
    )
    assert (child.assigned_formula, child.isotope_label) == ("C6H12O6", "M+1")
    assert (child.tier, child.engine_tier, child.engine_level) == (
        "assigned",
        "below_assignability",
        "5a",
    )
    assert child.fit_score == pytest.approx(0.88)
    assert {
        key: value
        for key, value in child.provenance.items()
        if key != "identification_level"
    } == {"plausibility": 0.9, "evidence": 0.79, "score_version": "v2-test"}
    assert child.alternatives is None
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert "manual" not in m0.provenance
    assert _undone(m0)["restored"] == [curated_run["child_id"]]
    assert archived_lines(m0.provenance) == []
    message = undo.json()["message"]
    assert "1 isotopologue of 'C6H12O6' restored." in message
    assert "demoted to unassigned" not in message
    assert _answered(undo).count(curated_run["child_id"]) == 1

    await _correct_to_bromo(
        editor_client, curated_run, asks_lines, async_session_factory
    )
    await _assert_claimed_by_the_correction(async_session_factory, curated_run)


@pytest.mark.asyncio
async def test_a_peak_an_earlier_edit_demoted_is_still_refused(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """C6H12O6 replaced first by a formula with no isotope on `cur-2`: the
    peak it demoted then was left so by an override, and the bromine
    compound committed later names it and leaves it."""
    asks_lines.peaks = CORRECTED_PEAKS
    first = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C7H16O5",
            "ion_formula": "C7H17O5+",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "isotope_label": "M0",
            "fit_score": 0.95,
        },
    )
    assert first.status_code == 200, first.text
    demoted_at = (
        await _row(async_session_factory, curated_run["child_id"])
    ).provenance["manual"]["at"]

    response = await _correct_to_bromo(
        editor_client, curated_run, asks_lines, async_session_factory
    )
    child = await _row(async_session_factory, curated_run["child_id"])
    assert (child.role, child.owner_peak_assignment_id) == ("unassigned", None)
    assert child.provenance["manual"]["action"] == "demote_isotopologue"
    assert child.provenance["manual"]["at"] == demoted_at
    message = response.json()["message"]
    assert "Claimed" not in message
    assert (
        "81Br isotope found at m/z 182.0741, not claimed: unassigned, left so by "
        "hand or by an override." in message
    )


@pytest.mark.asyncio
async def test_a_demoted_peak_the_new_formula_has_no_isotope_on_stays_demoted(
    editor_client, curated_run, asks_lines, async_session_factory
):
    response = await _correct_to_bromo(
        editor_client,
        curated_run,
        asks_lines,
        async_session_factory,
        peaks=[peak for peak in CORRECTED_PEAKS if peak[0] != "cur-2"],
    )
    child = await _row(async_session_factory, curated_run["child_id"])
    assert (child.role, child.owner_peak_assignment_id) == ("unassigned", None)
    assert child.provenance["manual"]["action"] == "demote_isotopologue"
    message = response.json()["message"]
    assert "Claimed" not in message
    assert (
        "1 isotope peak of 'C6H12O6', at m/z 182.0741, demoted to unassigned."
        in message
    )
    assert _answered(response).count(curated_run["child_id"]) == 1


@pytest.mark.asyncio
async def test_a_claimed_peak_a_person_set_since_is_not_put_back_by_the_undo(
    editor_client, curated_run, asks_lines, async_session_factory
):
    await _correct_to_bromo(
        editor_client, curated_run, asks_lines, async_session_factory
    )
    set_by_hand = await editor_client.patch(
        _url(curated_run, curated_run["child_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C3H8O3",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "fit_score": 0.95,
        },
    )
    assert set_by_hand.status_code == 200, set_by_hand.text

    undo = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]), json=GLUCOSE_BACK
    )
    assert undo.status_code == 200, undo.text
    child = await _row(async_session_factory, curated_run["child_id"])
    assert (child.assigned_formula, child.owner_peak_assignment_id) == (
        "C3H8O3",
        None,
    )
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert _undone(m0)["restore_skipped"] == [curated_run["child_id"]]
    assert "curated by hand since" in undo.json()["message"]


@pytest.mark.asyncio
async def test_a_peak_claimed_at_another_instant_is_not_put_back_by_the_undo(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """Only the claim the correction made at its own instant goes back: a
    claim recorded at another one is demoted with the bromine compound."""
    await _correct_to_bromo(
        editor_client, curated_run, asks_lines, async_session_factory
    )
    async with async_session_factory() as session:
        child = await session.get(PeakAssignment, curated_run["child_id"])
        provenance = deepcopy(child.provenance)
        provenance["manual"]["at"] = "2026-01-01T00:00:00+00:00"
        child.provenance = provenance
        await session.commit()

    undo = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]), json=GLUCOSE_BACK
    )
    assert undo.status_code == 200, undo.text
    child = await _row(async_session_factory, curated_run["child_id"])
    assert (child.role, child.owner_peak_assignment_id) == ("unassigned", None)
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert _undone(m0)["restore_skipped"] == [curated_run["child_id"]]
    assert (
        "1 isotope peak of 'C6H11BrO5', at m/z 182.0741, demoted to unassigned."
        in undo.json()["message"]
    )


@pytest.mark.asyncio
async def test_the_undo_puts_the_claimed_peak_back_through_a_later_correction(
    editor_client, curated_run, asks_lines, async_session_factory
):
    """C6H12O6, then the bromine compound, which claims `cur-2`, then a
    formula with no isotope there, which demotes it as the bromine
    compound's. Each later state of `cur-2` is this M0's own edit, archived
    on it, so promoting C6H12O6 back still puts the run's isotope peak back,
    and the archive keeps no entry of the states the undo took back."""
    await _correct_to_bromo(
        editor_client, curated_run, asks_lines, async_session_factory
    )
    again = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={
            "action": "set_assignment",
            "assigned_formula": "C7H16O5",
            "ion_formula": "C7H17O5+",
            "ionization_mechanism_id": curated_run["mechanism_id"],
            "isotope_label": "M0",
            "fit_score": 0.95,
        },
    )
    assert again.status_code == 200, again.text
    child = await _row(async_session_factory, curated_run["child_id"])
    assert (child.role, child.provenance["manual"]["action"]) == (
        "unassigned",
        "demote_isotopologue",
    )
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    alternatives = [entry["assigned_formula"] for entry in m0.alternatives]

    undo = await editor_client.patch(
        _url(curated_run, curated_run["m0_id"]),
        json={**GLUCOSE_BACK, "alternative_index": alternatives.index("C6H12O6")},
    )
    assert undo.status_code == 200, undo.text
    child = await _row(async_session_factory, curated_run["child_id"])
    assert (child.role, child.owner_peak_assignment_id, child.source) == (
        "iso_child",
        curated_run["m0_id"],
        "database",
    )
    assert (child.assigned_formula, child.isotope_label) == ("C6H12O6", "M+1")
    m0 = await _row(async_session_factory, curated_run["m0_id"])
    assert m0.provenance["manual"]["restored"] == [curated_run["child_id"]]
    assert "restore_skipped" not in m0.provenance["manual"]
    assert "demoted" not in m0.provenance["manual"]
    message = undo.json()["message"]
    assert "1 isotopologue of 'C6H12O6' restored." in message
    assert "curated by hand since" not in message
