# ruff: noqa: F811 - the batch and its fixtures come from test_batch_checks_api
"""Integration tests for the batch's identification level (MAS-1634).

On the batch the isotope checks' tests seed (``test_batch_checks_api``): a
bromide cluster with its 81Br line stamped and locked, a labelled cluster
whose 14N twin is present, a labelled reading with no twin, and a neutral seen
through two channels. One sample is folded from a run of its own. Each batch
peak that reads a formula is one pooled pair levelled by peaky's rules from
the batch's records; the rules are the pure tests'
(``unit/.../test_batch_level.py``, ``test_level_rules.py``). What is proven
here is the stage's contract: a record written on each batch peak off the real
records, read only while they stand, the batch's own vetoes read, nothing else
moving, the consensus keeping the record while its reading stands, and the
ledger, the members' export rows and a sample's detail serving it. See
``batch_level.py``.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update
from test_batch_checks_api import (  # noqa: F401 - the batch and its fixtures
    BR81,
    N_SAMPLES,
    RUN_SAMPLE,
    _anchors,
    _fold,
    _peaks,
    checks_batch,
    noisy,
)

from mascope_backend.api.new.peak_assignments import amine_facts, series_line_facts
from mascope_backend.api.new.peak_assignments.batch_checks import run_batch_checks
from mascope_backend.api.new.peak_assignments.batch_level import (
    read_batch_levels,
    run_batch_levels,
)
from mascope_backend.api.new.peak_assignments.batch_peaks import is_stale
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    recompute_batch_consensus,
)
from mascope_backend.api.new.peak_assignments.fold_view import fold_assignment_id
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.db import BatchPeak, PeakAssignment, SampleFile, SampleItem
from mascope_tools.composition import amine_gate
from mascope_tools.composition.decompositions import same_channel


pytestmark = pytest.mark.asyncio

#: A rival of the bromide cluster's reading that holds no bromine.
NO_BROMINE = {
    "formula": "C3H5NO4",
    "ion_formula": "C3H4NO4-",
    "record": "rival_set",
    "fit": 0.88,
    "test": "open",
    "detail": "within the tie margin",
}

#: What the run sample's run stated of each row, as its rows carry it.
STATED = {
    "p": {
        "level": "5a",
        "evidence": "one rival left open: C3H5NO4",
        "lift": "exclude C3H5NO4",
        "rivals": [NO_BROMINE],
        "split": {
            "level": "4a",
            "evidence": "the split is pinned: one plausible decomposition",
            "lift": "a context list for the run's chemistry; MS/MS",
            "fact": {"fact": "one_decomposition", "record": "ionization_mechanism"},
        },
    },
    "x": {"level": "4b", "evidence": "the split is open", "lift": "settle it"},
    "y": {"level": "4b", "evidence": "the split is open", "lift": "settle it"},
    "h": {"level": "3b", "evidence": "a base of this formula", "lift": "a list"},
}


async def _state_levels(session_factory, checks_batch, stated=STATED):
    """Give the run sample's rows the levels their run stated."""
    rows = checks_batch["run_rows"]
    async with session_factory() as session:
        for key, record in stated.items():
            await session.execute(
                update(PeakAssignment)
                .where(PeakAssignment.peak_assignment_id == rows[key])
                .values(
                    level=record["level"],
                    provenance={"identification_level": record},
                )
            )
        await session.commit()


# Read off the stored provenance by the name the stage writes, not through the
# constant: a renamed key orphans every record a server holds.
def _level(anchor):
    record = (anchor.provenance or {}).get("identification_level")
    return None if is_stale(record) else record


async def _levels(session_factory, checks_batch, stated=STATED):
    """The batch's checks and its levels, with no instrument class record: the
    facts are recorded all the same, every level reads NA."""
    await run_batch_checks(checks_batch["batch_id"], batch_peak_run_id="run-checks")
    await _state_levels(session_factory, checks_batch, stated)
    summary = await run_batch_levels(
        checks_batch["batch_id"], batch_peak_run_id="run-level"
    )
    return summary, await _anchors(session_factory, checks_batch["batch_id"])


#: The instrument class an assessed Orbitrap batch's level stage hands the
#: level (``tof_facts``).
ORBITRAP = {"class": "orbitrap", "assessed": True, "r200": 120000.0}


