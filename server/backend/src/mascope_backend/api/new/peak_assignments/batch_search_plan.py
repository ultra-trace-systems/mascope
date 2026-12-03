"""What the batch untargeted search plans and merges, with no database.

Which anchors are searched and on which member: the batch's own split of a
partition's occurrence distribution (:func:`occurrence_split`), the anchors
persistent above it (:func:`persistent_anchors`), each anchor's brightest
member (:func:`choose_representatives`) grouped by sample
(:func:`group_by_sample`). Then what the searches read: one sample's rows as
readings of their anchors (:func:`search_readings`), and the merge across
samples (:func:`merge_search_rows`) that keeps a line's isotopologue reading
over its standalone one. The search itself is ``batch_untargeted``; the
propagation of its decisions is ``batch_propagation``. Pure functions and
records only: nothing here reads or writes a session.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable, Optional

import numpy as np

from mascope_backend.api.new.peak_assignments.batch_peaks import (
    ROLE_ISO_CHILD,
    role_code,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ARTIFACT,
    ROLE_M0,
    ROLE_REAGENT,
)
from mascope_backend.api.new.peak_assignments.tiers import TIER_RANK


#: A member row stores its role as a code; these are the two a pre-pass writes,
#: resolved once so the comparison in :func:`choose_representatives` is on plain
#: integers.
CLAIMED_ROLE_CODES = frozenset({role_code(ROLE_REAGENT), role_code(ROLE_ARTIFACT)})

#: The fewest spectra a partition must hold before its occurrence distribution
#: is split. Under ten a share moves in steps of a tenth or more, and the split
#: falls between two of a handful of values wherever they happen to lie: on the
#: testbed's ledgers folded from three to six samples it lands at 0.50, 0.58,
#: 0.70 or 0.83 with nothing between the modes to tell them apart.
MIN_PERSISTENCE_SPECTRA = 10

#: The band the split is held inside. Otsu's method returns a split whatever
#: the distribution, also one with no two modes to separate: a batch whose
#: peaks are nearly all transient would split near its low end and take every
#: recurring noise line, one whose peaks are nearly all persistent near its
#: top and take nothing. Where the distribution is the bimodal one a batch
#: shows - nearly every trace in under a tenth of the spectra or in over nine
#: tenths - the split falls well inside: on the testbed's ledgers of 87 to 547
#: samples, Orbitrap and TOF, at 0.48 to 0.56 every time.
SPLIT_BOUNDS = (0.25, 0.75)


# --- pure helpers ---------------------------------------------------------------


def occurrence_split(shares: Iterable[float], n_spectra: int) -> Optional[float]:
    """The batch's own split of a partition's occurrence distribution, or None.

    Each anchor is one trace, so the distribution is the share of the
    partition's spectra each anchor's peak is present in, one value per
    anchor: an ion present in five hundred spectra and a noise spike seen
    twice count once each. The split is Otsu's: the threshold that maximises
    the variance between the shares below it and those above (Otsu 1979,
    IEEE Trans. Syst. Man Cybern. 9, 62-66), placed midway between the two
    neighbouring shares it falls between, so no share sits on it. Held inside
    :data:`SPLIT_BOUNDS`.

    :param shares: Each anchor's share of the partition's spectra, in [0, 1].
    :param n_spectra: How many spectra the partition holds.
    :return: The split, or None where the partition holds fewer than
        :data:`MIN_PERSISTENCE_SPECTRA` spectra or every anchor's share is the
        same: there is then nothing to split, and no anchor is persistent.
    """
    if n_spectra < MIN_PERSISTENCE_SPECTRA:
        return None
    values, counts = np.unique(
        np.asarray(list(shares), dtype=float), return_counts=True
    )
    if len(values) < 2:
        return None
    weights = counts / counts.sum()
    below = np.cumsum(weights)[:-1]
    above = 1.0 - below
    below_sum = np.cumsum(weights * values)[:-1]
    total = float((weights * values).sum())
    between = below * above * (below_sum / below - (total - below_sum) / above) ** 2
    cut = int(np.argmax(between))
    split = 0.5 * float(values[cut] + values[cut + 1])
    low, high = SPLIT_BOUNDS
    return min(max(split, low), high)


@dataclass(frozen=True)
class Occurrence:
    """How often one anchor's peak recurs across its partition's spectra.

    :ivar n_present: The spectra holding the peak.
    :ivar n_samples: The spectra the partition holds.
    :ivar split: The partition's split (:func:`occurrence_split`).
    """

    n_present: int
    n_samples: int
    split: float

    @property
    def share(self) -> float:
        return self.n_present / self.n_samples

    def record(
        self, annotation: Optional["Annotation"], batch_peak_run_id: Optional[str]
    ) -> dict:
        """The anchor's persistence record (``batch_peaks.PERSISTENCE_KEY``):
        the admission and the reading the search elected on it, where it
        elected a monoisotopic one of the anchor's own."""
        # An isotope line of another batch peak's ion is no reading of the
        # anchor's own; only a line names an owner.
        elected = annotation is not None and annotation.role == ROLE_M0
        return {
            "share": round(self.share, 4),
            "n_present": self.n_present,
            "n_samples": self.n_samples,
            "split": round(self.split, 4),
            "formula": annotation.formula if elected else None,
            "ion_formula": annotation.ion_formula if elected else None,
            "ionization_mechanism_id": (
                annotation.ionization_mechanism_id if elected else None
            ),
            "batch_peak_run_id": batch_peak_run_id,
        }


