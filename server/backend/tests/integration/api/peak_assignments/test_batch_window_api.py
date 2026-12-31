# ruff: noqa: F811 - the batch and its fixtures come from test_batch_checks_api
"""Integration tests for the batch's calibrated windows (MAS-1697).

On the batch the isotope checks' tests seed (``test_batch_checks_api``), each
sample's window recorded where a reader outside a run finds its model: the
run sample's in its run's config, the others' where a run-less pass keeps it
(``model_readers.record_sample_model``), and one sample none. The rules are
the pure tests' (``unit/.../test_calibrated_window.py``); what is proven here
is the step's contract: the windows read off those records, each batch peak
that reads a formula given its position, the consensus keeping that record
while its reading stands, and nothing else moving. See ``batch_window.py``.
Where the samples recorded their level space, each such peak's record holds
its competitors in its ionization mode's space (MAS-1698,
``level_competitors``).
"""

import pytest
from sqlalchemy import update
from test_batch_checks_api import (  # noqa: F401 - the batch and its fixtures
    N_SAMPLES,
    NOTATIONS,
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
from mascope_backend.api.new.peak_assignments.batch_window import (
    record_batch_windows,
)
from mascope_backend.api.new.peak_assignments.model_readers import (
    record_sample_model,
)
from mascope_backend.db import (
    BatchPeak,
    IonizationMode,
    PeakAssignment,
    PeakAssignmentRun,
    SampleItem,
)
from mascope_backend.db.id import gen_id
from mascope_tools.composition import profiles as P
from mascope_tools.composition.ms2.subformula import ion_mz


pytestmark = pytest.mark.asyncio

#: The run sample's window: calibrated alone.
ALONE = {
    "calibrated_alone": True,
    "mu_ppm": 0.1,
    "sigma_ppm": 0.2,
    "anchors": 25,
    "anchor_median_ppm": 0.1,
    "instrument": "orbi",
    "committed_mz": [60.0, 300.0],
    "pool_rows": [],
}


def _short(centre: float) -> dict:
    """A sample short of its own window, with too few anchors to centre a
    lent window of its own but some to centre the run's."""
    return {
        "calibrated_alone": False,
        "anchors": 3,
        "anchor_median_ppm": centre,
        "instrument": "orbi",
        "committed_mz": [60.0, 300.0],
        "pool_rows": [],
    }


# Read off the stored provenance by the name the step writes, not through the
# constant: a renamed key orphans every record a server holds.
def _window(anchor):
    record = (anchor.provenance or {}).get("calibrated_window")
    return None if is_stale(record) else record


async def _record(session_factory, checks_batch):
    """Each sample's window where its model is read, but the last's."""
    samples = checks_batch["samples"]
    async with session_factory() as session:
        await session.execute(
            update(PeakAssignmentRun)
            .where(PeakAssignmentRun.sample_item_id == samples[RUN_SAMPLE])
            .values(config={"measurement_model": {"calibrated_window": ALONE}})
        )
        await session.commit()
    for i in range(1, N_SAMPLES - 1):
        await record_sample_model(
            samples[f"S{i:02d}"],
            {"measurement_model": {"calibrated_window": _short(0.1 * i)}},
        )
    return await record_batch_windows(
        checks_batch["batch_id"], batch_peak_run_id="run-level"
    )


async def test_the_windows_are_recorded_and_nothing_moves(
    async_session_factory, checks_batch
):
    batch_id = checks_batch["batch_id"]
    samples = checks_batch["samples"]
    before = await _anchors(async_session_factory, batch_id)
    outcome = await _record(async_session_factory, checks_batch)
    anchors = await _anchors(async_session_factory, batch_id)

    data = outcome["data"]
    assert outcome["status"] == "success"
    assert (data["samples"], data["samples_unrecorded"]) == (N_SAMPLES - 1, 1)
    # The suite's samples and peaks name no ionization mode: one window set.
    [windows] = data["window_sets"]
    assert windows["ionization_mode_id"] is None
    assert windows["samples"] == N_SAMPLES - 1
    assert windows["run_window"] == {
        "mu_ppm": 0.1,
        "sigma_ppm": 0.2,
        "from": "own",
        "samples": 1,
    }
    # No pool rows: the short samples take their own centres and the run sigma.
    assert windows["pool"]["calibrates"] is False
    assert windows["windows"][samples["S02"]] == {
        "mu_ppm": 0.2,
        "sigma_ppm": 0.2,
        "source": "run",
        "width": "run",
        "centre": "own",
    }
    assert samples[f"S{N_SAMPLES - 1:02d}"] not in windows["windows"]
    assert "run window +0.10 +- 0.20 ppm" in outcome["message"]

    bromide = _window(anchors["p"])
    assert bromide["batch_peak_run_id"] == "run-level"
    assert (bromide["formula"], bromide["ion_formula"]) == ("C2H4O2", "C2H4BrO2-")
    exact = ion_mz("C2H4BrO2-")
    assert bromide["error_ppm"] == pytest.approx(
        (bromide["pooled_mz"] - exact) / exact * 1e6, abs=1e-3
    )
    assert bromide["z"] == pytest.approx((bromide["error_ppm"] - 0.1) / 0.2, abs=0.01)
    # Each member in its sample's window; the sample with no record has none.
    assert set(bromide["members"]) == {
        samples[f"S{i:02d}"] for i in range(N_SAMPLES - 1)
    }
    # Its homologue chains, recorded beside it (MAS-1705): each recorded
    # peak's, counted on the step.
    chains = bromide["series_chains"]
    assert chains["ch2_size"] >= 1 and chains["tolerance_ppm"] == pytest.approx(0.6)
    assert data["series_chains"]["peaks_read"] == data["peaks_recorded"]
    # A labelled cluster's ion has its m/z too.
    assert _window(anchors["x"])["ion_formula"] == "C10H16O4^NO3-"
    # A reagent line, and a line no one reads, state no level and get none.
    assert _window(anchors["core"]) is None
    assert _window(anchors["line"]) is None

    # Nothing else moved.
    for key, anchor in anchors.items():
        if anchor is None:
            continue
        assert anchor.consensus_formula == before[key].consensus_formula
        assert anchor.consensus_tier == before[key].consensus_tier
        assert {
            k: v
            for k, v in (anchor.provenance or {}).items()
            if k != "calibrated_window"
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
    assert _window(anchors["x"]) is not None
    # Every sample reads the labelled cluster as another formula: its record,
    # read for the old one, is kept marked stale; the others stand.
    for i in range(N_SAMPLES):
        await _fold(checks_batch, i, overrides={"x": ("C11H20O3", "C11H20O3^NO3-")})
    anchors = await _anchors(async_session_factory, batch_id)
    assert _window(anchors["x"]) is None
    assert is_stale(anchors["x"].provenance["calibrated_window"])
    assert _window(anchors["p"]) is not None


async def test_a_batch_with_no_window_records_its_peaks_without_a_position(
    async_session_factory, checks_batch
):
    batch_id = checks_batch["batch_id"]
    await _record(async_session_factory, checks_batch)
    # The run sample no longer recorded one: nothing calibrated alone, and
    # the pool holds nothing.
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignmentRun)
            .where(
                PeakAssignmentRun.sample_item_id == checks_batch["samples"][RUN_SAMPLE]
            )
            .values(config={})
        )
        await session.commit()

    outcome = await record_batch_windows(batch_id, batch_peak_run_id="run-level-2")
    anchors = await _anchors(async_session_factory, batch_id)

    [windows] = outcome["data"]["window_sets"]
    assert windows["no_window"] is True
    bromide = _window(anchors["p"])
    assert bromide["batch_peak_run_id"] == "run-level-2"
    assert "z" not in bromide and bromide["members"] == {}