async def _windows(session_factory, batch_id):
    """Give each batch peak that reads a formula the window record the pass's
    level stage writes first (``batch_window``), with no competitor in it: the
    seed carries no level space."""
    async with session_factory() as session:
        anchors = (
            (
                await session.execute(
                    select(BatchPeak).where(BatchPeak.sample_batch_id == batch_id)
                )
            )
            .scalars()
            .all()
        )
        for anchor in anchors:
            if not anchor.consensus_formula or anchor.consensus_role:
                continue
            provenance = dict(anchor.provenance or {})
            provenance["calibrated_window"] = {
                "formula": anchor.consensus_formula,
                "ion_formula": anchor.consensus_ion_formula,
                "ionization_mechanism_id": anchor.ionization_mechanism_id,
                "pooled_mz": anchor.mz,
                "competitors": {
                    "competitors": [],
                    "competitors_total": 0,
                    "not_counted": [],
                },
                "series_chains": {"chains": [], "competitors": []},
            }
            anchor.provenance = provenance
        await session.commit()


#: The run sample's split of the bromide cluster, as its run's level stage
#: records it (MAS-1702): its [M+Br]- reading, and an [M-H]- one the bromide
#: grid's element space has no bromine for.
SPLIT_P = {
    "ion": "C2H4BrO2-",
    "channel": "[M+Br]-",
    "grid": ["[M+Br]-", "[M-H]-"],
    "space": {
        "profile": "BR",
        "context": "ambient-air",
        "element_ranges": "C0-40 H0-80 N0-3 O0-18 S0-2",
        "nox_skeleton": False,
    },
}

#: The run sample's rows' evidence in the assessed batch: over the lowconf
#: bar (0.80), so no ceiling holds a pair at 5a.
EVIDENCE = 0.9


async def _evidence(session_factory, checks_batch, evidence=EVIDENCE):
    """Give the run sample's committed rows their evidence, and the bromide
    cluster's row its split, as its run records them."""
    rows = checks_batch["run_rows"]
    async with session_factory() as session:
        for key in ("p", "x", "x14", "y", "h", "u"):
            row = await session.get(PeakAssignment, rows[key])
            provenance = dict(row.provenance or {})
            provenance["evidence"] = evidence
            if key == "p":
                provenance["peak_facts"] = {"split": SPLIT_P}
            row.provenance = provenance
        await session.commit()


async def _assessed(session_factory, checks_batch, run_id="run-level"):
    """The batch's checks, its windows, and its levels on an Orbitrap."""
    batch_id = checks_batch["batch_id"]
    await run_batch_checks(batch_id, batch_peak_run_id="run-checks")
    await _state_levels(session_factory, checks_batch)
    await _evidence(session_factory, checks_batch)
    await _windows(session_factory, batch_id)
    summary = await run_batch_levels(
        batch_id, batch_peak_run_id=run_id, instrument=ORBITRAP
    )
    return summary, await _anchors(session_factory, batch_id)


async def test_each_batch_peak_is_levelled_as_one_pooled_pair(
    async_session_factory, checks_batch
):
    before = await _anchors(async_session_factory, checks_batch["batch_id"])
    summary, anchors = await _assessed(async_session_factory, checks_batch)

    levels = {
        key: (_level(anchors[key]) or {}).get("level")
        for key in ("p", "x", "x14", "y", "h", "u", "line")
    }
    # No level space is handed on here, so each split reads as the runs
    # recorded it: the bromide cluster's is pinned, its one other reading
    # outside the element space, with no positive fact: 4b. The labelled
    # reading with no twin is rejected by its label veto. Every other reading
    # recorded no decompositions, so its split is open: 4c. A batch peak that
    # reads no formula states none.
    assert levels == {
        "p": "4b",
        "x": "4c",
        "x14": "4c",
        "y": "5b",
        "h": "4c",
        "u": "4c",
        "line": None,
    }
    bromide = _level(anchors["p"])
    assert bromide["rules_version"] >= 11
    assert bromide["scale"].startswith("peaky ")
    assert (bromide["formula"], bromide["ion_formula"]) == ("C2H4O2", "C2H4BrO2-")
    assert bromide["batch_peak_run_id"] == "run-level"
    assert (bromide["claim"], bromide["split"]["pinned"]) == ("neutral", True)
    assert (bromide["ion_only_why"], bromide["fact_kind"]) == ("", "")
    assert bromide["competitors_left"] == []
    # Its members' own run levels stay beside it.
    assert bromide["members"] == {"5a": 1}
    cluster = _level(anchors["x"])
    assert cluster["claim"] == "ion"
    assert cluster["ion_only_why"].startswith("split open")
    vetoed = _level(anchors["y"])
    assert vetoed["claim"] == "tentative"
    assert vetoed["rejected_by"] == ["contradicted_label_twin"]
    assert summary["anchors_read"] == 6
    assert summary["levels"] == {"4b": 1, "4c": 4, "5b": 1}
    assert summary["level_rules"]["options"]["label_alone_4b"] == "on"
    assert summary["anchors_moved"] == 0
    # Nothing else moves: no consensus, tier, or run row.
    for key, anchor in anchors.items():
        if anchor is None:
            continue
        assert (anchor.consensus_formula, anchor.consensus_tier) == (
            before[key].consensus_formula,
            before[key].consensus_tier,
        )
    async with async_session_factory() as session:
        stated = (
            await session.execute(
                select(PeakAssignment.level).where(
                    PeakAssignment.peak_assignment_id == checks_batch["run_rows"]["p"]
                )
            )
        ).scalar_one()
    assert stated == "5a"