def persistent_anchors(
    counts: Iterable[tuple[str, tuple, int]], spectra: dict[tuple, int]
) -> tuple[dict[str, Occurrence], dict[tuple, Optional[float]]]:
    """The anchors whose peak is present in more of their partition's spectra
    than the partition's split.

    :param counts: (anchor id, partition, the spectra its peak is in), for
        every anchor of the batch whatever it reads: the distribution is the
        batch's, not the unassigned anchors'.
    :param spectra: Partition -> the spectra it holds.
    :return: The persistent anchors' occurrences, and each partition's split
        (None where it has none).
    """
    by_partition: dict[tuple, list[tuple[str, int]]] = defaultdict(list)
    for anchor, partition, n_present in counts:
        by_partition[partition].append((anchor, n_present))
    persistent: dict[str, Occurrence] = {}
    splits: dict[tuple, Optional[float]] = {}
    for partition, anchors in by_partition.items():
        n_samples = spectra.get(partition, 0)
        split = (
            occurrence_split((n / n_samples for _, n in anchors), n_samples)
            if n_samples
            else None
        )
        splits[partition] = split
        if split is None:
            continue
        for anchor, n_present in anchors:
            if n_present / n_samples > split:
                persistent[anchor] = Occurrence(n_present, n_samples, split)
    return persistent, splits


def choose_representatives(members: Iterable[Any]) -> dict[str, Any]:
    """The brightest member of each anchor: the real spectrum its search runs on.

    A member with no intensity counts as the dimmest, not as a candidate.

    A member a pre-pass claimed is not a candidate at all. Its anchor reads as
    unassigned - a reagent or artifact row carries no formula, so the consensus
    has nothing to vote on - but the peak is the source's own chemistry or the
    detector's ringing, and was deliberately taken out of the per-sample stages
    before either ran. Without this the batch search would be the one path that
    puts an analyte formula back onto it, which is the phantom the pre-passes
    exist to prevent. An anchor whose members are all claimed this way is left
    with no representative and is never searched; a mixed anchor is still
    searched, on a member that is a real peak.

    Nor is a member that already reads a formula. An anchor most of whose
    members a pre-pass claimed stays unassigned however its other members read
    (``batch_peaks._source_consensus``), and a peak its sample's ledger
    explains is never searched, as a run never searches its Stage A's peaks
    (:attr:`pipeline.RunContext.explained_peak_ids`). The anchor is searched on
    the brightest member that reads nothing.

    :param members: Occurrence rows (or anything carrying ``batch_peak_id``,
        ``sample_item_id``, ``sample_peak_id``, ``intensity``, ``role`` and
        ``candidate``).
    :return: anchor id -> the member chosen for it.
    """
    best: dict[str, Any] = {}
    for member in members:
        if getattr(member, "role", None) in CLAIMED_ROLE_CODES:
            continue
        if getattr(member, "candidate", None) is not None:
            continue
        current = best.get(member.batch_peak_id)
        if current is None or (member.intensity or 0.0) > (current.intensity or 0.0):
            best[member.batch_peak_id] = member
    return best


def group_by_sample(representatives: dict[str, Any]) -> dict[str, list[Any]]:
    """The representatives by the sample they are in: one search per sample,
    over every anchor that sample represents."""
    by_sample: dict[str, list[Any]] = defaultdict(list)
    for member in representatives.values():
        by_sample[member.sample_item_id].append(member)
    return dict(by_sample)


