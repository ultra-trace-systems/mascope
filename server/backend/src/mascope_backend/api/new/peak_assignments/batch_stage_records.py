"""The records the batch's stages keep on a batch peak, in its provenance.

Each has its key, the reader of what the anchor carries (``..._record_of``)
and the test of whether that still stands beside the anchor's reading: the
stale mark, the series, the co-variation, the continuity grade, the diagnostic
and stamped isotopologues, the merged isotopologues, the batch checks, the key
of the batch's identification level, the known species and the water ladder.
The persistence record and the flat-series flag are ``batch_persistence``'s.
The batch ledger's reads for the API are ``batch_peaks_records``.

Split from ``batch_peaks``, which re-exports every public name here, so
``from ...batch_peaks import series_record_of`` keeps working. Of its five
modules this one imports ``batch_peak_terms`` alone. The recompute that keeps
the records is ``batch_peaks.compute_consensus``.
"""

from __future__ import annotations

from typing import Any, Optional

from mascope_backend.api.new.peak_assignments.batch_peak_terms import (
    ROLE_M0,
    ROLE_REAGENT,
    _member,
)


#: The mark a consensus recompute leaves on a record its batch peak's reading
#: no longer names (:func:`compute_consensus`): the record is kept, so the
#: stage that wrote it reads it again when it re-runs, and a reading that comes
#: back to it finds it standing again; no reader serves it meanwhile.
STALE_KEY = "stale"


def is_stale(record: Any) -> bool:
    """Whether a record carries the stale mark (:data:`STALE_KEY`)."""
    return isinstance(record, dict) and bool(record.get(STALE_KEY))


def kept_record(record: dict, reads: bool) -> dict:
    """A record as a consensus recompute keeps it: unmarked while the batch
    peak's reading names what it was made for, marked stale otherwise.

    Every raw reader (``*_record_of``) leaves a stale record out unless asked
    for it (``stale=True``), so what it served before the mark it serves
    after: nothing. The recompute itself asks, so the mark survives every
    recompute until the reading comes back or the stage writes again.
    """
    if reads:
        if STALE_KEY in record:
            return {key: value for key, value in record.items() if key != STALE_KEY}
        return record
    if record.get(STALE_KEY):
        return record
    return {**record, STALE_KEY: True}


def went_stale(before: Any, after: dict) -> set[str]:
    """The provenance keys whose records a recompute marked stale: stale in
    ``after``, the provenance it computed, and not in ``before``, the one the
    anchor carried.
    """
    before = before if isinstance(before, dict) else {}
    return {
        key
        for key, record in after.items()
        if is_stale(record) and not is_stale(before.get(key))
    }


#: The anchor's provenance key the batch's series detection
#: (``batch_series.py``) writes its record under: the formula a homologous
#: series proposed for the anchor, the unit, the assigned anchor its chain
#: starts at, and ``has_anchor``. The same key a per-sample row carries it
#: under (``tiering.SERIES``).
SERIES_KEY = "series"


def series_record_of(anchor: Any, *, stale: bool = False) -> Optional[dict]:
    """The series record an anchor carries under ``provenance.series``, or None.

    A record names a formula; anything else under that key is not one.
    """
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    record = provenance.get(SERIES_KEY)
    if isinstance(record, dict) and record.get("formula"):
        return record if stale or not is_stale(record) else None
    return None


def standing_series_record(anchor: Any) -> Optional[dict]:
    """The series record an anchor carries, where it names the anchor's
    consensus formula; None otherwise.

    The consensus keeps a record only while it names the record's formula
    (:func:`compute_consensus`). While a detection measures its proposals,
    though, an anchor it has not measured yet carries this run's record beside
    the reading it held before. What a reader serves - the ledger, a run's
    snapshot, a sample's run - is this, so a series never vouches for a
    formula it did not propose. The consensus itself is computed from the raw
    record (:func:`series_record_of`), which it keeps or takes off.
    """
    record = series_record_of(anchor)
    if record is None or record["formula"] != _member(anchor, "consensus_formula"):
        return None
    return record


#: The anchor's provenance key the batch's co-variation reading
#: (``batch_coherence.py``) writes its record under: how the trace of the
#: anchor's reading follows the traces of the same neutral through the
#: mode's other channels, the partner that reads strongest first.
CO_VARIATION_KEY = "co_variation"