async def test_a_pass_reads_each_samples_evidence_against_the_bar(
    async_session_factory, checks_batch
):
    # A batch whose last pass read the bar at 0.45: its bromide cluster, at
    # 0.79 in its one sample, was lifted, and its stored fact says so.
    batch_id = checks_batch["batch_id"]
    _, anchors = await _assessed(async_session_factory, checks_batch)
    sample = checks_batch["samples"][RUN_SAMPLE]
    await _evidence(async_session_factory, checks_batch, evidence=0.79)
    async with async_session_factory() as session:
        anchor = await session.get(BatchPeak, anchors["p"].batch_peak_id)
        provenance = dict(anchor.provenance)
        level = dict(provenance["identification_level"])
        level["pair_facts"] = {
            **level["pair_facts"],
            "lowconf": {
                "under": 0.45,
                "samples": 1,
                "every_sample_under": False,
                "lifted_by": [sample],
                "without_evidence": [],
            },
        }
        provenance["identification_level"] = level
        anchor.provenance = provenance
        await session.commit()
    assert _level(anchors["p"])["level"] == "4b"

    # The next pass asks the sample's evidence again: 5a by the ceiling.
    await run_batch_levels(batch_id, batch_peak_run_id="run-level", instrument=ORBITRAP)
    anchors = await _anchors(async_session_factory, batch_id)
    held = _level(anchors["p"])
    assert (held["level"], held["ceilings"]) == ("5a", ["low_confidence"])
    assert held["pair_facts"]["lowconf"]["under"] == 0.80
    assert held["pair_facts"]["lowconf"]["lifted_by"] == []

    # One sample at the bar lifts it.
    await _evidence(async_session_factory, checks_batch, evidence=0.80)
    await run_batch_levels(batch_id, batch_peak_run_id="run-level", instrument=ORBITRAP)
    anchors = await _anchors(async_session_factory, batch_id)
    lifted = _level(anchors["p"])
    assert lifted["level"] == "4b"
    assert lifted["pair_facts"]["lowconf"]["lifted_by"] == [sample]


#: The batch's level space, as the pass's window step records it for the one
#: ionization mode its peaks name, none: the reagent's own bromine is open.
BROMIDE_SPACE = {
    "ionization_mode_id": None,
    "base": "C0-40 H0-80 N0-3 O0-18 S0-2",
    "context": "ambient-air",
    "open": ["Br"],
    "shadow": ["Br"],
    "nox_skeleton": False,
    "positive": False,
    "curated_formulas": [],
}


async def test_the_pass_judges_each_split_in_its_modes_level_space(
    async_session_factory, checks_batch
):
    # Acetic acid's bromide cluster is C2H5BrO2 deprotonated as well: the same
    # ion. The run's search grid holds no bromine and refused that reading;
    # the level's space, handed on by the pass, holds the reagent's own.
    batch_id = checks_batch["batch_id"]
    _, anchors = await _assessed(async_session_factory, checks_batch)
    assert _level(anchors["p"])["level"] == "4b"

    outcome = await read_batch_levels(
        batch_id,
        batch_peak_run_id="run-level",
        instrument=ORBITRAP,
        level_spaces=[BROMIDE_SPACE],
    )

    assert outcome["status"] == "success"
    anchors = await _anchors(async_session_factory, batch_id)
    bromide = _level(anchors["p"])
    assert (bromide["level"], bromide["claim"]) == ("4c", "ion")
    assert bromide["split"]["how"].startswith("2 decompositions: C2H4O2 ")
    assert "C2H5BrO2" in bromide["split"]["how"]


