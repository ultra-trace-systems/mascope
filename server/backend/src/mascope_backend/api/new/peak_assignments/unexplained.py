"""Why a peak has no formula: the negative record, a fact like the others.

Every unassigned row a pass writes carries one reason from a closed list under
``provenance`` :data:`UNEXPLAINED`, each telling apart a case a user would act
on differently:

* not searched, and why: :data:`SEARCH_OFF` (the pass ran no formula search:
  the run's search is off, as on an arriving sample, or no channel of the
  sample's polarity was open), :data:`BELOW_HEIGHT_LIMIT` (under the run's
  height limit, ``peak_intensity_threshold``), :data:`PAST_PEAK_LIMIT` (past
  its limit on the number of peaks, ``max_untargeted_peaks`` or the ceiling);
* searched: :data:`NO_FORMULA_IN_WINDOW` (no formula of the opened elements
  has an ion within the mass window), :data:`EVERY_CANDIDATE_REFUSED` (a test
  refused each one it found);
* :data:`READING_TAKEN_AWAY`: a reading stood on the peak and a later step of
  the pass took it away, named under ``rule`` (:data:`TAKEN_BY`);
* :data:`CLEARED_BY_HAND`: a person's edit of another row took its reading
  away (``row_archive.demote``).

On a bright peak whose every candidate was refused, the record also keeps the
closest refused candidates (``search_outcomes.refused_candidates``): the
formula, its mass error, its score and the test that refused it. They are
refused readings. They own no peak, take part in no vote and count nowhere as
a rival: nothing reads them but the record's readers. How bright a peak has to
be is :data:`REFUSED_KEPT_FROM_SNR`.

What was searched is not copied onto the rows: the elements opened and the
window are the run's resolved profile (``element_ranges``,
``mz_precision_ppm``, ``fitted_window``), the limits its config, and the
channels its summary of these records (:func:`summary`), beside how many rows
hold each reason.

It states no level: a level is about a formula, and here there is none. Of
the three parts in ``docs/dev/assignment_levels.md`` it is a fact, and imports
neither the level's modules nor the disposition's.
"""

from __future__ import annotations

from collections import Counter
from typing import Iterable, Mapping

import pandas as pd

from mascope_tools.composition.search_outcomes import (
    EVERY_CANDIDATE_REFUSED as SEARCH_EVERY_CANDIDATE_REFUSED,
)
from mascope_tools.composition.search_outcomes import (
    NO_FORMULA_IN_WINDOW as SEARCH_NO_FORMULA_IN_WINDOW,
)
from mascope_tools.composition.search_outcomes import REFUSED_KEPT


#: The provenance block an unassigned row's reason is recorded in, and the key
#: of the run's summary of them in its config.
UNEXPLAINED = "unexplained"

#: The reasons, a closed list.
SEARCH_OFF = "search_off"
BELOW_HEIGHT_LIMIT = "below_height_limit"
PAST_PEAK_LIMIT = "past_peak_limit"
NO_FORMULA_IN_WINDOW = SEARCH_NO_FORMULA_IN_WINDOW
EVERY_CANDIDATE_REFUSED = SEARCH_EVERY_CANDIDATE_REFUSED
READING_TAKEN_AWAY = "reading_taken_away"
CLEARED_BY_HAND = "cleared_by_hand"
REASONS = (
    SEARCH_OFF,
    BELOW_HEIGHT_LIMIT,
    PAST_PEAK_LIMIT,
    NO_FORMULA_IN_WINDOW,
    EVERY_CANDIDATE_REFUSED,
    READING_TAKEN_AWAY,
    CLEARED_BY_HAND,
)

#: Each reason's code, as a batch member keeps it
#: (``batch_peak_occurrence.unexplained``). Stored: never renumber one.
REASON_CODES = {
    SEARCH_OFF: 1,
    BELOW_HEIGHT_LIMIT: 2,
    PAST_PEAK_LIMIT: 3,
    NO_FORMULA_IN_WINDOW: 4,
    EVERY_CANDIDATE_REFUSED: 5,
    READING_TAKEN_AWAY: 6,
    CLEARED_BY_HAND: 7,
}
_REASON_OF_CODE = {code: reason for reason, code in REASON_CODES.items()}