def co_variation_record_of(anchor: Any, *, stale: bool = False) -> Optional[dict]:
    """The co-variation record an anchor carries under
    ``provenance.co_variation``, or None.

    A record names a formula; anything else under that key is not one.
    """
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    record = provenance.get(CO_VARIATION_KEY)
    if isinstance(record, dict) and record.get("formula"):
        return record if stale or not is_stale(record) else None
    return None


def _reads(record: dict, formula: Any, mechanism_id: Any) -> bool:
    """Whether a record was read for this formula through this mechanism."""
    return (
        bool(formula)
        and record.get("formula") == formula
        and record.get("ionization_mechanism_id") == mechanism_id
    )


def standing_co_variation_record(anchor: Any) -> Optional[dict]:
    """The co-variation record an anchor carries, where it was read for the
    anchor's consensus formula and mechanism; None otherwise.

    The consensus keeps a record only while it names that reading
    (:func:`compute_consensus`); what a reader serves - the ledger, a run's
    snapshot, a sample's row - is this, so a record never stands beside a
    reading it was not read for.
    """
    record = co_variation_record_of(anchor)
    if record is None or not _reads(
        record,
        _member(anchor, "consensus_formula"),
        _member(anchor, "ionization_mechanism_id"),
    ):
        return None
    return record


#: The anchor's provenance key the route fact (``route_facts.py``) is recorded
#: under, by the same reading as the co-variation record: each route pair
#: the anchor's reading sits on, its r beyond the run's common trend against
#: the run's own bar, the files its two route ions are committed in together,
#: and the exclusions that apply. A fact for the level; nothing reads it yet.
ROUTE_FACT_KEY = "route_fact"


def route_fact_record_of(anchor: Any, *, stale: bool = False) -> Optional[dict]:
    """The route-fact record an anchor carries under ``provenance.route_fact``,
    or None. A record names a formula; anything else under the key is not
    one."""
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    record = provenance.get(ROUTE_FACT_KEY)
    if isinstance(record, dict) and record.get("formula"):
        return record if stale or not is_stale(record) else None
    return None


def standing_route_fact_record(anchor: Any) -> Optional[dict]:
    """The route-fact record an anchor carries, where it was read for the
    anchor's consensus formula and mechanism; None otherwise."""
    record = route_fact_record_of(anchor)
    if record is None or not _reads(
        record,
        _member(anchor, "consensus_formula"),
        _member(anchor, "ionization_mechanism_id"),
    ):
        return None
    return record


def row_co_variation(row: dict, anchor: Any) -> Optional[dict]:
    """The co-variation record of the anchor a sample's row sits in, where the
    row reads what the record was read for; None otherwise.

    The record is the batch's reading of the anchor's formula through its
    mechanism (:func:`standing_co_variation_record`). A monoisotopic row that
    reads its peak so is that reading in one sample, and the inspector shows
    the batch's record beside it; a row that reads the peak another way, or
    an isotope line, is not what was read.

    :param row: The sample's row, with ``role``, ``assigned_formula`` and
        ``ionization_mechanism_id``.
    :param anchor: The anchor its peak sits in, or None.
    """
    if anchor is None or row.get("role") != ROLE_M0:
        return None
    record = standing_co_variation_record(anchor)
    if record is None or not _reads(
        record, row.get("assigned_formula"), row.get("ionization_mechanism_id")
    ):
        return None
    return record


def continuity_stale(anchor: Any) -> bool:
    """Whether an anchor's continuity grade is behind its ledger: the ratio
    pass (``continuity.py``) graded it at another prevalence, or for another
    formula or mechanism than its consensus names now.

    The pass runs after the folds and over the whole batch, so a sample folded
    since it ran, a curation or a re-fold that moved the consensus leaves the
    grade describing a ledger that is no longer there. It is served marked
    rather than dropped, as an anchor verdict about a claim the consensus has
    moved off is. A count against the paired samples would fire on every
    anchor: they are a subset of the present ones by construction.

    :param anchor: A ``BatchPeak`` row or a snapshot of one, with its
        ``continuity`` detail.
    :return: False where the anchor carries no detail.
    """
    detail = _member(anchor, "continuity")
    if not isinstance(detail, dict):
        return False
    return (
        detail.get("n_present_at_compute") != _member(anchor, "n_present")
        or detail.get("formula") != _member(anchor, "consensus_formula")
        or detail.get("ionization_mechanism_id")
        != _member(anchor, "ionization_mechanism_id")
    )