@pytest.mark.parametrize(
    "source, listed, level, ceilings",
    [
        ("untargeted", [], "5a", ["searched_radical"]),
        # Named by a person, by a list its sample matched, and by one that
        # names it through another channel.
        ("manual", [], "4c", None),
        ("database", [], "4c", None),
        ("untargeted", ["C2H5O2"], "4c", None),
    ],
)
async def test_the_pass_reads_what_made_a_radicals_rows(
    async_session_factory, checks_batch, source, listed, level, ceilings
):
    # The bromide cluster read as the ethyl peroxy radical's (MAS-1987).
    radical = {"formula": "C2H5O2", "ion": "C2H5BrO2-"}
    batch_id = checks_batch["batch_id"]
    anchor = (await _anchors(async_session_factory, batch_id))["p"]
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == checks_batch["run_rows"]["p"])
            .values(
                assigned_formula=radical["formula"],
                ion_formula=radical["ion"],
                source=source,
            )
        )
        await session.execute(
            update(BatchPeak)
            .where(BatchPeak.batch_peak_id == anchor.batch_peak_id)
            .values(
                consensus_formula=radical["formula"],
                consensus_ion_formula=radical["ion"],
            )
        )
        await session.commit()
    await _evidence(async_session_factory, checks_batch)
    await _windows(async_session_factory, batch_id)

    await read_batch_levels(
        batch_id,
        batch_peak_run_id="run-level",
        instrument=ORBITRAP,
        level_spaces=[{**BROMIDE_SPACE, "curated_formulas": listed}],
    )

    record = _level((await _anchors(async_session_factory, batch_id))["p"])
    assert record["formula"] == radical["formula"]
    assert (record["level"], record.get("ceilings")) == (level, ceilings)


async def test_a_batch_veto_rejects_the_pooled_pair_until_it_lifts(
    async_session_factory, checks_batch
):
    # The labelled reading whose 14N twin the batch reads absent: its label
    # veto (rule K) is the batch's own fact, and the pair reads 5b by it.
    batch_id = checks_batch["batch_id"]
    _, anchors = await _assessed(async_session_factory, checks_batch)
    assert anchors["y"].provenance["batch_checks"]["vetoes"]["label_veto"]
    assert _level(anchors["y"])["level"] == "5b"
    # With the veto gone the pair reads what its split gives it.
    async with async_session_factory() as session:
        anchor = await session.get(BatchPeak, anchors["y"].batch_peak_id)
        provenance = dict(anchor.provenance)
        checks = dict(provenance["batch_checks"])
        checks["vetoes"] = {}
        provenance["batch_checks"] = checks
        anchor.provenance = provenance
        await session.commit()
    await run_batch_levels(batch_id, batch_peak_run_id="run-level", instrument=ORBITRAP)
    anchors = await _anchors(async_session_factory, batch_id)
    assert _level(anchors["y"])["level"] == "4c"


async def test_a_batch_not_assessed_reads_na_on_every_pair(
    async_session_factory, checks_batch
):
    batch_id = checks_batch["batch_id"]
    await run_batch_checks(batch_id, batch_peak_run_id="run-checks")
    await _windows(async_session_factory, batch_id)
    summary = await run_batch_levels(
        batch_id,
        batch_peak_run_id="run-level",
        instrument={"class": "tof", "assessed": False, "reason": "no_tof_axis"},
    )
    anchors = await _anchors(async_session_factory, batch_id)
    assert _level(anchors["p"])["level"] == "NA"
    assert summary["levels"] == {"NA": summary["anchors_read"]}