#: The order a batch peak's reason is taken from its samples' in: the first
#: any sample holds, so a peak searched in one sample says what that search
#: found rather than that the others did not search it.
BATCH_ORDER = (
    EVERY_CANDIDATE_REFUSED,
    NO_FORMULA_IN_WINDOW,
    READING_TAKEN_AWAY,
    CLEARED_BY_HAND,
    PAST_PEAK_LIMIT,
    BELOW_HEIGHT_LIMIT,
    SEARCH_OFF,
)

#: Where a batch peak's record comes from, under its ``from``.
FROM_BATCH_SEARCH = "batch_search"
FROM_SAMPLES = "samples"

#: The steps that take a reading away, named under a record's ``rule``:
#:
#: * ``election``: the search or a list read the peak, and the reading did not
#:   survive the election of one reading per peak (its ion's monoisotopic line
#:   lost its own peak, or the reading lost this one to a neighbour's line);
#: * ``envelope_claim``: an isotope line of a reading whose monoisotopic line
#:   the judging read as an assigned neighbour's line, which the neighbour's
#:   envelope does not predict, so it belongs to nothing
#:   (``envelope_claims.EnvelopeClaim.released``);
#: * ``judging``: another change of the judging rounds.
TAKEN_BY_ELECTION = "election"
TAKEN_BY_ENVELOPE_CLAIM = "envelope_claim"
TAKEN_BY_JUDGING = "judging"
TAKEN_BY = (TAKEN_BY_ELECTION, TAKEN_BY_ENVELOPE_CLAIM, TAKEN_BY_JUDGING)

#: The signal-to-noise from which a peak whose every candidate was refused
#: keeps the closest of them. Peaky's unassigned record starts at 5 (the
#: hand-over's ``unassigned_record``). The plan owner chose that limit from
#: a measurement on the demo batches (MAS-1717).
REFUSED_KEPT_FROM_SNR = 5.0

#: The record's keys.
REASON = "reason"
RULE = "rule"
REFUSED = "refused"
REFUSED_CANDIDATES = "refused_candidates"


def record(reason: str, **detail) -> dict:
    """One row's record: its reason and what the reason names."""
    if reason not in REASONS:
        raise ValueError(f"not a reason a peak goes without a formula for: {reason}")
    return {REASON: reason, **{k: v for k, v in detail.items() if v is not None}}


def reason_of(row: Mapping) -> str | None:
    """The reason an unassigned row records, or None where it records none: a
    row with a formula, or one written before the record existed."""
    provenance = row.get("provenance")
    if not isinstance(provenance, Mapping):
        return None
    block = provenance.get(UNEXPLAINED)
    return block.get(REASON) if isinstance(block, Mapping) else None


def reason_code(row: Mapping) -> int | None:
    """The code of the reason a row records (:data:`REASON_CODES`), None
    where it records none."""
    return REASON_CODES.get(reason_of(row))


def reason_of_code(code: int | None) -> str | None:
    """The reason a member's code names, None for none or an unknown code."""
    return _REASON_OF_CODE.get(code)


def batch_record(members: Iterable[Mapping], searched: Mapping | None) -> dict | None:
    """A batch peak's record, where its consensus reads no formula, no role
    and no isotope line.

    From the batch search's own result where it searched the anchor and found
    nothing: the record its ``searched_empty`` record carries
    (``batch_search_records``). Otherwise from its samples: the first reason
    of :data:`BATCH_ORDER` a member holds. Either way with how many samples
    hold each reason, under ``samples``.

    :param members: The anchor's members, each with ``unexplained`` (the
        reason, :func:`reason_of_code`) where it records one.
    :param searched: The anchor's ``searched_empty`` record, or None.
    :return: The record, or None where neither says anything: members folded
        before the record existed, and no search.
    """
    held = Counter(member.get(UNEXPLAINED) for member in members)
    samples = {reason: held[reason] for reason in REASONS if held[reason]} or None
    own = (searched or {}).get(UNEXPLAINED)
    if isinstance(own, Mapping) and own.get(REASON) in REASONS:
        return {**own, "from": FROM_BATCH_SEARCH, "samples": samples}
    if samples is None:
        return None
    reason = next(reason for reason in BATCH_ORDER if reason in samples)
    return {REASON: reason, "from": FROM_SAMPLES, "samples": samples}