#: The warning a continuity detail carries when the batch had more pairs than
#: one pass grades and some of the anchor's own were left ungraded
#: (``continuity.py``).
CONTINUITY_PARTIAL = "partial"


def continuity_reading(anchor: Any) -> Optional[dict]:
    """The ratio-stability reading of an anchor, as the inspector serves it:
    the ``grade``, whether the pass left some of its pairs ungraded
    (``partial``), whether the ledger has moved past it since
    (``stale``, :func:`continuity_stale`), and the pass's ``detail``.

    The same columns the ledger serves as ``continuity_grade``,
    ``continuity`` and ``continuity_stale``. None where the pass never graded
    nor withdrew the anchor.

    :param anchor: A ``BatchPeak`` row or a snapshot of one, or None.
    """
    if anchor is None:
        return None
    grade = _member(anchor, "continuity_grade")
    detail = _member(anchor, "continuity")
    if not isinstance(detail, dict):
        detail = None
    if grade is None and detail is None:
        return None
    return {
        "grade": grade,
        "partial": CONTINUITY_PARTIAL in ((detail or {}).get("warnings") or []),
        "stale": continuity_stale(anchor),
        "detail": detail,
    }


#: The anchor's provenance key the batch's isotopologue stamping
#: (``batch_isotopologues.py``) writes a parent's record under: the diagnostic
#: isotopologues predicted for its formula, which of them a batch peak stands
#: at, and which of those were stamped.
DIAGNOSTIC_ISOTOPOLOGUES_KEY = "diagnostic_isotopologues"

#: The key it writes a stamped line's record under: the parent the line is an
#: isotopologue of, which one, the track's reading, and the samples it was
#: stamped in with where each stamp came from (``stamps``).
STAMPED_ISOTOPOLOGUE_OF_KEY = "stamped_isotopologue_of"

#: Where a stamped member's stamp came from: predicted by the batch's
#: stamping where the sample's own run did not read the line as the parent's,
#: or found there by the run's own isotope match (the peak picker's line, read
#: as the parent's isotopologue), which the stamping confirms.
STAMP_PREDICTED = "predicted"
STAMP_PICKER = "picker"


def diagnostic_isotopologues_record_of(
    anchor: Any, *, stale: bool = False
) -> Optional[dict]:
    """The diagnostic isotopologues record an anchor carries under
    ``provenance.diagnostic_isotopologues``, or None. A record names a formula;
    anything else under that key is not one."""
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    record = provenance.get(DIAGNOSTIC_ISOTOPOLOGUES_KEY)
    if isinstance(record, dict) and record.get("formula"):
        return record if stale or not is_stale(record) else None
    return None


def standing_diagnostic_isotopologues_record(anchor: Any) -> Optional[dict]:
    """The diagnostic isotopologues record an anchor carries, where it stands
    on the ion of the anchor's reading (:func:`stands_on_ion`); None otherwise.

    The consensus keeps the record only while it does
    (:func:`compute_consensus`), so a vote, a curation or a re-fold that moves
    the reading to another ion takes the record off, and with it the stamps
    on its lines (``batch_peaks_controller``).
    """
    record = diagnostic_isotopologues_record_of(anchor)
    if record is None or not stands_on_ion(record, anchor):
        return None
    return record


def stands_on_ion(record: dict, anchor: Any) -> bool:
    """Whether an isotope-line record - a parent's ``diagnostic_isotopologues``
    or ``merged_isotopologues`` - stands on an anchor's reading: the reading
    names a formula, and its ion is the one the record was read for, whatever
    neutral and mechanism name it (MAS-1144).

    The lines are predicted from the ion alone, at the parent's own m/z
    (``batch_isotopologues.plan_batch``), so two readings of one ion have the
    same lines; another ion has others, which the isotope lines' stage has
    not read.

    :param record: The record.
    :param anchor: The anchor, or its fresh :class:`Consensus`: anything
        with ``consensus_formula`` and ``consensus_ion_formula``.
    """
    ion_formula = _member(anchor, "consensus_ion_formula")
    return (
        bool(_member(anchor, "consensus_formula"))
        and bool(ion_formula)
        and record.get("ion_formula") == ion_formula
    )


