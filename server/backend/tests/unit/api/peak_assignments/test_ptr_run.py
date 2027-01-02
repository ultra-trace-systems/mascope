"""A proton-transfer (PTR) sample through a whole run.

The composition search, the reagent pre-pass and the judging run unfaked on a
synthetic PTR-TOF spectrum, under the mechanisms the shipped mode declares: what
is asked is what the run writes on each peak. The tables and the election are
pinned in ``libraries/tools/tests/test_ptr.py``.
"""

from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from test_orchestrator import (  # same directory, as test_decoy
    _patches,
    _peaks_df,
    _Recorder,
    _run,
    _sample,
    _stand_in,
    _start,
)

from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.ionization_catalogue import SYSTEM_MODES
from mascope_tools.composition.reagents import ion_mz
from mascope_tools.composition.utils import parse_composition


#: The shipped mode's mechanisms, each under its own notation as its id.
MECHANISMS = [
    SimpleNamespace(
        ionization_mechanism_id=notation,
        ionization_mechanism=notation,
        ionization_mechanism_polarity=polarity,
    )
    for key, _, _, polarity, notations in SYSTEM_MODES
    if key == "ptr-h3o"
    for notation in notations
]

#: The reagent's ions by formula: hydronium over its hydrates, and the air's.
REAGENT = {
    "H3O": 1.0e6,
    "H3[18O]": 2.05e3,
    "H5O2": 1.5e5,
    "H7O3": 5.0e3,
    "O2": 6.0e4,
    "NO": 6.0e4,
}

#: The ions a PTR makes of the brief's analytes, all protonated molecules but
#: C6H9+, which is a monoterpene's fragment.
ANALYTES = {"C3H7O": 1.4e4, "C5H9": 5.0e3, "C7H9": 4.0e3, "C10H17": 6.0e3}
MONOTERPENE_81 = {"C6H9": 5.0e3}

PROTONATED, CLUSTER = "[M+H]+", "[M+H+H2O]+"


@dataclass
class Ledger:
    """What a run wrote: its rows by the ion their peak is of, and what its
    chemistry resolved to."""

    rows: dict[str, dict]
    resolved: dict

    def reading(self, ion: str) -> tuple[str, str, str]:
        row = self.rows[ion]
        return row["assigned_formula"], row["ionization_mechanism_id"], row["tier"]


async def run(**ions: float) -> Ledger:
    """A run on a PTR's spectrum of these ions, each with its 13C line."""
    peaks = []
    for formula, height in (REAGENT | ions).items():
        mz = ion_mz(formula, 1)
        peaks.append((formula, mz, height))
        if carbons := parse_composition(formula).get("C", 0):
            peaks.append((f"{formula}/13C", mz + 1.00335, height * 0.0108 * carbons))
    peaks.sort(key=lambda peak: peak[1])

    sample = _sample()
    # The name says the instrument class where a file's props do not.
    sample.filename, sample.instrument = "tof-sample.h5", "tof"
    recorder = _Recorder()
    patches = _patches(recorder, _peaks_df(peaks), [])
    # The search and the channels it runs are what is asked about.
    del patches["compositions"], patches["ionizations"]
    patches |= {
        "fetch_sample": _stand_in(
            "fetch_sample", new_callable=AsyncMock, return_value=sample
        ),
        "mechanisms": _stand_in(
            "fetch_sample_mechanisms",
            new_callable=AsyncMock,
            return_value=(
                [row.ionization_mechanism_id for row in MECHANISMS],
                MECHANISMS,
            ),
        ),
        "secondary": _stand_in(
            "fetch_mechanisms_by_notation",
            new_callable=AsyncMock,
            return_value=MECHANISMS,
        ),
        "fold": _stand_in("fold_sample_into_batch_peaks", new_callable=AsyncMock),
    }
    _start(patches)
    try:
        await _run(PeakAssignmentConfig())
    finally:
        patch.stopall()
    return Ledger(
        {row["sample_peak_id"]: row for row in recorder.rows},
        recorder.recorded_configs()[0]["resolved_profile"],
    )


