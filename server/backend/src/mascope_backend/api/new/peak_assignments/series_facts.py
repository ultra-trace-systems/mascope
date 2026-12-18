"""A batch peak's CH2 and CF2 homologue chains and the series test of its
competitors, recorded with no verdict: a fact.

A fact of the three parts ``docs/dev/assignment_levels.md`` names, for the
level's series exclusion (step 1, 5a against 4) and its name hold (3c)
(peaky's contract, §5.4 and §7.0; "The fact map", MAS-1705). The rule is
``mascope_tools.composition.series_chain``'s; this module reads it on a batch,
per ionization mode, over the batch peaks that read a formula through a
mechanism (``batch_window.reads_a_formula``): those are the committed pairs.

What it records, on each such batch peak's window record under
:data:`SERIES_CHAINS` (``batch_window.peak_records``, beside the competitors
it tests):

- **its chains**, CH2 and CF2, on its own adduct: each member with its k, its
  batch peak and formula, whether it is seen through two routes (the route
  fact's tag, ``provenance.route_fact``, MAS-1704), whether its pooled m/z
  sits k units away within the run window's tolerance, and so whether it
  anchors the chain; each chain's size, the peak included, and whether it is
  anchored; the best unit, which the exclusion reads; and ``ch2_size``, what
  the name hold reads;
- **the series test of each listed competitor** (``competitors`` of the same
  record, MAS-1698) where a chain is anchored: excluded or not, under the best
  unit's anchors and their k, and every k at which its shift is a committed
  ion; an isotope line untested. With no anchored chain nothing is excluded,
  and no competitor is listed.

Nothing reads it yet: the level does once MAS-1634 takes peaky's rules. The
batch's series record (``provenance.series``, step 4.1's walk) is left as it
is. The record stands while the batch peak's consensus names the reading it
was read for, as the window record does.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping, Optional

from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    standing_route_fact_record,
)
from mascope_backend.api.new.peak_assignments.level_competitors import (
    BATCH_COMPETITORS,
    SOURCE_ISOTOPE_LINE,
)
from mascope_tools.composition.series_chain import (
    MIN_ANCHORS,
    NAME_HOLD_MIN_MEMBERS,
    TOLERANCE_SIGMAS,
    Pair,
    chains_of,
    committed_ions,
    series_test,
    tolerance_ppm,
)


#: The window record's key the series facts are recorded under.
SERIES_CHAINS = "series_chains"

#: The thresholds the facts are read at, for the step's outcome.
THRESHOLDS = {
    "min_anchors": MIN_ANCHORS,
    "tolerance_sigmas": TOLERANCE_SIGMAS,
    "name_hold_min_members": NAME_HOLD_MIN_MEMBERS,
}


def two_routes_of(anchor: Any) -> bool:
    """Whether a batch peak's standing route fact says it is seen through two
    routes; False where it has none."""
    record = standing_route_fact_record(anchor)
    return bool(record and record.get("two_routes"))


def peak_series_record(
    chains: Any,
    competitors: Optional[Mapping],
    committed: Mapping,
    tol_ppm: Optional[float],
) -> dict:
    """What a batch peak records under :data:`SERIES_CHAINS`.

    :param chains: Its chains (``series_chain.PairChains``), None for none.
    :param competitors: Its competitors record (``level_competitors``), None
        where its mode has no level space.
    :param committed: Its mode's committed ions
        (``series_chain.committed_ions``).
    :param tol_ppm: The spacing tolerance; None where the batch has no window.
    """
    record: dict[str, Any] = {
        "best_unit": None,
        "anchored": False,
        "ch2_size": 1,
        "cf2_size": 1,
        "chains": [],
        **(chains.to_json() if chains is not None else {}),
        "tolerance_ppm": None if tol_ppm is None else round(tol_ppm, 4),
        "competitors_recorded": competitors is not None,
    }
    tests = []
    if competitors is not None and any(
        chain.anchored for chain in (chains.chains if chains is not None else ())
    ):
        for entry in competitors.get("competitors") or []:
            tests.append(
                series_test(
                    str(entry.get("ion")),
                    chains,
                    committed,
                    isotope_line=SOURCE_ISOTOPE_LINE in (entry.get("sources") or []),
                ).to_json()
            )
    record["competitors"] = tests
    record["competitors_excluded"] = sum(1 for test in tests if test.get("excluded"))
    record["competitors_untested"] = sum(1 for test in tests if not test["tested"])
    return record


def batch_series_records(
    anchors: list,
    records: Mapping[str, dict],
    channels: Mapping[str, str],
    sigma_ppm: Optional[float],
) -> dict[str, dict]:
    """Every recorded batch peak's series facts.

    :param anchors: The batch's peaks that read a formula
        (``batch_window.reads_a_formula``): the committed pairs.
    :param records: Batch peak -> its window record: the pooled m/z and the
        competitors are read from it. A peak with none is still a member and
        a committed ion, at no known m/z.
    :param channels: Each mechanism's notation, by id: the adduct a chain
        runs on. A peak whose mechanism has none is in no chain.
    :param sigma_ppm: The run window's sigma; None where the batch has none.
    :return: Batch peak id -> its record, for the peaks in ``records``.
    """
    tol_ppm = tolerance_ppm(sigma_ppm)
    by_mode: dict[Optional[str], list] = defaultdict(list)
    for anchor in anchors:
        by_mode[anchor.ionization_mode_id].append(anchor)
    out: dict[str, dict] = {}
    for held in by_mode.values():
        pairs = [
            Pair(
                pair_id=anchor.batch_peak_id,
                formula=anchor.consensus_formula,
                adduct=channel,
                mz=(records.get(anchor.batch_peak_id) or {}).get("pooled_mz"),
                two_routes=two_routes_of(anchor),
            )
            for anchor in held
            if (channel := channels.get(anchor.ionization_mechanism_id))
        ]
        chains = chains_of(pairs, tol_ppm=tol_ppm)
        committed = committed_ions(anchor.consensus_ion_formula for anchor in held)
        for anchor in held:
            record = records.get(anchor.batch_peak_id)
            if record is None:
                continue
            out[anchor.batch_peak_id] = peak_series_record(
                chains.get(anchor.batch_peak_id),
                record.get(BATCH_COMPETITORS),
                committed,
                tol_ppm,
            )
    return out


def series_summary(records: Iterable[Mapping]) -> dict:
    """The step's counts of the batch peaks' series records."""
    read = [record for record in records if isinstance(record, Mapping)]
    return {
        "thresholds": THRESHOLDS,
        "peaks_read": len(read),
        "peaks_in_a_chain": sum(1 for one in read if one.get("chains")),
        "peaks_anchored": sum(1 for one in read if one.get("anchored")),
        "peaks_ch2_at_hold": sum(
            1 for one in read if (one.get("ch2_size") or 0) >= NAME_HOLD_MIN_MEMBERS
        ),
        "competitors_excluded": sum(
            one.get("competitors_excluded") or 0 for one in read
        ),
    }


__all__ = [
    "SERIES_CHAINS",
    "THRESHOLDS",
    "batch_series_records",
    "peak_series_record",
    "series_summary",
    "two_routes_of",
]