def owner_anchor_of(
    row: dict, rows_by_id: dict[str, dict], members_by_peak: dict[str, Any]
) -> Optional[str]:
    """The anchor an isotopologue row's owner peak sits in, in the same sample.

    The search names an owner by the assignment id it minted for the owner's
    row; that row names the owner's peak, and the peak's member names its
    anchor. Any missing link means no owner: the isotopologue then stands on
    its own rather than pointing at a peak the batch does not hold.
    """
    if row.get("role") != ROLE_ISO_CHILD or not row.get("owner_peak_assignment_id"):
        return None
    owner_row = rows_by_id.get(row["owner_peak_assignment_id"])
    if owner_row is None:
        return None
    owner_member = members_by_peak.get(owner_row["sample_peak_id"])
    return owner_member.batch_peak_id if owner_member is not None else None


@dataclass
class Annotation:
    """What the search decided for one anchor: the identity its representative
    won, the role it plays and, for an isotopologue, the anchor of its owner."""

    formula: str
    ion_formula: Optional[str]
    ionization_mechanism_id: Optional[str]
    role: str
    owner_batch_peak_id: Optional[str]


@dataclass(frozen=True)
class Reading:
    """One search row on a member of a searched anchor.

    ``owner_batch_peak_id`` is set when the row reads the member as an
    isotopologue of another searched anchor's ion (:func:`owner_anchor_of`):
    the reading is that anchor's claim on the member. Any other reading stands
    on its own.
    """

    batch_peak_id: str
    sample_item_id: str
    row: dict
    owner_batch_peak_id: Optional[str]

    @property
    def is_claim(self) -> bool:
        return self.owner_batch_peak_id is not None

    def annotation(self) -> Annotation:
        return Annotation(
            formula=self.row["assigned_formula"],
            ion_formula=self.row.get("ion_formula"),
            ionization_mechanism_id=self.row.get("ionization_mechanism_id"),
            role=self.row["role"],
            owner_batch_peak_id=self.owner_batch_peak_id,
        )


@dataclass
class SearchMerge:
    """Every sample's search, merged into one reading per anchor.

    :ivar annotations: Anchor id -> the reading the anchor takes.
    :ivar readings: Sample id -> the readings to write onto that sample's
        members: every standalone reading of an anchor decided standalone,
        and every claim by a committed ion, also one that is not the anchor's
        chosen claim: that sample's member keeps its own sample's reading.
    :ivar withheld: Sample id -> the peaks whose standalone reading was dropped
        for an isotopologue reading another sample gave their anchor. The
        sample is searched again without them, so the dropped election claims
        none of its lines.
    """

    annotations: dict[str, Annotation]
    readings: dict[str, list[Reading]]
    withheld: dict[str, set[str]]


def _reading_rank(reading: Reading) -> tuple:
    """Best first: the higher tier, then the better fit, then fixed keys, so
    a choice between two readings never follows the order samples were
    searched in."""
    fit = reading.row.get("fit_score")
    return (
        -TIER_RANK.get(reading.row.get("tier"), 0),
        -(fit if fit is not None else 0.0),
        reading.owner_batch_peak_id or "",
        reading.sample_item_id,
        str(reading.row.get("sample_peak_id") or ""),
    )


def search_readings(
    rows_by_sample: dict[str, list[dict]], members: Iterable[Any]
) -> dict[str, list[Reading]]:
    """Every sample's search rows as readings of the searched anchors.

    A row on no member of a searched anchor, or with no formula, is no reading.
    Nor is one on a member a pre-pass claimed: it is not a representative, so
    the search did not enumerate it, but an envelope scored against the whole
    spectrum can still land an isotopologue row on it, and that row must not
    overwrite the claim.

    :param rows_by_sample: Sample id -> that sample's search rows.
    :param members: Every member of the searched anchors.
    :return: Anchor id -> its readings, in no meaningful order.
    """
    members_by_sample: dict[str, dict[str, Any]] = defaultdict(dict)
    for member in members:
        members_by_sample[member.sample_item_id][member.sample_peak_id] = member
    readings: dict[str, list[Reading]] = defaultdict(list)
    for sample_item_id, rows in rows_by_sample.items():
        members_by_peak = members_by_sample.get(sample_item_id, {})
        rows_by_id = {row["peak_assignment_id"]: row for row in rows}
        for row in rows:
            member = members_by_peak.get(row["sample_peak_id"])
            if member is None or not row.get("assigned_formula"):
                continue
            if member.role in CLAIMED_ROLE_CODES:
                continue
            readings[member.batch_peak_id].append(
                Reading(
                    batch_peak_id=member.batch_peak_id,
                    sample_item_id=sample_item_id,
                    row=row,
                    owner_batch_peak_id=owner_anchor_of(
                        row, rows_by_id, members_by_peak
                    ),
                )
            )
    return dict(readings)