async def test_a_peak_that_no_longer_reads_a_formula_loses_its_record(
    async_session_factory, checks_batch
):
    batch_id = checks_batch["batch_id"]
    await _record(async_session_factory, checks_batch)
    anchors = await _anchors(async_session_factory, batch_id)
    assert _window(anchors["p"]) is not None
    # The bromide's reading is now the source's: a level is stated of no
    # source role, so the next pass takes its record off.
    async with async_session_factory() as session:
        await session.execute(
            update(BatchPeak)
            .where(BatchPeak.batch_peak_id == anchors["p"].batch_peak_id)
            .values(consensus_role="reagent")
        )
        await session.commit()

    await record_batch_windows(batch_id, batch_peak_run_id="run-level-2")
    anchors = await _anchors(async_session_factory, batch_id)

    assert "calibrated_window" not in (anchors["p"].provenance or {})
    assert _window(anchors["x"])["batch_peak_run_id"] == "run-level-2"


#: A bromide sample's level space, as its run records it
#: (``level_competitors.record_level_space``).
BROMIDE_SPACE = {
    "profile": "BR",
    "context": "ambient-air",
    "base": P.resolve_element_ranges(P.BR, P.get_chemistry_context("ambient-air")),
    "nox_skeleton": False,
    "positive": False,
    "reagent_family": "Br",
    "channels": ["[M+Br]-", "[M-H]-"],
    "profile_channels": ["[M+Br]-", "[M-H]-"],
    "families": {},
}

