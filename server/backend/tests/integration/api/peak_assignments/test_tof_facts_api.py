# ruff: noqa: F811 - the batch and its fixtures come from test_batch_checks_api
"""Integration tests for the instrument class and the TOF test set (MAS-1709).

On the batch the isotope checks' tests seed (``test_batch_checks_api``), each
sample's class recorded where a reader outside a run finds its model (the run
sample's in its run's config, the others' where a run-less pass keeps it) and
each file given a TOF calibration record. The rules are the pure tests'
(``unit/.../test_tof_facts.py``); what is proven here is the step's contract
against the database: the batch's class and axis read off those records, each
batch peak that reads a formula given its record, the consensus keeping it
while its reading stands, an Orbitrap pass taking it off, and nothing else
moving. See ``tof_facts.py``.
"""

import numpy as np
import pytest
from sqlalchemy import select, update
from test_batch_checks_api import (  # noqa: F401 - the batch and its fixtures
    N_SAMPLES,
    RUN_SAMPLE,
    _anchors,
    _fold,
    checks_batch,
    noisy,
)

from mascope_backend.api.new.peak_assignments.batch_peaks import is_stale
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    recompute_batch_consensus,
)
from mascope_backend.api.new.peak_assignments.model_readers import (
    record_sample_model,
)
from mascope_backend.api.new.peak_assignments.tof_facts import record_tof_test_set
from mascope_backend.db import (
    BatchPeakOccurrence,
    PeakAssignment,
    PeakAssignmentRun,
    Sample,
    SampleFile,
)
from mascope_tools.composition.ms2.subformula import ion_mz
from mascope_tools.composition.tof_test_set import instrument_class_record


pytestmark = pytest.mark.asyncio

TOF = instrument_class_record(9_000.0, "tof")
ORBI = instrument_class_record(120_000.0, "orbi")

#: Each file's TOF calibration record: three lines the fit kept.
CALIBRATION = {
    "status": "ok",
    "quality": {
        "points": [
            {"ion": ion, "target_mz": mz, "residual_ppm": 0.1, "retained": True}
            for ion, mz in (
                ("NO3-", 61.98837),
                ("HNO3NO3-", 124.98401),
                ("C2HF3O2NO3-", 175.98123),
            )
        ]
    },
}


# Read off the stored provenance by the name the step writes, not through the
# constant: a renamed key orphans every record a server holds.
def _record_of(anchor):
    record = (anchor.provenance or {}).get("tof_test_set")
    return None if is_stale(record) else record


async def _record(session_factory, checks_batch, klass=TOF, profile="BR"):
    """Each sample's class where its model is read, but the last's; every
    file a TOF calibration."""
    samples = checks_batch["samples"]
    async with session_factory() as session:
        await session.execute(
            update(PeakAssignmentRun)
            .where(PeakAssignmentRun.sample_item_id == samples[RUN_SAMPLE])
            .values(
                config={
                    "measurement_model": {"instrument_class": klass},
                    "resolved_profile": {"profile": profile},
                }
            )
        )
        files = (
            (
                await session.execute(
                    select(Sample.filename).where(
                        Sample.sample_batch_id == checks_batch["batch_id"]
                    )
                )
            )
            .scalars()
            .all()
        )
        await session.execute(
            update(SampleFile)
            .where(SampleFile.filename.in_(files))
            .values(mz_calibration=CALIBRATION)
        )
        await session.commit()
    for i in range(1, N_SAMPLES - 1):
        await record_sample_model(
            samples[f"S{i:02d}"], {"measurement_model": {"instrument_class": klass}}
        )
    return await record_tof_test_set(
        checks_batch["batch_id"], batch_peak_run_id="run-level"
    )