def on_the_reading(record: Optional[dict], anchor: Any) -> Optional[dict]:
    """An isotope-line record renamed to the formula and mechanism of the
    reading it stands on (:func:`stands_on_ion`): a move to another reading of
    its ion leaves it naming the reading the anchor holds. A record that does
    not stand on it, or names it already, comes back as it is.
    """
    if not isinstance(record, dict) or not stands_on_ion(record, anchor):
        return record
    reading = {
        "formula": _member(anchor, "consensus_formula"),
        "ionization_mechanism_id": _member(anchor, "ionization_mechanism_id"),
    }
    if all(record.get(key) == value for key, value in reading.items()):
        return record
    return {**record, **reading}


def stamped_isotopologue_of_record(
    anchor: Any, *, stale: bool = False
) -> Optional[dict]:
    """The stamp record an anchor carries under
    ``provenance.stamped_isotopologue_of``, or None. A record names its parent;
    anything else under that key is not one.

    The record is about the line's height against its parent, not about what
    the line's own members read, so the line's consensus keeps it whatever it
    names; it comes off when the parent's reading moves.
    """
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    record = provenance.get(STAMPED_ISOTOPOLOGUE_OF_KEY)
    if isinstance(record, dict) and record.get("batch_peak_id"):
        return record if stale or not is_stale(record) else None
    return None


def stamped_isotopologue_of_summary(anchor: Any) -> Optional[dict]:
    """What the ledger serves of an anchor's stamp record: everything but the
    per-sample stamps, which the member rows carry (:func:`member_stamp`)."""
    record = stamped_isotopologue_of_record(anchor)
    if record is None:
        return None
    return {key: value for key, value in record.items() if key != "stamps"}


def owner_link(isotopologue_of: Any, stamp: Optional[dict]) -> Optional[str]:
    """The one owner link of an isotope line from its two sources: the
    members' own isotopologue link where they vote one, else the parent a
    standing stamp names (:func:`line_owner_of`)."""
    if isotopologue_of:
        return isotopologue_of
    if isinstance(stamp, dict) and stamp.get("batch_peak_id"):
        return stamp["batch_peak_id"]
    return None


def line_owner_of(anchor: Any) -> Optional[str]:
    """The batch peak an isotope line belongs to: one owner link per line,
    which the ledger folds the row under (``line_owner_id``), the ratio
    stability pairs it with (``continuity.root_parent_id``) and the continuity
    popover reads its pair through (MAS-865).

    The members' own isotopologue link where their vote names one - the
    run's envelope, the strip's rewrite, the search's claim - and else the
    parent the isotope-line stage's stamp names, while it stands. None for a
    batch peak no line link reaches.
    """
    return owner_link(
        _member(anchor, "isotopologue_of"), stamped_isotopologue_of_record(anchor)
    )


def member_stamp(anchor: Any, sample_item_id: Any) -> Optional[dict]:
    """The stamp an anchor's member in one sample carries, or None: the parent
    batch peak it is the isotopologue of, the isotope line, and the stamp's
    source (:data:`STAMP_PREDICTED` or :data:`STAMP_PICKER`)."""
    record = stamped_isotopologue_of_record(anchor)
    if record is None:
        return None
    stamps = record.get("stamps")
    source = stamps.get(sample_item_id) if isinstance(stamps, dict) else None
    if source is None:
        return None
    return {
        "batch_peak_id": record["batch_peak_id"],
        "label": record.get("label"),
        "stamp_source": source,
    }


def row_stamped_isotopologue_of(row: dict, anchor: Any) -> Optional[dict]:
    """The batch's stamp on the member a sample's row's peak is, for the
    inspector; None where the anchor carries no stamp in the row's sample.

    The stamp is about the peak, not about what the row reads it as: a row
    that assigned the peak a formula of its own is the case the inspector
    shows it for, so every role is served. It is the line's record without
    the other samples' stamps (:func:`stamped_isotopologue_of_summary`) and
    with this sample's ``stamp_source`` (:func:`member_stamp`).

    :param row: The sample's row, with ``sample_item_id``.
    :param anchor: The anchor its peak sits in, or None.
    """
    if anchor is None:
        return None
    stamp = member_stamp(anchor, row.get("sample_item_id"))
    if stamp is None:
        return None
    return {
        **stamped_isotopologue_of_summary(anchor),
        "stamp_source": stamp["stamp_source"],
    }