#: What the run sample's bromide row lets its batch peak take: an alternative.
JOIN = {
    "ion": "C3H5O2-",
    "reading": {"formula": "C3H6O2", "mechanism": None},
    "sources": ["alternative"],
    "ppm": 0.3,
}


async def _record_spaces(session_factory, checks_batch):
    """Each sample's window and a bromide level space, but the last's: the
    run sample's on its run, with its row's alternative, the others' on the
    model a run-less pass keeps."""
    samples = checks_batch["samples"]
    async with session_factory() as session:
        await session.execute(
            update(PeakAssignmentRun)
            .where(PeakAssignmentRun.sample_item_id == samples[RUN_SAMPLE])
            .values(
                config={
                    "measurement_model": {"calibrated_window": ALONE},
                    "level_space": BROMIDE_SPACE,
                }
            )
        )
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == checks_batch["run_rows"]["p"])
            .values(provenance={"peak_facts": {"competitors": {"joins": [JOIN]}}})
        )
        await session.commit()
    for i in range(1, N_SAMPLES - 1):
        await record_sample_model(
            samples[f"S{i:02d}"],
            {
                "measurement_model": {"calibrated_window": _short(0.1 * i)},
                "level_space": BROMIDE_SPACE,
            },
        )


async def test_a_peak_records_its_competitors_in_the_batchs_space(
    async_session_factory, checks_batch
):
    await _record_spaces(async_session_factory, checks_batch)

    outcome = await record_batch_windows(
        checks_batch["batch_id"], batch_peak_run_id="run-level"
    )
    anchors = await _anchors(async_session_factory, checks_batch["batch_id"])

    # The suite's samples and peaks name no ionization mode: one space.
    [space] = outcome["data"]["level_space"]
    assert space["ionization_mode_id"] is None
    # The reagent's own bromine is open; every sample but the last recorded,
    # and the last is still one of the batch's files.
    assert space["open"] == ["Br"] and space["samples"] == N_SAMPLES - 1
    assert space["unrecorded"] == 1
    assert outcome["data"]["peaks_with_competitors"] >= 1
    record = _window(anchors["p"])["competitors"]
    # The run window and each member's own.
    assert record["windows"] == 1 + (N_SAMPLES - 1)
    # Kept through its own channel, read off its stored mechanism: the
    # suite's own spelling of [M+Br]-. The labelled cluster's is written as
    # a run's probes name it, its 15N spelled out.
    assert record["channel"] == NOTATIONS["br"][0]
    cluster = _window(anchors["x"])["competitors"]
    assert cluster["channel"] == "[M+[15N]O3]- (batch checks test)"
    assert record["space"] == "level"
    by = {item["ion"]: item for item in record["competitors"]}
    assert by["C3H5O2-"]["sources"] == ["alternative"]
    assert by["C3H5O2-"]["readings"] == [{"formula": "C3H6O2", "mechanism": None}]
    assert "level space" in outcome["message"]