def is_bright(snr, limit: float = REFUSED_KEPT_FROM_SNR) -> bool:
    """Whether a peak's signal-to-noise reaches ``limit``; a peak whose file
    reads none is not bright."""
    try:
        value = float(snr)
    except (TypeError, ValueError):
        return False
    return value == value and value >= limit


def explain_peaks(
    peaks: pd.DataFrame,
    *,
    searched: bool,
    height_limit: float,
    eligible: frozenset[str] = frozenset(),
    outcomes: Mapping[str, dict] | None = None,
    taken: Mapping[str, str] | None = None,
    bright_snr: float | None = None,
) -> dict[str, dict]:
    """The record of each peak a pass leaves without a formula.

    Read in this order, the first that holds:

    1. a reading stood here and a step took it away (``taken``);
    2. the search ran on the peak and says what it found (``outcomes``);
    3. it was not searched: the pass ran no search, the peak is under the
       height limit, or it was above it and the peak limit left it out.

    :param peaks: The unexplained peaks: ``sample_peak_id`` and
        ``intensity``, and ``signal_to_noise`` where the file reads it.
    :param searched: Whether the pass ran a formula search.
    :param height_limit: The run's height limit (``peak_intensity_threshold``).
    :param eligible: The peaks the search could have taken: above the height
        limit and read by no earlier stage. One of them the search did not
        take was left out by the peak limit.
    :param outcomes: What the search recorded of each peak it searched and
        found no formula for, by peak: ``search_outcome``, and on a peak whose
        every candidate was refused ``refused`` (how many it found) and
        ``refused_candidates``.
    :param taken: The step that took each peak's reading away, by peak
        (:data:`TAKEN_BY`).
    :param bright_snr: From which signal-to-noise the refused candidates are
        kept; None reads :data:`REFUSED_KEPT_FROM_SNR`.
    :return: The record by peak id, one for every peak in ``peaks``.
    """
    bright_snr = REFUSED_KEPT_FROM_SNR if bright_snr is None else bright_snr
    outcomes = outcomes or {}
    taken = taken or {}
    snrs = (
        peaks["signal_to_noise"]
        if "signal_to_noise" in peaks
        else pd.Series(None, index=peaks.index, dtype=object)
    )
    records: dict[str, dict] = {}
    for peak_id, intensity, snr in zip(
        peaks["sample_peak_id"].astype(str), peaks["intensity"], snrs, strict=True
    ):
        rule = taken.get(peak_id)
        if rule is not None:
            records[peak_id] = record(READING_TAKEN_AWAY, rule=rule)
            continue
        outcome = outcomes.get(peak_id) or {}
        found = outcome.get("search_outcome")
        if searched and found == NO_FORMULA_IN_WINDOW:
            records[peak_id] = record(NO_FORMULA_IN_WINDOW)
            continue
        if searched and found == EVERY_CANDIDATE_REFUSED:
            records[peak_id] = record(
                EVERY_CANDIDATE_REFUSED,
                refused=outcome.get(REFUSED),
                refused_candidates=(
                    list(outcome.get(REFUSED_CANDIDATES) or [])[:REFUSED_KEPT] or None
                )
                if is_bright(snr, bright_snr)
                else None,
            )
            continue
        if not searched:
            records[peak_id] = record(SEARCH_OFF)
        elif not (float(intensity) > 0 and float(intensity) >= height_limit):
            records[peak_id] = record(BELOW_HEIGHT_LIMIT)
        elif peak_id in eligible:
            records[peak_id] = record(PAST_PEAK_LIMIT)
        else:
            # Above the limit and owned by an earlier stage, whose reading
            # the ledger does not keep: taken, by a step ``taken`` missed.
            records[peak_id] = record(READING_TAKEN_AWAY)
    return records


#: The columns a ledger row serves of its record, beside its formula columns
#: and never in them: the reason, the step that took a reading away, how many
#: formulas the search refused, and the closest of them as recorded.
LEDGER_COLUMNS = (
    "unexplained",
    "unexplained_rule",
    "unexplained_refused",
    "refused_candidates",
)