async def test_the_consensus_keeps_the_record_while_the_reading_stands(
    async_session_factory, checks_batch
):
    batch_id = checks_batch["batch_id"]
    _, anchors = await _assessed(async_session_factory, checks_batch)
    stated = _level(anchors["x"])["level"]
    await recompute_batch_consensus(
        batch_id, {anchor.batch_peak_id for anchor in anchors.values() if anchor}
    )
    anchors = await _anchors(async_session_factory, batch_id)
    assert _level(anchors["x"])["level"] == stated
    # Every sample reads the labelled cluster as another formula: its level,
    # read for the old one, is kept marked stale; the others stand.
    for i in range(N_SAMPLES):
        await _fold(checks_batch, i, overrides={"x": ("C11H20O3", "C11H20O3^NO3-")})
    anchors = await _anchors(async_session_factory, batch_id)
    assert anchors["x"].consensus_formula == "C11H20O3"
    assert _level(anchors["x"]) is None
    assert is_stale(anchors["x"].provenance["identification_level"])
    assert _level(anchors["p"]) is not None


async def test_a_member_reading_another_formula_is_not_counted(
    async_session_factory, checks_batch
):
    # The run sample's row reads the bromide cluster's peak as another formula:
    # its level is about that formula, not the batch peak's reading.
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == checks_batch["run_rows"]["p"])
            .values(assigned_formula="C3H5NO4")
        )
        await session.commit()

    _, anchors = await _levels(async_session_factory, checks_batch)

    assert _level(anchors["p"]) is None


async def test_the_level_records_the_pairs_facts_beside_it(
    async_session_factory, checks_batch
):
    # The run sample's row of the bromide cluster carries the facts its run
    # recorded (MAS-1708): its fluorine, a ladder that lifts and is not full,
    # and its evidence over the lowconf bar, which lifts it.
    record = {**STATED["p"]}
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == checks_batch["run_rows"]["p"])
            .values(
                level=record["level"],
                provenance={
                    "identification_level": record,
                    "evidence": 0.85,
                    "peak_facts": {
                        "fluorine": {"f": 5, "confirmed_by": [], "unconfirmed": True},
                        "cf2_ladder": {"lifts": True, "full": False},
                    },
                },
            )
        )
        await session.commit()
    stated = {key: value for key, value in STATED.items() if key != "p"}

    _, anchors = await _levels(async_session_factory, checks_batch, stated)

    # Read off the stored record by the names the stage writes.
    sample = checks_batch["samples"][RUN_SAMPLE]
    pooled = _level(anchors["p"])["pair_facts"]
    assert pooled["lowconf"]["lifted_by"] == [sample]
    assert pooled["lowconf"]["samples"] == 1
    assert pooled["fluorine"]["unconfirmed_in"] == [sample]
    assert pooled["fluorine"]["f_ladder_lift"] is True
    # A member whose run recorded no facts is named so.
    cluster = _level(anchors["x"])["pair_facts"]
    assert "fluorine" not in cluster
    assert cluster["lowconf"]["without_evidence"] == [sample]


async def test_the_level_records_the_line_tests_from_its_members_records(
    async_session_factory, checks_batch
):
    # The run sample's row of the bromide cluster records its lines as its run
    # read them (MAS-1699): a 13C line at a third of its prediction. Its batch
    # peak pools them over its members, here that one sample, a source of one
    # file, so the line refutes it there.
    record = {**STATED["p"]}
    lines = {
        "file": {"gate": 100.0, "height": 1.0e5, "snr": 1000.0, "tol_mz": 0.0006},
        "lines": [
            {
                "label": "13C",
                "elements": ["C"],
                "ratio": 0.11,
                "offset": 1.00336,
                "nominal": 1,
                "det_x": 3.0,
                "state": "free",
                "height": 3500.0,
                "peak_offset": 1.00338,
            }
        ],
    }
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == checks_batch["run_rows"]["p"])
            .values(
                level=record["level"],
                provenance={
                    "identification_level": record,
                    "peak_facts": {"isotope_lines": lines},
                },
            )
        )
        await session.commit()
    stated = {key: value for key, value in STATED.items() if key != "p"}

    summary, anchors = await _levels(async_session_factory, checks_batch, stated)

    # Read off the stored record by the names the stage writes.
    pooled = _level(anchors["p"])["pair_facts"]["isotope_lines"]
    assert (pooled["files"], pooled["nmin"]) == (1, 1)
    assert pooled["a"][0]["line"] == "13C" and pooled["a"][0]["what"] == "too low"
    assert pooled["contradicted"] is True
    assert summary["isotope_lines"]["contradicted"] == 1
    # A batch peak whose members recorded no lines records none.
    assert "isotope_lines" not in _level(anchors["x"]).get("pair_facts", {})