async def test_the_test_set_is_recorded_and_nothing_moves(
    async_session_factory, checks_batch
):
    batch_id = checks_batch["batch_id"]
    before = await _anchors(async_session_factory, batch_id)
    outcome = await _record(async_session_factory, checks_batch)
    anchors = await _anchors(async_session_factory, batch_id)

    data = outcome["data"]
    assert outcome["status"] == "success"
    instrument = data["instrument"]
    assert (instrument["class"], instrument["r200"]) == ("tof", 9_000.0)
    assert (instrument["samples"], instrument["samples_unrecorded"]) == (N_SAMPLES, 1)
    assert instrument["tof_test_set"] is True
    # Every file's three lines: the axis sits at their residual, its sigma
    # at the floor.
    axis = data["axis"]["axis"]
    assert (axis["mu_ppm"], axis["sigma_ppm"], axis["ions"]) == (0.1, 2.0, 3)
    # The sample its run recorded no class for is read by its file, an
    # Orbitrap one here, which takes no part in a TOF axis.
    assert data["axis"]["files_with_points"] == N_SAMPLES - 1
    # A bromide batch: the probe ran.
    assert data["carryover"]["adduct"] == "[M+NO3]-"

    bromide = _record_of(anchors["p"])
    assert bromide["batch_peak_run_id"] == "run-level"
    assert (bromide["formula"], bromide["ion_formula"]) == ("C2H4O2", "C2H4BrO2-")
    exact = ion_mz("C2H4BrO2-")
    assert bromide["error_ppm"] == pytest.approx(
        (bromide["pooled_mz"] - exact) / exact * 1e6, abs=1e-3
    )
    assert bromide["z"] == pytest.approx((bromide["error_ppm"] - 0.1) / 2.0, abs=0.01)
    assert bromide["tof_off_window"] is (abs(bromide["z"]) > 3)
    # Read at its members' median m/z, each recovered from its stored offset
    # from the anchor's frozen m/z: the members its position is read over.
    async with async_session_factory() as session:
        offsets = (
            (
                await session.execute(
                    select(BatchPeakOccurrence.mz_delta_ppm).where(
                        BatchPeakOccurrence.batch_peak_id == anchors["p"].batch_peak_id
                    )
                )
            )
            .scalars()
            .all()
        )
    assert bromide["members"] == len(offsets) > 1
    member_mz = [anchors["p"].mz * (1 + (o or 0.0) * 1e-6) for o in offsets]
    assert bromide["pooled_mz"] == pytest.approx(float(np.median(member_mz)), abs=1e-6)
    m2 = next(line for line in bromide["lines"] if line["nominal"] == 2)
    assert m2["fact"] is True
    # A reagent line, and a line no one reads, get none.
    assert _record_of(anchors["core"]) is None
    assert _record_of(anchors["line"]) is None
    assert data["peaks_recorded"] == sum(
        1 for anchor in anchors.values() if anchor and _record_of(anchor)
    )

    # Nothing else moved.
    for key, anchor in anchors.items():
        if anchor is None:
            continue
        assert anchor.consensus_formula == before[key].consensus_formula
        assert anchor.consensus_tier == before[key].consensus_tier
        assert {
            k: v for k, v in (anchor.provenance or {}).items() if k != "tof_test_set"
        } == (before[key].provenance or {})


async def test_the_consensus_keeps_the_record_while_the_reading_stands(
    async_session_factory, checks_batch
):
    batch_id = checks_batch["batch_id"]
    await _record(async_session_factory, checks_batch)
    anchors = await _anchors(async_session_factory, batch_id)
    await recompute_batch_consensus(
        batch_id, {anchor.batch_peak_id for anchor in anchors.values() if anchor}
    )
    anchors = await _anchors(async_session_factory, batch_id)
    assert _record_of(anchors["x"]) is not None
    for i in range(N_SAMPLES):
        await _fold(checks_batch, i, overrides={"x": ("C11H20O3", "C11H20O3^NO3-")})
    anchors = await _anchors(async_session_factory, batch_id)
    assert _record_of(anchors["x"]) is None
    assert is_stale(anchors["x"].provenance["tof_test_set"])
    assert _record_of(anchors["p"]) is not None


async def test_an_orbitrap_pass_records_its_class_and_takes_the_records_off(
    async_session_factory, checks_batch
):
    batch_id = checks_batch["batch_id"]
    await _record(async_session_factory, checks_batch)
    outcome = await _record(async_session_factory, checks_batch, klass=ORBI)
    anchors = await _anchors(async_session_factory, batch_id)

    data = outcome["data"]
    assert data["instrument"]["class"] == "orbitrap"
    assert data["instrument"]["assessed"] is True
    assert "axis" not in data and "carryover" not in data
    assert all(
        "tof_test_set" not in (anchor.provenance or {})
        for anchor in anchors.values()
        if anchor
    )