def row_diagnostic_isotopologues(row: dict, anchor: Any) -> Optional[dict]:
    """The diagnostic isotopologues record of the anchor a sample's row sits
    in, for the inspector: on a monoisotopic row that reads a formula as the
    ion the record was predicted for (:func:`stands_on_ion`); None otherwise.

    :param row: The sample's row, with ``role``, ``assigned_formula`` and
        ``ion_formula``.
    :param anchor: The anchor its peak sits in, or None.
    """
    if anchor is None or row.get("role") != ROLE_M0:
        return None
    record = standing_diagnostic_isotopologues_record(anchor)
    reading = {
        "consensus_formula": row.get("assigned_formula"),
        "consensus_ion_formula": row.get("ion_formula"),
    }
    if record is None or not stands_on_ion(record, reading):
        return None
    return record


def stamped_lines(record: Optional[dict]) -> set[str]:
    """The batch peaks a parent's diagnostic isotopologues record stamped."""
    if not isinstance(record, dict):
        return set()
    return {
        entry["batch_peak_id"]
        for entry in record.get("predicted") or []
        if isinstance(entry, dict)
        and entry.get("stamped")
        and entry.get("batch_peak_id")
    }


#: The anchor's provenance key the batch's merged-isotopologue reading
#: (``batch_merged_isotopologues.py``) writes a stripped row's record under: the
#: parent whose isotope line the row is, which line, the share it read over
#: the batch, the reading the row carried before, and per sample what each
#: rewritten member read (``displaced_members``).
MERGED_ISOTOPOLOGUE_OF_KEY = "merged_isotopologue_of"

#: The key it writes the parent's record under: the reading the lines were
#: read against, and each line the parent took from the ledger's rows.
MERGED_ISOTOPOLOGUES_KEY = "merged_isotopologues"


def merged_isotopologue_of_record(
    anchor: Any, *, stale: bool = False
) -> Optional[dict]:
    """The stripped row's record an anchor carries under
    ``provenance.merged_isotopologue_of``, or None. A record names its parent;
    anything else under that key is not one."""
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    record = provenance.get(MERGED_ISOTOPOLOGUE_OF_KEY)
    if isinstance(record, dict) and record.get("batch_peak_id"):
        return record if stale or not is_stale(record) else None
    return None


def merged_isotopologue_of_reads(record: dict, isotopologue_of: Any) -> bool:
    """Whether a stripped row's record stands beside the anchor's family link:
    the members still read the row as that parent's line."""
    return bool(isotopologue_of) and record.get("batch_peak_id") == isotopologue_of


def standing_merged_isotopologue_of_record(anchor: Any) -> Optional[dict]:
    """The stripped row's record an anchor carries, where its members still
    read it as the parent's line; None otherwise.

    The strip rewrote the members, so the consensus names the parent by its
    members' own family link (:func:`resolve_isotopologue_of`). A vote, a
    curation or a re-fold that moves the members off it takes the record off
    (:func:`compute_consensus`).
    """
    record = merged_isotopologue_of_record(anchor)
    if record is None or not merged_isotopologue_of_reads(
        record, _member(anchor, "isotopologue_of")
    ):
        return None
    return record


def merged_isotopologue_of_summary(anchor: Any) -> Optional[dict]:
    """What the ledger serves of a stripped row's record: everything but what
    each member read before, which the strip's run snapshot keeps as the
    members' own state."""
    record = standing_merged_isotopologue_of_record(anchor)
    if record is None:
        return None
    return {key: value for key, value in record.items() if key != "displaced_members"}


def merged_isotopologues_record(anchor: Any, *, stale: bool = False) -> Optional[dict]:
    """The parent's record an anchor carries under
    ``provenance.merged_isotopologues``, or None. A record names a formula;
    anything else under that key is not one."""
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    record = provenance.get(MERGED_ISOTOPOLOGUES_KEY)
    if isinstance(record, dict) and record.get("formula"):
        return record if stale or not is_stale(record) else None
    return None


def standing_merged_isotopologues_record(anchor: Any) -> Optional[dict]:
    """The parent's record an anchor carries, where its lines were read
    against the ion of the anchor's reading (:func:`stands_on_ion`); None
    otherwise."""
    record = merged_isotopologues_record(anchor)
    if record is None or not stands_on_ion(record, anchor):
        return None
    return record