async def test_the_level_records_each_batch_peaks_lines_along_the_series(
    async_session_factory, checks_batch, monkeypatch
):
    # Each sample's peak list as the seed states it, at an S/N of 1000 per
    # 1e5 of height, read in a 3 ppm window: the bromide cluster's 81Br line
    # stands at its share in every sample, and its 13C line in none (MAS-1700).
    index = {sample: int(name[1:]) for name, sample in checks_batch["samples"].items()}

    async def sample_series(sample_item_id):
        i = index[sample_item_id]
        peaks = _peaks()
        heights = [spec[6](i) for spec in peaks.values()]
        return series_line_facts.SampleSeries(
            SpectrumLines(
                list(peaks),
                [spec[0] for spec in peaks.values()],
                heights,
                [height / 100.0 for height in heights],
                None,
                (50.0, 500.0),
            ),
            3.0,
        )

    monkeypatch.setattr(series_line_facts, "_sample_series", sample_series)

    summary, anchors = await _levels(async_session_factory, checks_batch)

    # Read off the stored record by the names the stage writes.
    record = _level(anchors["p"])["pair_facts"]["series_lines"]
    assert record["read"] is True
    assert (record["files"], record["files_read"]) == (N_SAMPLES, N_SAMPLES)
    lines = {entry["label"]: entry for entry in record["lines"]}
    bromine = lines["81Br"]
    assert bromine["in_band"] is True and bromine["tested"] == N_SAMPLES
    assert bromine["r"] == pytest.approx(BR81 / bromine["ratio"], rel=1e-3)
    assert bromine["band"]["source"] == "fixed"
    assert lines["13C"]["outcome"] == "absent"
    # The 81Br line is the bromide adduct's, not its neutral's.
    assert record["matched"] == {"neutral": [], "adduct": ["Br"], "lines": ["81Br"]}
    assert record["c13"] == {"in_band": False, "carbon_count": 2}
    series = summary["series_lines"]
    assert (series["samples"], series["samples_read"]) == (N_SAMPLES, N_SAMPLES)
    assert {mode["ionization_mode_id"] for mode in series["modes"]} == {
        anchors["p"].ionization_mode_id,
        anchors["h"].ionization_mode_id,
    }


async def test_a_new_reading_replaces_the_last(async_session_factory, checks_batch):
    batch_id = checks_batch["batch_id"]
    await _assessed(async_session_factory, checks_batch)
    await run_batch_levels(
        batch_id, batch_peak_run_id="run-level-2", instrument=ORBITRAP
    )
    anchors = await _anchors(async_session_factory, batch_id)
    assert _level(anchors["p"])["batch_peak_run_id"] == "run-level-2"


async def test_the_ledger_the_members_and_a_sample_s_detail_serve_it(
    guest_client, async_session_factory, checks_batch
):
    batch_id, samples = checks_batch["batch_id"], checks_batch["samples"]
    _, anchors = await _assessed(async_session_factory, checks_batch)
    ids = {key: anchor.batch_peak_id for key, anchor in anchors.items() if anchor}
    record = _level(anchors["p"])

    response = await guest_client.get(
        f"/api/batch-peaks/batch/{batch_id}", params={"min_n_present": 1}
    )
    assert response.status_code == 200, response.text
    ledger = {row["batch_peak_id"]: row for row in response.json()["data"]}
    bromide = ledger[ids["p"]]
    assert bromide["level"] == record["level"]
    assert bromide["level_evidence"] == record["evidence"]
    assert bromide["level_lift"] == record["lift"]
    assert "pair_facts" not in bromide["identification_level"]
    # The members' split stays beside it.
    assert (bromide["member_level"], bromide["member_levels"]) == ("5a", {"5a": 1})
    assert ledger[ids["line"]]["level"] is None

    response = await guest_client.get(
        f"/api/batch-peaks/batch/{batch_id}/members",
        params={"sample_item_id": samples["S03"]},
    )
    assert response.status_code == 200, response.text
    members = {row["batch_peak_id"]: row for row in response.json()["data"]}
    assert members[ids["p"]]["batch_level"] == record["level"]
    assert members[ids["p"]]["batch_level_lift"] == bromide["level_lift"]
    # The contract's columns: why a 4c reads the ion only, and the kinds of a
    # 4a's facts, none here.
    assert members[ids["x"]]["batch_ion_only_why"].startswith("split open")
    assert members[ids["p"]]["batch_ion_only_why"] is None
    assert members[ids["p"]]["batch_fact_kind"] is None
    assert members[ids["line"]]["batch_level"] is None

    async def detail(peak_assignment_id):
        response = await guest_client.get(
            f"/api/peak-assignments/sample/{samples[RUN_SAMPLE]}/assignment/"
            f"{peak_assignment_id}"
        )
        assert response.status_code == 200, response.text
        [row] = response.json()["data"]
        return row

    rows = checks_batch["run_rows"]
    own = await detail(rows["p"])
    assert own["level"] == "5a"
    borrowed = own["batch_level"]
    # The batch's level beside the row's own, where the two differ.
    if record["level"] != "5a":
        assert (borrowed["level"], borrowed["borrowed"]) == (record["level"], True)
        assert borrowed["batch_peak_id"] == ids["p"]
    else:
        assert borrowed is None


