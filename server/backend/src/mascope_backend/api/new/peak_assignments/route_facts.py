"""The route fact on the batch ledger: a neutral's two routes co-varying above
the run's own bar, recorded with no verdict.

A fact of the three parts ``docs/dev/assignment_levels.md`` names, for the
level's 4a (peaky's contract, §1.3 and §8; "The fact map", MAS-1704). The rule
is ``mascope_tools.composition.route_fact``'s; this module reads it on a
batch: per partition (one ionization mode on one instrument type), the batch
peaks that commit a formula through a mechanism are the committed M0s, each a
trace of its members' heights in the samples whose member commits that
reading.

What it records:

- **Per run and route pair** (:func:`read_batch_route_facts`' summary, kept in
  the "Read co-variation" step's outcome): each bar the partition calibrated,
  with how many CHO neutrals and how many formula-neighbour decoys per delta it
  read, the shares at each r, and the bar or why there is none. The neutrals
  and the decoys themselves are not kept.
- **Per batch peak** (:data:`ROUTE_FACT_KEY`): every route pair the peak sits on
  whose other route ion is a batch peak too, with the route r beyond the common
  trend, the spectra shared, the bar and whether the r clears it, the files the
  two route ions are committed in together ("two routes", a tag), the
  exclusions that apply, and ``fact``: whether a route clears its bar with
  nothing excluding it.

Nothing reads it yet: the level does once MAS-1634 takes peaky's rules. The
co-variation record (``provenance.co_variation``) is left as it is. The record
stands while the batch peak's consensus names the formula and mechanism it was
read for, as the co-variation record does (``batch_peaks.compute_consensus``).
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional

from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    ROUTE_FACT_KEY,
)
from mascope_tools.composition.profiles import get_reagent_profile
from mascope_tools.composition.route_fact import (
    LABELLED_CLUSTER,
    ROUTE_COFILES,
    ROUTE_FACT_GRID,
    ROUTE_FACT_LR,
    ROUTE_FACT_MIN_OWN,
    ROUTE_FACT_MIN_SPECTRA,
    PartitionRouteFacts,
    Reading,
    read_partition,
)
from mascope_tools.composition.utils import formula_identity, ion_identity


#: The thresholds a run reads the route fact at, for its record.
THRESHOLDS = {
    "grid": list(ROUTE_FACT_GRID),
    "min_lr": ROUTE_FACT_LR,
    "min_own": ROUTE_FACT_MIN_OWN,
    "min_spectra": ROUTE_FACT_MIN_SPECTRA,
    "cofiles": ROUTE_COFILES,
}


def _ion_text(ion_formula: Optional[str]) -> Optional[str]:
    """An ion formula as one text however it was spelled; None for none."""
    identity = ion_identity(ion_formula)
    return None if identity is None else "".join(identity)


def profile_clusters(profiles: Iterable[str]) -> list[str]:
    """The detection adducts of the named reagent profiles, sorted: the
    clusters a negative run's route fact may read. A name no profile has is
    left out."""
    clusters: set[str] = set()
    for name in profiles:
        try:
            clusters.update(get_reagent_profile(name).detection)
        except KeyError:
            continue
    return sorted(clusters)


def partition_readings(
    channels: Iterable[Any],
) -> tuple[list[Reading], dict[str, Any]]:
    """The route rule's readings of a partition's committed batch peaks.

    :param channels: Each committed batch peak's reading, with
        ``batch_peak_id``, ``formula``, ``ion_formula`` and ``channel`` (its
        mechanism's notation): ``batch_coherence.Channel``.
    :return: The readings, and batch peak id -> its channel.
    """
    readings = []
    by_id = {}
    for channel in channels:
        by_id[channel.batch_peak_id] = channel
        readings.append(
            Reading(
                reading_id=channel.batch_peak_id,
                formula=formula_identity(channel.formula),
                adduct=channel.channel,
                ion_formula=_ion_text(channel.ion_formula),
            )
        )
    return readings, by_id


def partition_traces(
    readings: Iterable[Reading], committed: Mapping[str, Mapping[str, float]]
) -> dict[tuple[str, str], dict[str, float]]:
    """Each committed M0's trace: (neutral, adduct) -> sample -> height, the
    tallest of the batch peaks that read it, in the samples whose member
    commits it.

    :param committed: Batch peak id -> sample -> its member's height, where
        the member commits the batch peak's reading.
    """
    traces: dict[tuple[str, str], dict[str, float]] = {}
    for reading in readings:
        trace = traces.setdefault(reading.key, {})
        for sample, height in (committed.get(reading.reading_id) or {}).items():
            if height is None:
                continue
            if sample not in trace or height > trace[sample]:
                trace[sample] = height
    return traces


def route_fact_record(
    channel: Any, facts: PartitionRouteFacts, reading_id: str, run_id: Optional[str]
) -> dict:
    """What a batch peak carries under :data:`ROUTE_FACT_KEY`.

    :param channel: Its reading (``batch_coherence.Channel``).
    :param facts: Its partition's route facts.
    :param reading_id: Its id.
    :param run_id: The batch run that read it.
    :return: The record, JSON-ready: the reading it was read for, the fact,
        two routes, the exclusions and every route with its r, bar and files.
    """
    fact = facts.facts[reading_id]
    return {
        "formula": channel.formula,
        "ionization_mechanism_id": channel.ionization_mechanism_id,
        "adduct": channel.channel,
        **fact.to_json(),
        "polarity": facts.polarity,
        "min_spectra": ROUTE_FACT_MIN_SPECTRA,
        "batch_peak_run_id": run_id,
    }


def read_batch_route_facts(
    partitions: Mapping[tuple[Optional[str], Optional[str]], Iterable[Any]],
    committed: Mapping[str, Mapping[str, float]],
    *,
    profile_by_sample: Optional[Mapping[str, str]] = None,
    batch_peak_run_id: Optional[str] = None,
) -> tuple[dict[str, dict], dict]:
    """Read every partition's route facts.

    :param partitions: (ionization mode id, instrument type) -> its committed
        batch peaks' readings (``batch_coherence.Channel``).
    :param committed: Batch peak id -> sample -> its member's height, where
        the member commits the batch peak's reading.
    :param profile_by_sample: Sample -> the reagent profile its latest
        completed run resolved; a partition's clusters are its samples'
        profiles' detection adducts.
    :param batch_peak_run_id: The run doing it, for the records.
    :return: Batch peak id -> its record (:data:`ROUTE_FACT_KEY`), and the
        run's summary: the thresholds, every partition's bars and counts, and
        their sums.
    """
    profile_by_sample = profile_by_sample or {}
    records: dict[str, dict] = {}
    summaries = []
    for (mode_id, instrument_type), channels in sorted(
        partitions.items(), key=lambda item: (str(item[0][0]), str(item[0][1]))
    ):
        readings, by_id = partition_readings(channels)
        if not readings:
            continue
        traces = partition_traces(readings, committed)
        held = {sample for trace in traces.values() for sample in trace}
        profiles = sorted(
            {profile_by_sample[s] for s in held if profile_by_sample.get(s)}
        )
        clusters = profile_clusters(profiles)
        facts = read_partition(
            readings,
            traces,
            instrument_type=instrument_type,
            clusters=clusters,
            labelled=LABELLED_CLUSTER in clusters,
            n_files=len(held),
        )
        for reading_id in facts.facts:
            records[reading_id] = route_fact_record(
                by_id[reading_id], facts, reading_id, batch_peak_run_id
            )
        summaries.append(
            {
                "ionization_mode_id": mode_id,
                "instrument_type": instrument_type,
                "profiles": profiles,
                "clusters": clusters,
                **facts.summary(),
            }
        )
    summary = {
        "thresholds": THRESHOLDS,
        "partitions": summaries,
        **{
            key: sum(p[key] for p in summaries)
            for key in (
                "rows_read",
                "rows_with_fact",
                "rows_excluded",
                "rows_two_routes",
            )
        },
    }
    return records, summary


__all__ = [
    "ROUTE_FACT_KEY",
    "THRESHOLDS",
    "partition_readings",
    "partition_traces",
    "profile_clusters",
    "read_batch_route_facts",
    "route_fact_record",
]