def stands_under_lines(anchor: Any) -> bool:
    """Whether an isotope-line record stands on an anchor's reading: the
    lines the stamping predicted for it (``diagnostic_isotopologues``), or the
    rows the strip took as its lines (``merged_isotopologues``).

    Both stand while the anchor reads the ion they were read against
    (:func:`stands_on_ion`), so the series moves no such reading to another
    ion: it would mark them stale, and the isotope lines' stage with them
    (``batch_series.py``, MAS-1091). Another reading of the same ion it may
    take, and the records follow it (MAS-1144). A row the strip read as a
    parent's line is an isotope line (:func:`is_isotope_line`).
    """
    return (
        standing_diagnostic_isotopologues_record(anchor) is not None
        or standing_merged_isotopologues_record(anchor) is not None
    )


def without_merged_lines(record: dict, released: set[str]) -> Optional[dict]:
    """The parent's record with the lines of the released rows taken off: a
    row whose own record came off is no longer this parent's line. None when
    no line is left, so the parent carries no record at all.

    :param record: The parent's record (:func:`merged_isotopologues_record`).
    :param released: The rows whose records came off.
    """
    lines = [
        entry
        for entry in record.get("lines") or []
        if not (isinstance(entry, dict) and entry.get("batch_peak_id") in released)
    ]
    if not lines:
        return None
    return {**record, "lines": lines, "n_lines": len(lines)}


#: The anchor's provenance key the batch's isotope checks (``batch_checks.py``)
#: write their facts under: the reading they were read for - its ion, formula
#: and mechanism - and each fact the batch states of it.
BATCH_CHECKS_KEY = "batch_checks"

#: The facts a batch checks record carries, each a typed reading of its own:
#: the halogen lock, the label twin and the neutral pair.
BATCH_CHECK_FACTS = ("halogen_lock", "label_twin", "neutral_pair")

#: The key a batch checks record keeps the batch's isotope vetoes and its 13C
#: carbon count under (``batch_vetoes``): facts nothing serves, which the
#: identification level reads (``batch_vetoes.standing_vetoes``).
VETOES_KEY = "vetoes"

#: Where a fact names another batch peak, the key it names it under: the
#: halogen lock its line, the label twin the twin, the neutral pair its partner.
CHECK_PARTNER_KEYS = {
    "halogen_lock": "batch_peak_id",
    "label_twin": "batch_peak_id",
    "neutral_pair": "partner_batch_peak_id",
}


def batch_checks_record_of(anchor: Any, *, stale: bool = False) -> Optional[dict]:
    """The batch checks record an anchor carries under
    ``provenance.batch_checks``, or None. A record names an ion; anything else
    under that key is not one."""
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    record = provenance.get(BATCH_CHECKS_KEY)
    if isinstance(record, dict) and record.get("ion_formula"):
        return record if stale or not is_stale(record) else None
    return None


def batch_checks_record_reads(
    record: dict, ion_formula: Any, formula: Any, mechanism_id: Any
) -> bool:
    """Whether a batch checks record was read for this ion, formula and
    mechanism. A reagent ion's reading names no formula, so the ion is what
    every record names."""
    return (
        bool(ion_formula)
        and record.get("ion_formula") == ion_formula
        and record.get("formula") == formula
        and record.get("ionization_mechanism_id") == mechanism_id
    )


def _record_run(record: Optional[dict]) -> Any:
    return record.get("batch_peak_run_id") if isinstance(record, dict) else None


def standing_batch_checks_record(anchor: Any) -> Optional[dict]:
    """The batch checks record an anchor carries, where it was read for the
    anchor's consensus reading, with only the facts whose sources still stand;
    None where none is left.

    The consensus keeps the record while it names that reading
    (:func:`compute_consensus`). A fact also reads a record of another batch
    run: a halogen lock the isotopologue stamping's (step 4.2c), a neutral pair
    the co-variation reading's (step 4.2). A later stamping or reading
    replaces those, and the fact read off the earlier one is not served
    beside it: a lock stands while the anchor's diagnostic isotopologues
    record is the one it read (``stamping_run_id``), a pair while its
    co-variation record is (``co_variation_run_id``). A label twin reads the
    members alone.
    """
    record = batch_checks_record_of(anchor)
    if record is None or not batch_checks_record_reads(
        record,
        _member(anchor, "consensus_ion_formula"),
        _member(anchor, "consensus_formula"),
        _member(anchor, "ionization_mechanism_id"),
    ):
        return None
    sources = {
        "halogen_lock": (
            "stamping_run_id",
            standing_diagnostic_isotopologues_record(anchor),
        ),
        "neutral_pair": ("co_variation_run_id", standing_co_variation_record(anchor)),
    }
    facts = {}
    for key in BATCH_CHECK_FACTS:
        fact = record.get(key)
        if not isinstance(fact, dict):
            continue
        if key in sources:
            field, source = sources[key]
            if source is None or _record_run(source) != fact.get(field):
                continue
        facts[key] = fact
    if not facts:
        return None
    return {
        **{
            key: value
            for key, value in record.items()
            if key not in BATCH_CHECK_FACTS and key != VETOES_KEY
        },
        **facts,
    }


