"""Two batch peaks with one consensus reading: which is the principal, and
how far apart they sit (MAS-1732; the reference engine's hand-over rule 12.8).

The fold keeps one member per sample in each batch peak
(``batch_peak_terms.fold_in_sample``). Where it makes one ion twice, two batch
peaks of one partition carry the same consensus reading: the same formula
through the same mechanism, as the same ion. Each batch peak of such a reading but one is
marked with the one it shares the reading with, its principal: the batch peak
with the most members, the first by id on a tie, as
``batch_known_species.settle_twins`` picks its claiming twin; and where that
stage held one of them as the twin of another, the one it names
(``twin_of``), since the first that claims wins there. The mark says
how far apart the two traces' centres sit, in ppm and in half-FWHMs, and of
what kind the gap is:

- :data:`KIND_SAME_LINE`: at most half the FWHM at that m/z, so the two are
  one line the fold split;
- :data:`KIND_RESOLVED`: wider, two lines the instrument resolves;
- :data:`KIND_UNKNOWN_WIDTH`: no width is known for either batch peak.

Nothing is joined, and no tier, level, disposition, consensus or stamp reads
the mark: the batch ledger serves it and the ledger export writes it. A known
species split over two batch peaks keeps its twin record
(``batch_known_species``: ``held`` twin, ``twin_of``) and that twin gets no
second mark; a batch peak the known-species stage decided on otherwise
(present, absent or unpooled, no twin held) is marked as any other. An
isotope line is its owner's line, not a reading of its own.

The mark is recomputed with the consensus: each recompute reads every
batch peak of the batches it touched (:func:`mark_shared_readings`), since a
vote on one batch peak can make or break another's pair. The known-species
stage runs it again after it writes or clears its records, since a twin
record makes or breaks a mark too.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from sqlalchemy import or_, select

from mascope_backend.api.new.peak_assignments.batch_peak_terms import (
    DEFAULT_DRIFT_MARGIN_PPM,
    _member,
    mz_from_delta,
)
from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    known_species_record_of,
    line_owner_of,
)
from mascope_backend.db import BatchPeak, BatchPeakOccurrence


#: The provenance key a batch peak carries its mark under.
SHARED_READING_KEY = "shared_reading"

#: The ``held`` a known-species record names for a twin held for the batch
#: peak that claims the species: ``batch_known_species.HELD_TWIN``, which this
#: module cannot import (that one imports the consensus recompute, which
#: imports this). A test pins the two equal.
HELD_TWIN = "twin"

#: The kinds of gap between a marked batch peak and its principal.
KIND_SAME_LINE = "same_line"
KIND_RESOLVED = "resolved"
KIND_UNKNOWN_WIDTH = "unknown_width"


@dataclass(frozen=True)
class Reading:
    """One batch peak as the mark reads it.

    :ivar partition: The batch, the ionization mode and the intensity unit.
    :ivar ion_formula: The ion its members read. An isotope line's reading
        names its parent's neutral formula and mechanism, and an ion of its
        own (``[13C]...``, ``[81Br]...``): another ion, so no shared reading.
    :ivar n_members: Its members, one per sample.
    :ivar centre: The m/z its members sit at, their median.
    :ivar half_fwhm_ppm: Half the FWHM at its m/z, in ppm, or None where its
        anchor was minted with no resolving power.
    :ivar samples: The samples its members are in.
    :ivar markable: False for a known species' twin, held for the batch peak
        that claims it: it keeps its twin record and gets no second mark. It
        can still be a principal.
    :ivar twin_of: For such a twin, the batch peak that claims the species
        (its record's ``twin_of``), else None.
    """

    batch_peak_id: str
    partition: tuple
    formula: str
    mechanism: str
    ion_formula: Optional[str]
    n_members: int
    centre: float
    half_fwhm_ppm: Optional[float]
    samples: frozenset = frozenset()
    markable: bool = True
    twin_of: Optional[str] = None


def half_fwhm_ppm(
    tol_ppm: Optional[float], drift_margin_ppm: float = DEFAULT_DRIFT_MARGIN_PPM
) -> Optional[float]:
    """Half the FWHM an anchor's frozen tolerance was minted at, in ppm: the
    tolerance less the drift margin (``resolution_adaptive_tol_ppm``), or
    None where the anchor was minted with no resolving power."""
    if tol_ppm is None or not tol_ppm > drift_margin_ppm + 1e-9:
        return None
    return tol_ppm - drift_margin_ppm


def principal_of(readings: Iterable[Reading]) -> Reading:
    """The principal of a reading's batch peaks: the most members, the first
    by id on a tie (``batch_known_species.settle_twins``).

    Where the known-species stage held one of them as the twin of another of
    them, the principal is the one it claims for (``twin_of``), whatever its
    members: ``settle_twins`` tries the batch peaks most members first, but
    the first that claims wins, and that can be one with fewer members than
    the twin it holds. The principal is then the claimer, so the claimer
    carries no mark naming its own twin.
    """
    readings = list(readings)
    by_id = {r.batch_peak_id: r for r in readings}
    claimers = [by_id[r.twin_of] for r in readings if r.twin_of in by_id]
    return min(claimers or readings, key=lambda r: (-r.n_members, r.batch_peak_id))


def gap_mark(reading: Reading, principal: Reading) -> dict:
    """The mark a batch peak carries for its principal: the principal, the
    gap between their centres in ppm and in half-FWHMs, the kind of gap, and
    how many samples hold a member of both. The width is the marked batch
    peak's own, else the principal's."""
    gap_ppm = abs(reading.centre - principal.centre) / principal.centre * 1e6
    width = reading.half_fwhm_ppm or principal.half_fwhm_ppm
    if width is None:
        kind, in_widths = KIND_UNKNOWN_WIDTH, None
    else:
        in_widths = gap_ppm / width
        kind = KIND_SAME_LINE if gap_ppm <= width else KIND_RESOLVED
    return {
        "principal": principal.batch_peak_id,
        "principal_mz": round(principal.centre, 6),
        "gap_ppm": round(gap_ppm, 3),
        "gap_half_fwhm": None if in_widths is None else round(in_widths, 3),
        "kind": kind,
        "shared_samples": len(reading.samples & principal.samples),
    }


def reading_groups(readings: Iterable[Reading]) -> list[list[Reading]]:
    """The readings more than one batch peak of a partition carries, each
    with its batch peaks: one formula, through one mechanism, as one ion."""
    groups: dict[tuple, list[Reading]] = defaultdict(list)
    for r in readings:
        groups[(r.partition, r.formula, r.mechanism, r.ion_formula)].append(r)
    return [group for group in groups.values() if len(group) > 1]


def shared_reading_marks(readings: Iterable[Reading]) -> dict[str, dict]:
    """Batch peak id -> its mark (:func:`gap_mark`), for every batch peak of
    a shared reading but its principal and a known species' held twin.
    """
    marks: dict[str, dict] = {}
    for group in reading_groups(readings):
        principal = principal_of(group)
        for reading in group:
            if reading is not principal and reading.markable:
                marks[reading.batch_peak_id] = gap_mark(reading, principal)
    return marks


def shared_reading_of(anchor: Any) -> Optional[dict]:
    """The mark a batch peak carries (:func:`shared_reading_marks`), or None
    where it shares no reading or is its reading's principal."""
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    mark = provenance.get(SHARED_READING_KEY)
    return mark if isinstance(mark, dict) and mark.get("principal") else None


def with_shared_reading(provenance: Optional[dict], mark: Optional[dict]) -> dict:
    """A provenance with ``mark`` under :data:`SHARED_READING_KEY`, or with
    none there where ``mark`` is None; a copy, as a JSON column notices a
    reassignment only."""
    kept = {
        key: value
        for key, value in (provenance or {}).items()
        if key != SHARED_READING_KEY
    }
    if mark is not None:
        kept[SHARED_READING_KEY] = mark
    return kept


def shared_reading_columns(anchor: Any) -> dict:
    """The mark as the ledger export's flat cells (``batch_export``),
    repeated on each member as the consensus is: ``shared_reading_principal``,
    the batch peak the anchor shares its reading with, ``shared_reading_gap_ppm``,
    the gap between their centres, and ``shared_reading_kind``, ``same_line``,
    ``resolved`` or ``unknown_width``. None each on a principal and on a batch
    peak whose reading no other carries."""
    mark = shared_reading_of(anchor) or {}
    return {
        "shared_reading_principal": mark.get("principal"),
        "shared_reading_gap_ppm": mark.get("gap_ppm"),
        "shared_reading_kind": mark.get("kind"),
    }


def _reading(anchor: Any, members: list) -> Reading:
    """A loaded batch peak and its members' (sample, offset) as the mark reads
    them."""
    centre = (
        statistics.median(mz_from_delta(anchor.mz, delta) for _, delta in members)
        if members
        else anchor.mz
    )
    twin = _held_as_twin(anchor)
    return Reading(
        batch_peak_id=anchor.batch_peak_id,
        partition=(
            anchor.sample_batch_id,
            anchor.ionization_mode_id,
            anchor.intensity_variable,
        ),
        formula=anchor.consensus_formula,
        mechanism=anchor.ionization_mechanism_id,
        ion_formula=anchor.consensus_ion_formula,
        n_members=anchor.n_present or len(members),
        centre=centre,
        half_fwhm_ppm=half_fwhm_ppm(anchor.mz_tol_ppm),
        samples=frozenset(sample for sample, _ in members),
        markable=twin is None,
        twin_of=twin,
    )


def _held_as_twin(anchor: Any) -> Optional[str]:
    """The batch peak that claims a batch peak's species, where the
    known-species stage holds it as that one's twin (its record's ``held``
    and ``twin_of``), else None: such a twin carries its principal in
    ``twin_of`` already."""
    record = known_species_record_of(anchor)
    if record is None or record.get("held") != HELD_TWIN:
        return None
    return record.get("twin_of") or ""


async def mark_shared_readings(session, sample_batch_ids: Iterable[str]) -> int:
    """Recompute the marks of the given batches' batch peaks, and write each
    that moved onto its provenance.

    Reads every batch peak of the batches that reads a formula through a
    mechanism, or carries a mark, in a few short columns, and loads in full
    only those of a shared reading and those whose mark comes off, with the
    members of the first. Runs on the caller's session, after its consensus
    recompute wrote (it flushes first, so the readings just voted are what
    it reads). The known-species stage runs it too, after it writes or
    clears its records.

    :return: How many batch peaks' marks were written.
    """
    batches = sorted(set(sample_batch_ids))
    if not batches:
        return 0
    await session.flush()
    rows = (
        await session.execute(
            select(
                BatchPeak.batch_peak_id,
                BatchPeak.sample_batch_id,
                BatchPeak.ionization_mode_id,
                BatchPeak.intensity_variable,
                BatchPeak.consensus_formula,
                BatchPeak.consensus_ion_formula,
                BatchPeak.ionization_mechanism_id,
                BatchPeak.provenance[SHARED_READING_KEY].as_string().label("mark"),
            ).where(
                BatchPeak.sample_batch_id.in_(batches),
                or_(
                    (BatchPeak.consensus_formula.is_not(None))
                    & (BatchPeak.ionization_mechanism_id.is_not(None)),
                    BatchPeak.provenance[SHARED_READING_KEY].as_string().is_not(None),
                ),
            )
        )
    ).all()
    keys: dict[tuple, list[str]] = defaultdict(list)
    marked = set()
    for row in rows:
        if row.mark is not None:
            marked.add(row.batch_peak_id)
        if row.consensus_formula and row.ionization_mechanism_id:
            keys[
                (
                    row.sample_batch_id,
                    row.ionization_mode_id,
                    row.intensity_variable,
                    row.consensus_formula,
                    row.ionization_mechanism_id,
                    row.consensus_ion_formula,
                )
            ].append(row.batch_peak_id)
    grouped = {bp_id for ids in keys.values() if len(ids) > 1 for bp_id in ids}
    load = sorted(grouped | marked)
    if not load:
        return 0
    anchors = (
        (
            await session.execute(
                select(BatchPeak).where(BatchPeak.batch_peak_id.in_(load))
            )
        )
        .scalars()
        .all()
    )
    members: dict[str, list] = defaultdict(list)
    if grouped:
        for bp_id, sample, delta in (
            await session.execute(
                select(
                    BatchPeakOccurrence.batch_peak_id,
                    BatchPeakOccurrence.sample_item_id,
                    BatchPeakOccurrence.mz_delta_ppm,
                ).where(BatchPeakOccurrence.batch_peak_id.in_(sorted(grouped)))
            )
        ).all():
            members[bp_id].append((sample, delta))
    marks = shared_reading_marks(
        _reading(bp, members[bp.batch_peak_id])
        for bp in anchors
        if bp.batch_peak_id in grouped and line_owner_of(bp) is None
    )
    written = 0
    for bp in anchors:
        mark = marks.get(bp.batch_peak_id)
        if shared_reading_of(bp) != mark:
            bp.provenance = with_shared_reading(bp.provenance, mark)
            written += 1
    return written


__all__ = [
    "HELD_TWIN",
    "KIND_RESOLVED",
    "KIND_SAME_LINE",
    "KIND_UNKNOWN_WIDTH",
    "SHARED_READING_KEY",
    "Reading",
    "gap_mark",
    "half_fwhm_ppm",
    "mark_shared_readings",
    "principal_of",
    "reading_groups",
    "shared_reading_columns",
    "shared_reading_marks",
    "shared_reading_of",
    "with_shared_reading",
]