def merge_search_rows(
    rows_by_sample: dict[str, list[dict]], members: Iterable[Any]
) -> SearchMerge:
    """Merge every sample's search rows into one reading per anchor.

    Each sample's search reads the anchors it represents and, through their
    envelopes, any line of theirs in its spectrum. An anchor can therefore be
    read in two samples: on its own where it is the representative, and as an
    isotopologue where another anchor's ion claimed its peak. Within one sample
    the finder settles that by never enumerating a claimed line, and the merge
    applies the same rule across samples:

    - An anchor some sample reads as an isotopologue of a **committed** ion
      takes that reading. An ion is committed when its anchor's decided
      reading is its own election: the anchor stands on its own and was not
      itself taken as another ion's line.
    - Otherwise the anchor keeps its standalone reading.
    - A claim by an ion that is not committed is dropped. An anchor left with
      nothing else stays unannotated rather than taking a line of an ion the
      batch does not hold.

    A chain resolves from its head: an anchor's claims wait on their owners'
    own decisions, so an M+2 claimed by an ion that another sample read as an
    M+1 is not that ion's line. Anchors are decided lightest first, which
    decides an owner before its lines. Nothing depends on the order of
    ``rows_by_sample``: of several readings the best is taken
    (:func:`_reading_rank`).

    These rules decide the anchor's annotation. The members are written
    sample by sample (:attr:`SearchMerge.readings`): a standalone reading when
    the anchor is decided standalone, and every claim by a committed ion, the
    chosen one or not. A member whose sample read the line as the line of
    another committed ion than the chosen one keeps that sample's reading.

    :param rows_by_sample: Sample id -> that sample's search rows.
    :param members: Every member of the searched anchors (``batch_peak_id``,
        ``sample_item_id``, ``sample_peak_id``, ``role``).
    :return: The merge.
    """
    readings_by_anchor = search_readings(rows_by_sample, members)
    decided: dict[str, Optional[Reading]] = {}
    deciding: set[str] = set()

    def committed(claim: Reading) -> bool:
        # The owner is a target only in the sample it represents, so its one
        # standalone reading is the election that made the claim.
        owner = decide(claim.owner_batch_peak_id)
        return owner is not None and not owner.is_claim

    def decide(anchor: str) -> Optional[Reading]:
        if anchor in decided:
            return decided[anchor]
        if anchor in deciding:
            # A loop of claims, two lines each read as the other's
            # isotopologue. Only an element whose lighter isotope is the rarer
            # one can make it. An ion still being decided is not committed, so
            # the anchor decided first takes the other's claim, and the order
            # below fixes which that is.
            return None
        deciding.add(anchor)
        readings = readings_by_anchor.get(anchor, [])
        claims = [r for r in readings if r.is_claim and committed(r)]
        own = [r for r in readings if not r.is_claim]
        deciding.discard(anchor)
        decided[anchor] = min(claims or own, key=_reading_rank, default=None)
        return decided[anchor]

    def lightest(anchor: str) -> tuple:
        mzs = [
            float(r.row["sample_peak_mz"])
            for r in readings_by_anchor[anchor]
            if r.row.get("sample_peak_mz") is not None
        ]
        return (min(mzs, default=float("inf")), anchor)

    order = sorted(readings_by_anchor, key=lightest)
    for anchor in order:
        decide(anchor)

    annotations: dict[str, Annotation] = {}
    kept: dict[str, list[Reading]] = defaultdict(list)
    withheld: dict[str, set[str]] = defaultdict(set)
    for anchor in order:
        chosen = decided[anchor]
        if chosen is not None:
            annotations[anchor] = chosen.annotation()
        for reading in readings_by_anchor[anchor]:
            if reading.is_claim:
                if committed(reading):
                    kept[reading.sample_item_id].append(reading)
            elif chosen is not None and chosen.is_claim:
                withheld[reading.sample_item_id].add(reading.row["sample_peak_id"])
            else:
                kept[reading.sample_item_id].append(reading)
    return SearchMerge(
        annotations=annotations, readings=dict(kept), withheld=dict(withheld)
    )