def row_batch_checks(row: dict, anchor: Any) -> Optional[dict]:
    """The batch checks record of the anchor a sample's row sits in, where the
    row reads what the record was read for; None otherwise.

    A monoisotopic row through the record's formula, ion and mechanism is the
    anchor's reading in one sample, and so is a reagent row naming its ion;
    the inspector shows the batch's facts beside it. An isotope line, or a row
    that reads the peak another way, is not what was read.

    :param row: The sample's row, with ``role``, ``assigned_formula``,
        ``ion_formula`` and ``ionization_mechanism_id``.
    :param anchor: The anchor its peak sits in, or None.
    """
    if anchor is None or row.get("role") not in (ROLE_M0, ROLE_REAGENT):
        return None
    record = standing_batch_checks_record(anchor)
    if record is None:
        return None
    formula = row.get("assigned_formula") if row.get("role") == ROLE_M0 else None
    if not batch_checks_record_reads(
        record,
        row.get("ion_formula"),
        formula,
        row.get("ionization_mechanism_id"),
    ):
        return None
    return record


#: The anchor's provenance key the batch's identification level (step 5.8c,
#: ``batch_level.py``) writes its record under; it names the reading as a batch
#: checks record does, and stands as one does.
BATCH_LEVEL_KEY = "identification_level"

#: The anchor's provenance key the batch's calibrated window
#: (``calibrated_window.py``, recorded by the level stage) writes an anchor's
#: position under; it names the reading as a batch checks record does, and
#: stands as one does.
CALIBRATED_WINDOW_KEY = "calibrated_window"

#: The anchor's provenance key the TOF test set (``tof_facts.py``, recorded by
#: the level stage on a TOF batch with a fitted axis) writes an anchor's facts
#: under; it names the reading as a batch checks record does, and stands as
#: one does.
TOF_TEST_SET_KEY = "tof_test_set"


def tof_test_set_record_of(anchor: Any, *, stale: bool = False) -> Optional[dict]:
    """The record an anchor carries under ``provenance.tof_test_set``, or
    None; a stale one is left out unless asked for."""
    provenance = _member(anchor, "provenance")
    record = provenance.get(TOF_TEST_SET_KEY) if isinstance(provenance, dict) else None
    if isinstance(record, dict) and "pooled_mz" in record:
        return record if stale or not is_stale(record) else None
    return None


#: The provenance key the known-species decision
#: (``batch_known_species.py``) writes an anchor's record under: the species,
#: the batch's verdict on it and the evidence pooled for it, what the claim
#: wrote and what it kept, per sample what each rewritten member read before
#: (``displaced_members``), and the reading the anchor holds since (``reads``).
KNOWN_SPECIES_KEY = "known_species"

#: The parts of an anchor's reading a known-species record is read for.
_READING_KEYS = (
    ("role", "consensus_role"),
    ("formula", "consensus_formula"),
    ("ion_formula", "consensus_ion_formula"),
    ("ionization_mechanism_id", "ionization_mechanism_id"),
)


def known_species_record_of(anchor: Any, *, stale: bool = False) -> Optional[dict]:
    """The known-species record an anchor carries under
    ``provenance.known_species``, or None. A record names its verdict and the
    reading it was decided for; anything else under that key is not one."""
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    record = provenance.get(KNOWN_SPECIES_KEY)
    if (
        isinstance(record, dict)
        and record.get("verdict")
        and isinstance(record.get("reads"), dict)
    ):
        return record if stale or not is_stale(record) else None
    return None


def known_species_reads(record: dict, anchor: Any) -> bool:
    """Whether a known-species record stands beside an anchor's reading: its
    role, formula, ion and mechanism are the ones the decision left it with.

    :param record: The record (:func:`known_species_record_of`).
    :param anchor: The anchor, or its fresh :class:`Consensus`.
    """
    reads = record.get("reads") or {}
    return all(
        reads.get(key) == _member(anchor, column) for key, column in _READING_KEYS
    )