@pytest.mark.asyncio
async def test_the_modes_mechanisms_resolve_the_ptr_profile():
    """And the two channels beside protonation stay secondary though the mode
    declares them, each held to a partner."""
    resolved = (await run(**ANALYTES)).resolved

    assert (resolved["profile"], resolved["context"]) == ("PTR_H3O", "ambient-air")
    assert set(resolved["secondary_channels"]) == {"[M+H-H2O]+", CLUSTER}
    assert set(resolved["partner_gated_channels"]) == {"[M+H-H2O]+", CLUSTER}


@pytest.mark.asyncio
async def test_the_volatiles_are_assigned_as_protonated_molecules():
    """Not as the water cluster of a smaller molecule, nor as a larger one
    less its water: acetone is not C3H4 with water, nor propanediol without."""
    ledger = await run(**ANALYTES, **MONOTERPENE_81)

    assert {ion: ledger.reading(ion) for ion in ANALYTES} == {
        "C3H7O": ("C3H6O", PROTONATED, "assigned"),
        "C5H9": ("C5H8", PROTONATED, "assigned"),
        "C7H9": ("C7H8", PROTONATED, "assigned"),
        "C10H17": ("C10H16", PROTONATED, "assigned"),
    }


@pytest.mark.asyncio
async def test_the_reagent_and_the_airs_ions_are_no_analyte():
    ledger = await run(**ANALYTES)

    assert {ion: ledger.rows[ion]["role"] for ion in REAGENT} == dict.fromkeys(
        REAGENT, "reagent"
    )


@pytest.mark.asyncio
async def test_a_monoterpenes_fragment_is_its_own_and_not_a_molecule():
    ledger = await run(**ANALYTES, **MONOTERPENE_81)

    row = ledger.rows["C6H9"]
    assert row["role"] == "reagent"
    assert row["provenance"]["reagent"]["family"] == "fragment"
    assert row["provenance"]["reagent"]["parent"]["formula"] == "C10H16"
    # Toluene is on a monoterpene's ladder elsewhere, and is toluene here.
    assert ledger.rows["C7H9"]["role"] == "M0"


@pytest.mark.asyncio
async def test_without_the_monoterpene_the_same_ion_is_a_molecule():
    ledger = await run(**MONOTERPENE_81)

    assert ledger.reading("C6H9")[:2] == ("C6H8", PROTONATED)


@pytest.mark.asyncio
async def test_a_water_cluster_is_read_where_its_molecule_is_shown():
    """Methanol's is 40 % of its protonated ion on a PTR of much water."""
    ledger = await run(CH5O=2.0e4, CH7O2=8.0e3)

    assert ledger.reading("CH5O") == ("CH4O", PROTONATED, "assigned")
    assert ledger.reading("CH7O2") == ("CH4O", CLUSTER, "assigned")
    assert ledger.rows["CH7O2"]["provenance"]["partner_gate"]["partner"] is True


@pytest.mark.asyncio
async def test_two_molecules_a_water_apart_hold_each_other_at_candidate():
    """m/z 59.049 and 77.060 are acetone and its water cluster, or propanediol
    and what it leaves on losing water: no mass says which, so neither reading
    is assigned and each names the other."""
    ledger = await run(C3H7O=1.4e4, C3H9O2=1.4e3)

    assert ledger.reading("C3H7O") == ("C3H6O", PROTONATED, "candidate")
    assert ledger.reading("C3H9O2") == ("C3H8O2", PROTONATED, "candidate")
    named = {
        ion: ledger.rows[ion]["provenance"]["cross_channel"]["ambiguous_adduct"]
        for ion in ("C3H7O", "C3H9O2")
    }
    assert named["C3H7O"]["alternative"] == "C3H8O2"
    assert named["C3H9O2"] == {"alternative": "C3H6O", "via": CLUSTER}