async def test_each_ionization_mode_is_levelled_over_its_own_samples(
    async_session_factory, checks_batch
):
    # The batch's peaks name their setup by its first version, as the fold
    # does. Every sample but the last was bound under its second version;
    # the last under another setup.
    first, second, other = gen_id(), gen_id(), gen_id()
    samples = checks_batch["samples"]
    last = samples[f"S{N_SAMPLES - 1:02d}"]
    async with async_session_factory() as session:
        for mode_id, supersedes, version in (
            (first, None, 1),
            (second, first, 2),
            (other, None, 1),
        ):
            session.add(
                IonizationMode(
                    ionization_mode_id=mode_id,
                    ionization_mode_name=f"Window modes {mode_id}",
                    ionization_mode_polarity="-",
                    ionization_mechanism_ids=[],
                    version=version,
                    is_active=mode_id != first,
                    supersedes_id=supersedes,
                )
            )
        await session.flush()
        await session.execute(
            update(BatchPeak)
            .where(BatchPeak.sample_batch_id == checks_batch["batch_id"])
            .values(ionization_mode_id=first)
        )
        await session.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id.in_(set(samples.values()) - {last}))
            .values(ionization_mode_id=second)
        )
        await session.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id == last)
            .values(ionization_mode_id=other)
        )
        await session.commit()
    await _record_spaces(async_session_factory, checks_batch)
    await record_sample_model(last, {"level_space": BROMIDE_SPACE})

    outcome = await record_batch_windows(
        checks_batch["batch_id"], batch_peak_run_id="run-level"
    )
    anchors = await _anchors(async_session_factory, checks_batch["batch_id"])

    # One space per setup: the samples bound under the second version are
    # the first version's files, and the other setup's sample is none of
    # them, but its own setup's one file.
    spaces = {
        space["ionization_mode_id"]: space for space in outcome["data"]["level_space"]
    }
    assert set(spaces) == {first, other}
    assert (spaces[first]["samples"], spaces[first]["unrecorded"]) == (
        N_SAMPLES - 1,
        0,
    )
    assert (spaces[other]["samples"], spaces[other]["min_files"]) == (1, 1)
    assert "level spaces of 2 ionization modes" in outcome["message"]
    record = _window(anchors["p"])["competitors"]
    assert record["space"] == "level"
    by = {item["ion"]: item for item in record["competitors"]}
    assert by["C3H5O2-"]["sources"] == ["alternative"]


async def test_each_ionization_mode_states_its_own_windows(
    async_session_factory, checks_batch
):
    # The run sample, the one that calibrated alone, is of one polarity; the
    # rest, short and pooling nothing, and every batch peak of the other.
    pos, neg = gen_id(), gen_id()
    samples = checks_batch["samples"]
    async with async_session_factory() as session:
        for mode_id, polarity in ((pos, "+"), (neg, "-")):
            session.add(
                IonizationMode(
                    ionization_mode_id=mode_id,
                    ionization_mode_name=f"Window polarity {mode_id}",
                    ionization_mode_polarity=polarity,
                    ionization_mechanism_ids=[],
                    version=1,
                    is_active=True,
                )
            )
        await session.flush()
        await session.execute(
            update(BatchPeak)
            .where(BatchPeak.sample_batch_id == checks_batch["batch_id"])
            .values(ionization_mode_id=neg)
        )
        await session.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id.in_(set(samples.values())))
            .values(ionization_mode_id=neg)
        )
        await session.execute(
            update(SampleItem)
            .where(SampleItem.sample_item_id == samples[RUN_SAMPLE])
            .values(ionization_mode_id=pos)
        )
        await session.commit()

    outcome = await _record(async_session_factory, checks_batch)
    anchors = await _anchors(async_session_factory, checks_batch["batch_id"])

    by_mode = {
        windows["ionization_mode_id"]: windows
        for windows in outcome["data"]["window_sets"]
    }
    assert set(by_mode) == {pos, neg}
    assert by_mode[pos]["run_window"]["mu_ppm"] == 0.1
    assert set(by_mode[pos]["windows"]) == {samples[RUN_SAMPLE]}
    # The other polarity's short samples are lent nothing of the run
    # sample's: no one of theirs calibrated alone and their pool is empty.
    assert by_mode[neg]["samples"] == N_SAMPLES - 2
    assert (by_mode[neg]["windows"], by_mode[neg]["no_window"]) == ({}, True)
    assert outcome["data"]["calibrated_alone"] == 1
    assert "in 2 ionization modes" in outcome["message"]
    # Each mode's run window, in the order of its first sample.
    named = outcome["message"].split("in 2 ionization modes, ")[1].split(", on ")[0]
    assert sorted(named.split(" | ")) == [
        "no pooled core; no window",
        "no pooled core; run window +0.10 +- 0.20 ppm",
    ]
    # Every batch peak is of the window-less polarity: a pooled m/z, no
    # position, though the run sample is one of its members.
    bromide = _window(anchors["p"])
    assert "z" not in bromide and bromide["members"] == {}