def reading_of(anchor: Any) -> dict:
    """An anchor's reading as a known-species record names it
    (:func:`known_species_reads`)."""
    return {key: _member(anchor, column) for key, column in _READING_KEYS}


def standing_known_species_record(anchor: Any) -> Optional[dict]:
    """The known-species record an anchor carries, where the anchor still
    reads what the decision left it reading; None otherwise.

    The decision claims the species in the anchor's members, so the consensus
    reads the species by its members' own vote. A new sample's vote, a
    curation or a re-fold that moves the reading takes the record off
    (:func:`compute_consensus`); a new decision replaces every record.
    """
    record = known_species_record_of(anchor)
    if record is None or not known_species_reads(record, anchor):
        return None
    return record


def known_species_summary(anchor: Any) -> Optional[dict]:
    """What the ledger serves of a known-species record: everything but what
    each member read before, which the decision's run snapshot keeps as the
    members' own state, and the samples whose own test held, which the next
    decision reads (the record's ``test_held`` counts them)."""
    record = standing_known_species_record(anchor)
    if record is None:
        return None
    return {
        key: value
        for key, value in record.items()
        if key not in _KNOWN_SPECIES_KEPT_BACK
    }


#: What a known-species record keeps for the decision alone: the ledger and a
#: run's snapshot serve the rest (:func:`known_species_summary`).
_KNOWN_SPECIES_KEPT_BACK = frozenset({"displaced_members", "own_test_samples"})


#: The provenance key the water-ladder pass (``batch_water_ladder.py``) writes
#: an anchor's record under, on a batch peak at a rung of a reagent ion's water
#: ladder that passed in an acquisition segment: the rung, its reading in each
#: segment, what the claim wrote and what it kept, per sample what each
#: rewritten member read before (``displaced_members``), the samples whose
#: member reads the rung on the ladder's word (``claimed_samples``), and the
#: reading the anchor holds since (``reads``).
WATER_LADDER_KEY = "water_ladder"


def water_ladder_record_of(anchor: Any, *, stale: bool = False) -> Optional[dict]:
    """The water-ladder record an anchor carries under
    ``provenance.water_ladder``, or None. A record names its rung and the
    reading it was written for; anything else under that key is not one."""
    provenance = _member(anchor, "provenance")
    if not isinstance(provenance, dict):
        return None
    record = provenance.get(WATER_LADDER_KEY)
    if (
        isinstance(record, dict)
        and isinstance(record.get("rung"), dict)
        and isinstance(record.get("reads"), dict)
    ):
        return record if stale or not is_stale(record) else None
    return None


def water_ladder_reads(record: dict, anchor: Any) -> bool:
    """Whether a water-ladder record stands beside an anchor's reading: its
    role, formula, ion and mechanism are the ones the pass left it with.

    :param record: The record (:func:`water_ladder_record_of`).
    :param anchor: The anchor, or its fresh :class:`Consensus`.
    """
    reads = record.get("reads") or {}
    return all(
        reads.get(key) == _member(anchor, column) for key, column in _READING_KEYS
    )


def standing_water_ladder_record(anchor: Any) -> Optional[dict]:
    """The water-ladder record an anchor carries, where the anchor still reads
    what the pass left it reading; None otherwise.

    The pass claims the rung in the anchor's members of the segments it passed
    in, so the consensus reads what their vote reads. A new sample's vote, a
    curation or a re-fold that moves the reading takes the record off
    (:func:`compute_consensus`); a new pass replaces every record.
    """
    record = water_ladder_record_of(anchor)
    if record is None or not water_ladder_reads(record, anchor):
        return None
    return record


def water_ladder_summary(anchor: Any) -> Optional[dict]:
    """What the ledger serves of a water-ladder record: everything but what
    each member read before, which the pass's run snapshot keeps as the
    members' own state, and the samples it claimed, which the next
    measurement and *Decide known species* read."""
    record = standing_water_ladder_record(anchor)
    if record is None:
        return None
    return {
        key: value
        for key, value in record.items()
        if key not in _WATER_LADDER_KEPT_BACK
    }


#: What a water-ladder record keeps for the passes alone: the ledger and a
#: run's snapshot serve the rest (:func:`water_ladder_summary`).
_WATER_LADDER_KEPT_BACK = frozenset({"displaced_members", "claimed_samples"})