async def test_a_sample_with_no_run_of_its_own_carries_its_batch_peaks_level(
    guest_client, async_session_factory, checks_batch
):
    """A row the batch ledger serves carries the batch peak's own level as
    ``batch_level``, in the list and in the detail, beside a ``level`` of its
    own that stays None (``fold_view.member_batch_level``)."""
    samples = checks_batch["samples"]
    _, anchors = await _assessed(async_session_factory, checks_batch)
    ids = {key: anchor.batch_peak_id for key, anchor in anchors.items() if anchor}
    record = _level(anchors["p"])

    response = await guest_client.get(
        f"/api/peak-assignments/sample/{samples['S03']}", params={"limit": 1000}
    )
    assert response.status_code == 200, response.text
    rows = {row["batch_peak_id"]: row for row in response.json()["data"]}
    bromide = rows[ids["p"]]
    assert bromide["level"] is None
    assert bromide["batch_level"] == {
        "level": record["level"],
        "evidence": record["evidence"],
        "lift": record["lift"],
        "batch_peak_id": ids["p"],
        "batch_level": record["level"],
        "about": "batch_peak",
    }
    # A batch peak that states no level of its own gives its row none.
    assert rows[ids["line"]]["batch_level"] is None

    response = await guest_client.get(
        f"/api/peak-assignments/sample/{samples['S03']}/assignment/"
        f"{fold_assignment_id(ids['p'])}"
    )
    assert response.status_code == 200, response.text
    [detail] = response.json()["data"]
    # The detail keeps it: no run's record is there for the batch's facts.
    assert detail["batch_level"] == bromide["batch_level"]


async def test_a_batch_peak_records_its_split_from_its_members_records(
    async_session_factory, checks_batch
):
    # The run's row records its split as its run's level stage does
    # (MAS-1702): the stage reads it off the stored row, by the names the
    # pass writes.
    split = {
        "ion": "C2H4BrO2-",
        "channel": "[M+Br]-",
        "grid": ["[M+Br]-", "[M-H]-"],
        "space": {
            "profile": "BR",
            "context": "ambient-air",
            "element_ranges": "C0-40 H0-80 N0-3 O0-18 S0-2",
            "nox_skeleton": False,
        },
    }
    batch_id = checks_batch["batch_id"]
    await run_batch_checks(batch_id, batch_peak_run_id="run-checks")
    await _state_levels(async_session_factory, checks_batch)
    async with async_session_factory() as session:
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == checks_batch["run_rows"]["p"])
            .values(
                provenance={
                    "identification_level": STATED["p"],
                    "peak_facts": {"split": split},
                }
            )
        )
        await session.commit()

    await run_batch_levels(batch_id, batch_peak_run_id="run-level")
    anchors = await _anchors(async_session_factory, batch_id)

    facts = _level(anchors["p"])["split_facts"]
    assert (facts["ion"], facts["channel"]) == ("C2H4BrO2-", "[M+Br]-")
    assert facts["grid"] == ["[M+Br]-", "[M-H]-"]
    readings = {entry["mechanism"]: entry for entry in facts["readings"]}
    assert readings["[M+Br]-"]["committed"] is True
    # The deprotonated reading holds the bromine the bromide grid has none of.
    assert readings["[M-H]-"]["formula"] == "C2H5BrO2"
    assert readings["[M-H]-"]["fails"] == "element_space"
    assert facts["space"]["profile"] == "BR"
    # This pass recorded no instrument class, so the batch is not assessed:
    # its facts are recorded all the same, and a batch peak whose members
    # record no split records none.
    assert _level(anchors["p"])["level"] == "NA"
    assert "split_facts" not in _level(anchors["x"])