def stored_record(block) -> dict | None:
    """A stored record as its readers take it, or None where it is not one:
    no block, or one whose reason is not on the closed list."""
    if not isinstance(block, Mapping) or block.get(REASON) not in REASONS:
        return None
    return dict(block)


def ledger_columns(provenance) -> dict:
    """What a ledger row serves of its record (:data:`LEDGER_COLUMNS`), each
    None where the row records none: a row with a formula, a source's or the
    detector's row, or one written before the record existed.

    ``refused_candidates`` is the list the record keeps, each candidate with
    its ``formula``, ``ion``, ``mechanism``, ``mz_error_ppm``, ``score`` and
    ``refused_by``: refused readings, never a formula of the row.
    """
    block = stored_record(
        provenance.get(UNEXPLAINED) if isinstance(provenance, Mapping) else None
    )
    if block is None:
        return dict.fromkeys(LEDGER_COLUMNS)
    candidates = block.get(REFUSED_CANDIDATES)
    kept = (
        [dict(entry) for entry in candidates if isinstance(entry, Mapping)]
        if isinstance(candidates, list)
        else []
    )
    return {
        "unexplained": block[REASON],
        "unexplained_rule": block.get(RULE),
        "unexplained_refused": block.get(REFUSED),
        "refused_candidates": kept or None,
    }


def refused_text(candidates) -> str | None:
    """The refused candidates as one flat cell, the closest first: each its
    formula, its mass error and the test that refused it, ``|`` between them
    (``C5H10O2 +1.20 ppm senior | C6H4O -2.31 ppm required_lines``). None
    where there are none. For a flat row, whose cells hold no lists."""
    parts = []
    for entry in candidates or []:
        if not isinstance(entry, Mapping) or not entry.get("formula"):
            continue
        error = entry.get("mz_error_ppm")
        parts.append(
            " ".join(
                str(part)
                for part in (
                    entry["formula"],
                    None if error is None else f"{float(error):+.2f} ppm",
                    entry.get("refused_by"),
                )
                if part is not None
            )
        )
    return " | ".join(parts) or None


def summary(
    records: Iterable[dict],
    *,
    bright_snr: float,
    channels: Iterable[str] | None = None,
) -> dict:
    """What a run records of its unexplained rows: how many hold each reason,
    how many keep refused candidates and from which signal-to-noise, and the
    channels its search went through, None where it ran none. The elements
    and the window it searched are its resolved profile's."""
    records = list(records)
    reasons = Counter(entry[REASON] for entry in records)
    return {
        "reasons": {reason: reasons[reason] for reason in REASONS if reasons[reason]},
        "with_refused_candidates": sum(
            1 for entry in records if entry.get(REFUSED_CANDIDATES)
        ),
        "refused_kept_from_snr": bright_snr,
        "refused_kept": REFUSED_KEPT,
        "channels": None if channels is None else sorted(channels),
    }


__all__ = [
    "BATCH_ORDER",
    "BELOW_HEIGHT_LIMIT",
    "CLEARED_BY_HAND",
    "EVERY_CANDIDATE_REFUSED",
    "FROM_BATCH_SEARCH",
    "FROM_SAMPLES",
    "LEDGER_COLUMNS",
    "NO_FORMULA_IN_WINDOW",
    "PAST_PEAK_LIMIT",
    "READING_TAKEN_AWAY",
    "REASON",
    "REASONS",
    "REASON_CODES",
    "REFUSED",
    "REFUSED_CANDIDATES",
    "REFUSED_KEPT_FROM_SNR",
    "RULE",
    "SEARCH_OFF",
    "TAKEN_BY",
    "TAKEN_BY_ELECTION",
    "TAKEN_BY_ENVELOPE_CLAIM",
    "TAKEN_BY_JUDGING",
    "UNEXPLAINED",
    "batch_record",
    "explain_peaks",
    "is_bright",
    "ledger_columns",
    "reason_code",
    "reason_of",
    "reason_of_code",
    "record",
    "refused_text",
    "stored_record",
    "summary",
]