async def test_a_record_for_a_reading_the_peak_left_is_not_written(
    async_session_factory, checks_batch
):
    # A fold or a curation between the step's read and its write: the record
    # names a reading the batch peak no longer holds, and is left out.
    from mascope_backend.api.new.peak_assignments.tof_facts import _write_records

    batch_id = checks_batch["batch_id"]
    anchors = await _anchors(async_session_factory, batch_id)
    bromide = anchors["p"]
    record = {
        "ion_formula": "C3H8BrO-",
        "formula": "C3H8O",
        "ionization_mechanism_id": bromide.ionization_mechanism_id,
        "pooled_mz": 150.0,
    }
    assert await _write_records(batch_id, {bromide.batch_peak_id: record}) == 1
    anchors = await _anchors(async_session_factory, batch_id)
    assert "tof_test_set" not in (anchors["p"].provenance or {})


async def test_a_members_split_record_reads_the_hno3_twin(
    async_session_factory, checks_batch
):
    # The run sample's bromide row records its split (MAS-1702): the batch's
    # grid holds [M+Br]-, so its HNO3 twin reads the ion too.
    split = {
        "ion": "C2H4BrO2-",
        "channel": "[M+Br]-",
        "grid": ["[M+Br]-", "[M-H]-"],
        "space": {
            "profile": "BR",
            "context": None,
            "element_ranges": "C0-40 H0-80 N0-4 O0-20 Br0-1",
            "nox_skeleton": False,
        },
    }
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, checks_batch["run_rows"]["p"])
        row.provenance = {**(row.provenance or {}), "peak_facts": {"split": split}}
        await session.commit()
    await _record(async_session_factory, checks_batch)
    anchors = await _anchors(async_session_factory, checks_batch["batch_id"])

    twins = _record_of(anchors["p"])["twins"]
    assert twins["channels"] == ["[M+HNO3+Br]-"]
    [twin] = twins["readings"]
    assert twin["mechanism"] == "[M+HNO3+Br]-"


async def test_a_members_stored_facts_name_its_setters(
    async_session_factory, checks_batch
):
    # The member rows the silicon chain asks are read with the parts of their
    # provenance the evidence and the setters read: the evidence and the
    # plausibility its run stored, the gate's z, and MAS-1708's fluorine count
    # and refuted ladder.
    from mascope_backend.api.new.peak_assignments.tof_facts import (
        _member_rows,
        evidence_of,
        setters_of,
    )

    ids = [checks_batch["run_rows"]["p"], checks_batch["run_rows"]["x"]]
    async with async_session_factory() as session:
        row = await session.get(PeakAssignment, ids[0])
        row.provenance = {
            **(row.provenance or {}),
            "mass_gate": {"mass_z": 6.5},
            "peak_facts": {
                "fluorine": {"f": 4, "confirmed_by": [], "unconfirmed": True},
                "cf2_ladder": {"refuted_by": {"by": "13c_line"}, "lifts": False},
            },
            "evidence": 0.4321,
            "plausibility": 0.05,
        }
        await session.commit()
    rows = await _member_rows(ids)

    stored = rows[ids[0]]["provenance"]
    assert stored["mass_gate"] == {"mass_z": 6.5}
    assert stored["peak_facts"]["fluorine"]["unconfirmed"] is True
    assert stored["peak_facts"]["cf2_ladder"] == {"refuted_by": {"by": "13c_line"}}
    assert (stored["evidence"], stored["plausibility"]) == (0.4321, 0.05)
    assert evidence_of(rows[ids[0]]) == 0.4321
    assert setters_of(rows[ids[0]], None) == [
        "plausibility_floor",
        "mass_z",
        "refuted_fluorine_ladder",
    ]
    bare = rows[ids[1]]["provenance"]["peak_facts"]
    assert not {"fluorine", "cf2_ladder"} & set(bare)