async def test_a_uronium_batch_peak_records_its_amine_facts(
    async_session_factory, checks_batch, monkeypatch
):
    # The seeded batch holds C10H16O as [M+H]+ ("h") and as its urea cluster
    # ("u"), but no positive ion a uronium split reads an [M+NH4]+ way. So the
    # split of "h" is stood in for by one whose [M+NH4]+ reading is C10H16O:
    # the facts then read Y's two uronium ions as the batch holds them, and
    # the trace of "h" against theirs (MAS-1703).
    split = {
        "ion": "C10H17O+",
        "channel": "[M+H]+",
        "readings": [
            {"mechanism": "[M+NH4]+", "formula": "C10H16O", "plausible": True}
        ],
        "space": {"profile": "UR", "context": "uronium"},
    }
    monkeypatch.setattr(
        amine_facts,
        "uronium_split",
        lambda record: split if record.get("ion_formula") == "C10H17O+" else None,
    )
    # Bins of a two-hour step each, and an r read from three of them: the
    # batch has six samples.
    monkeypatch.setattr(amine_gate, "AMINE_MIN_BINS", 3)
    base = datetime(2026, 6, 1, tzinfo=timezone.utc)
    async with async_session_factory() as session:
        for name, sample_item_id in checks_batch["samples"].items():
            file_id = (
                await session.execute(
                    select(SampleItem.sample_file_id).where(
                        SampleItem.sample_item_id == sample_item_id
                    )
                )
            ).scalar_one()
            await session.execute(
                update(SampleFile)
                .where(SampleFile.sample_file_id == file_id)
                .values(datetime_utc=base + timedelta(hours=2 * int(name[1:])))
            )
        # The run sample's urea-cluster row: a person's, whose neutral a
        # reference list names too.
        await session.execute(
            update(PeakAssignment)
            .where(PeakAssignment.peak_assignment_id == checks_batch["run_rows"]["u"])
            .values(
                source="manual",
                provenance={"reference_identities": [{"name": "a compound"}]},
            )
        )
        # An isotope line commits no reading, whatever its row reads: here
        # Y's [M+H]+ ion under another neutral.
        await session.execute(
            update(PeakAssignment)
            .where(
                PeakAssignment.peak_assignment_id == checks_batch["run_rows"]["line"]
            )
            .values(
                role="iso_child",
                assigned_formula="C9H13N2",
                ion_formula="C10H17O+",
                ionization_mechanism_id=checks_batch["mechanisms"]["h"],
            )
        )
        await session.commit()

    summary, anchors = await _levels(async_session_factory, checks_batch)

    assert summary["amine_facts"] == 1
    facts = _level(anchors["h"])["amine_facts"]
    [entry] = facts["readings"]
    assert entry["formula"] == "C10H16O"
    assert entry["class"] == "weak"
    assert entry["admissible"] is True
    assert [p["by"] for p in entry["protected"]] == ["hand", "reference_list"]
    assert all(
        same_channel(p["mechanism"], "[M+CH4N2O+H]+") for p in entry["protected"]
    )
    parents = {parent["mechanism"]: parent for parent in entry["parents"]}
    # Each of Y's uronium ions is present, under the readings the members and
    # the ledger commit it as, whatever the mechanism's spelling.
    for notation, parent in parents.items():
        [present] = parent["present_as"]
        assert present["formula"] == "C10H16O"
        assert same_channel(present["mechanism"], notation)
    tracked = entry["tracking"]
    assert tracked["bins"] == N_SAMPLES
    by = {parent["mechanism"]: parent for parent in tracked["parents"]}
    assert by["[M+CH4N2O+H]+"]["batch_peak_id"] == anchors["u"].batch_peak_id
    assert by["[M+H]+"]["batch_peak_id"] == anchors["h"].batch_peak_id
    assert (by["[M+CH4N2O+H]+"]["bins"], by["[M+CH4N2O+H]+"]["r"]) == (N_SAMPLES, 1.0)
    assert tracked["best"]["r"] == 1.0
    # The batch's peaks span the scan.
    assert facts["scan"][0] == pytest.approx(min(a.mz for a in anchors.values()))
    # No other batch peak records any; with no instrument class recorded the
    # batch is not assessed.
    assert _level(anchors["h"])["level"] == "NA"
    assert "amine_facts" not in _level(anchors["p"])
