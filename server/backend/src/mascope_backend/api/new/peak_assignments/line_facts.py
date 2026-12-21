"""Which lines of a row's envelope the spectrum should show, and what it holds.

The line facts (:mod:`peak_facts`): a row's predicted envelope
(:func:`predicted_envelope`), the lines of it the detectability gate asks for
(:func:`expected_lines`), and what those came to, an absent line or lines that
could not be read, each in the sentence that says it (:func:`line_facts`).
How one line is read is :mod:`line_reading`'s. What the absent-line rule makes
of them is ``absent_line``'s, and ``tiering``'s docstring says what it asks and
why; the identification level reads the same facts, and asks a rival's lines
here too (``rival_tests``).
"""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np

from mascope_backend.api.new.peak_assignments import envelope_memo
from mascope_backend.api.new.peak_assignments.line_reading import (
    DETECT_DEFAULT,
    DETECT_FROM_CURVE,
    LINE_ABSENT,
    LINE_UNTESTABLE,
    LineGate,
    read_line,
    under_list_floor,
    unread_line_detail,
)
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.peak_facts import (
    ABSENT_LINE,
    PREDICTED_ENVELOPE,
    UNREAD_LINE,
    _count_word,
    _percent,
    provenance_of,
    record_fact,
)
from mascope_tools.composition.diagnostic_isotopologues import ion_charge
from mascope_tools.composition.heuristic_filter import element_counts
from mascope_tools.composition.line_model import (
    anchor_on_monoisotopic,
    line_detectable,
    predict_resolved_isotopes,
)


# The smallest share of the row's own line a line not asked is recorded at by
# name. The run predicts its pattern far deeper (to 1e-5 of it by default)
# than a spectrum shows, and most of a row's lines not asked lie under 0.1 %:
# the record counts those (``not_asked_left_out``) and does not list them, as
# the card lists none of them either (MAS-1368).
NOT_ASKED_SHARE_FLOOR = 1e-3


@envelope_memo.memoised
def predicted_envelope(
    ion_formula,
    abundance_floor: float,
    resolution: Callable[[float], float] | None = None,
) -> tuple[np.ndarray, np.ndarray, list[str]] | None:
    """An ion's predicted lines, its own first, with heights relative to it.

    A line is a peak the file can resolve, as the envelope match predicts one
    (``line_model.predict_resolved_isotopes``): what both rules that read
    this compare with a line is one measured peak. On a TOF the neighbour's
    peak one mass unit up holds its 13C, 15N, 2H and 17O lines, and read
    against the 13C line alone it sits over the line's share and off its mass:
    by 6% for C10H16NO3+, and for C2H9N4O2+, two carbons and four nitrogens,
    by over 70% and 20 ppm at a resolving power of 5000.

    :param ion_formula: The ion, its charge last (``C6H13O6+``,
        ``C6H14O6++``).
    :param abundance_floor: How deep to predict, relative to the ion's own line.
    :param resolution: The file's resolving power as a function of m/z, or None,
        which predicts one line per isotopologue.
    :return: The lines' m/z, relative heights and labels, or None for an ion
        with nothing beyond its own line, or none the predictor can read.
    """
    ion = str(ion_formula or "").strip()
    charge = ion_charge(ion)
    if charge is None or len(ion.rstrip("+-")) < 1:
        return None
    try:
        # Predicted at the ion's own charge, its sign once per charge: the
        # lines of a doubly charged ion sit half a unit apart.
        mzs, intensities, labels = predict_resolved_isotopes(
            ion.rstrip("+-"), charge, abundance_floor, resolution
        )
    except Exception:  # noqa: BLE001 - an unpredictable ion predicts nothing
        return None
    if mzs.size < 2:
        return None
    mzs, intensities, labels = anchor_on_monoisotopic(mzs, intensities, labels)
    base = float(intensities[0])
    if base <= 0:
        return None
    return mzs, intensities / base, labels


#: The halogens whose reading on a TOF must show the ion's own M+2 line, in
#: the order a reason names them, each with the word it is named by.
M2_HALOGENS = {"Br": "bromine", "Cl": "chlorine"}


def _halogens_of(ion: str) -> list[str]:
    """The halogens of :data:`M2_HALOGENS` an ion carries, in its order."""
    counts = element_counts(ion.rstrip("+-")) or {}
    return [element for element in M2_HALOGENS if counts.get(element)]


def _m2_line(mzs: np.ndarray, shares: np.ndarray) -> int | None:
    """The ion's own M+2 line: its tallest predicted line two mass units up."""
    base = float(mzs[0])
    best = None
    for index in range(1, len(mzs)):
        if round(float(mzs[index]) - base) == 2 and (
            best is None or shares[index] > shares[best]
        ):
            best = index
    return best


def _halogen_m2(
    ion: str, mzs: np.ndarray, shares: np.ndarray, gate: LineGate
) -> tuple[int | None, bool]:
    """The ion's own M+2 line its halogen asks whatever the gate says.

    On a TOF a bromine or chlorine ion's (``tof_m2``), past the S/N gate and
    the list's floor. Elsewhere a bromine ion's, its 81Br line at 97 % of its
    own, past the S/N gate but where the list could hold it (``bromine_m2``
    on a line the S/N gate alone would have left, where the gate asks so):
    it can be read wherever the row's own line is,
    and a gate set for faint lines would leave a bromide at that gate's S/N
    or under it with no line of its pattern asked.

    :return: The line's index, or None; and whether it is a TOF's.
    """
    halogens = _halogens_of(ion)
    if gate.tof and halogens:
        return _m2_line(mzs, shares), True
    if gate.bromine_m2 and "Br" in halogens:
        return _m2_line(mzs, shares), False
    return None, False


def _line_entry(
    label: str, line_mz: float, share: float, expected: float | None
) -> dict:
    """One line of a row's pattern as its record names it, asked or not.

    Its label, predicted m/z and share of the row's own line, and its expected
    signal-to-noise where the row's peak has one.
    """
    entry: dict = {
        "line": str(label),
        "predicted_mz": round(line_mz, 6),
        "predicted_share": round(share, 6),
    }
    if expected is not None:
        entry["expected_snr"] = round(expected, 2)
    return entry


def _envelope_record(
    snr: float | None,
    gate: LineGate,
    shares: np.ndarray,
    under_floor: int,
    asked: list[dict],
    not_asked: list[dict],
) -> dict:
    """A row's predicted-envelope record, as :func:`expected_lines` writes it.

    Beside the gate and the lines asked (``lines``), every other line of the
    pattern from :data:`NOT_ASKED_SHARE_FLOOR` of the row's own line up
    (``not_asked``): its label, predicted m/z and share and, where the row's
    peak has a signal-to-noise, its expected one, with no ``state``, as no peak
    is read for it; marked ``under_list_floor`` where the list's floor and not
    the gate left it. How many lines not asked are under that share and so not
    listed (``not_asked_left_out``); ``under_list_floor`` counts those the
    list's floor left all the same. And ``pattern_share_total``, the sum of
    every line's share of the row's own line, its own 1 and the lines left out
    included. The pattern is the one predicted to the run's envelope floor
    (``gate.abundance_floor``): a line under that floor is in no list, no count
    and not in the total.
    """
    listed = [
        line for line in not_asked if line["predicted_share"] >= NOT_ASKED_SHARE_FLOOR
    ]
    return {
        "snr": None if snr is None else round(snr, 2),
        "detect_snr": None if snr is None else gate.detect_snr,
        "asks_share": round(
            gate.rel_detect_no_snr if snr is None else gate.detect_snr / snr, 6
        ),
        "under_list_floor": under_floor,
        "lines": asked,
        "not_asked": listed,
        "not_asked_left_out": len(not_asked) - len(listed),
        "pattern_share_total": round(float(shares.sum()), 6),
    }


def expected_lines(
    row: dict,
    spectrum: SpectrumLines,
    gate: LineGate,
    *,
    resolution: Callable[[float], float] | None = None,
    artifact_peak_ids: frozenset[str] = frozenset(),
    owner_of: Callable[[str], dict | None] | None = None,
) -> dict | None:
    """The lines of a row's envelope the spectrum should show, and what it holds.

    The envelope is the one the claims read (:func:`predicted_envelope`), a line per
    peak the file resolves. A line is asked where the fit's detectability gate would
    charge its absence: its expected signal-to-noise, the row's peak's times its
    share, at or above the gate's ``detect_snr``, or, on a peak the file records no
    signal-to-noise for, a share of at least its ``rel_detect_no_snr``; and where
    the peak list could hold it, its predicted height at or above the list's floor
    near it (``line_reading.list_floor``), where the gate reads one. A halogen ion's
    own M+2 line is asked as :func:`_halogen_m2` says. Each asked line is read by
    ``line_reading.read_line``.

    :param row: A committed monoisotopic row.
    :param spectrum: The sample's peaks.
    :param gate: What the run asks lines at (:class:`LineGate`).
    :param resolution: The file's resolving power as a function of m/z, or None.
    :param artifact_peak_ids: The peaks the artifact pre-pass claimed.
    :param owner_of: Whose line a peak is, as ``line_reading.read_line`` takes it.
    :return: The record (:data:`PREDICTED_ENVELOPE`): the gate it asked at,
        the lines the list's floor left unasked (``under_list_floor``), and
        each line asked: its predicted m/z, share and signal-to-noise, and its
        ``state`` (``line_reading.read_line``); and the lines not asked, those
        under 0.1 % of the row's own line as a count, and the pattern's total
        (:func:`_envelope_record`). None where the ion
        predicts no line or the spectrum does not hold the row's own peak.
    """
    own_peak = str(row.get("sample_peak_id"))
    if not spectrum.holds(own_peak):
        return None
    ion = str(row.get("ion_formula") or "")
    envelope = predicted_envelope(ion, gate.abundance_floor, resolution)
    if envelope is None:
        return None
    mzs, shares, labels = envelope
    snr = spectrum.of(own_peak).snr
    if snr is not None and snr <= 0:
        snr = None
    m2, tof_m2 = _halogen_m2(ion, mzs, shares, gate)
    own_intensity = float(row.get("sample_peak_intensity") or 0.0)
    error = row.get("mz_error_ppm")
    finite = isinstance(error, (int, float)) and math.isfinite(float(error))
    shift_ppm = float(error) if finite else 0.0
    asked: list[dict] = []
    not_asked: list[dict] = []
    under_floor = 0
    for index in range(1, len(mzs)):
        share, line_mz = float(shares[index]), float(mzs[index])
        expected = None if snr is None else share * snr
        entry = _line_entry(labels[index], line_mz, share, expected)
        detectable = line_detectable(
            share,
            snr,
            detect_snr=gate.detect_snr,
            rel_detect_no_snr=gate.rel_detect_no_snr,
        )
        if index != m2 and not detectable:
            not_asked.append(entry)
            continue
        if not (index == m2 and tof_m2) and under_list_floor(
            spectrum, gate, line_mz, share * own_intensity, own_peak
        ):
            under_floor += 1
            not_asked.append({**entry, "under_list_floor": True})
            continue
        if index == m2 and (tof_m2 or not detectable):
            entry["tof_m2" if tof_m2 else "bromine_m2"] = True
        entry.update(
            read_line(
                spectrum,
                line_mz,
                share=share,
                shift_ppm=shift_ppm,
                tolerance_ppm=gate.mz_tolerance_ppm,
                own_peak=own_peak,
                own_intensity=own_intensity,
                artifact_peak_ids=artifact_peak_ids,
                width_window=gate.width_window,
                owner_of=owner_of,
            )
        )
        asked.append(entry)
    return _envelope_record(snr, gate, shares, under_floor, asked, not_asked)


def line_facts(
    row: dict, record: dict | None, *, detect_from: str = DETECT_DEFAULT
) -> dict[str, dict]:
    """What a row's asked lines came to, as the facts record keeps them.

    :data:`peak_facts.ABSENT_LINE` where a line the gate asked for is not in
    the spectrum: the tallest such line, with its predicted share and the share
    the gate asked lines from, and the sentence naming it and the others.
    Where none is absent, :data:`peak_facts.UNREAD_LINE` where lines could not
    be read: the sentence naming the three tallest, and every such line. A
    line the window holds no peak of is absent; one only an artifact's peak
    sits on, or one beyond the m/z the spectrum measured, could not be read.
    Every asked line's state stays in the row's predicted envelope
    (:data:`peak_facts.PREDICTED_ENVELOPE`). Neither fact says what it is
    worth: the absent-line rule caps on an absent line and names unread lines,
    and the level reads both.

    :param row: A committed monoisotopic row.
    :param record: What :func:`expected_lines` read for it, or None.
    :param detect_from: Where the gate's threshold came from
        (``line_reading.detect_threshold``).
    :return: Fact name -> its record; empty where every asked line is found.
    """
    asked = (record or {}).get("lines") or []
    absent = [line for line in asked if line.get("state") == LINE_ABSENT]
    if not absent:
        unread = [line for line in asked if line.get("state") == LINE_UNTESTABLE]
        if not unread:
            return {}
        unread.sort(key=lambda line: -float(line["predicted_share"]))
        more = f"; and {len(unread) - 3} more" if len(unread) > 3 else ""
        return {
            UNREAD_LINE: {
                "detail": "; ".join(unread_line_detail(line) for line in unread[:3])
                + more,
                "lines": [line["line"] for line in unread],
            }
        }
    absent.sort(key=lambda line: -float(line["predicted_share"]))
    lead = absent[0]
    share = float(lead["predicted_share"])
    asks = float(record["asks_share"])
    detail = (
        f"its {lead['line']} line, predicted at m/z {lead['predicted_mz']:.4f} at "
        f"{_percent(share)} of its own line, is not in the spectrum"
    )
    if lead.get("tof_m2"):
        halogens = " and ".join(
            M2_HALOGENS[element]
            for element in _halogens_of(str(row.get("ion_formula") or ""))
        )
        detail += f", and on a TOF a {halogens} reading must show its own M+2 line"
    elif lead.get("bromine_m2"):
        detail += (
            ", and a bromine reading must show its own 81Br line, predicted nearly "
            "as tall as its own, wherever the peak list could hold it"
        )
    elif record.get("snr") is None:
        detail += (
            ", where the file records no signal-to-noise for this peak and the gate "
            f"asks for every line from {_percent(asks)} of its own up"
        )
    else:
        source = (
            "the file's own detection curve"
            if detect_from == DETECT_FROM_CURVE
            else "the default"
        )
        detail += (
            f", where at this peak's signal-to-noise of {float(record['snr']):.0f} "
            f"the gate asks for every line from {_percent(asks)} of its own up (an "
            f"expected signal-to-noise of {float(record['detect_snr']):g}, {source})"
        )
    others = absent[1:]
    if others:
        named = ", ".join(str(line["line"]) for line in others[:3])
        more = ", ..." if len(others) > 3 else ""
        detail += (
            f"; nor {'is' if len(others) == 1 else 'are'} {_count_word(len(others))} "
            f"more of its lines the gate asks for ({named}{more})"
        )
    return {
        ABSENT_LINE: {
            "detail": detail,
            "line": lead["line"],
            "line_mz": lead["predicted_mz"],
            "predicted_share": lead["predicted_share"],
            "asks_share": record["asks_share"],
            "absent": len(absent),
        }
    }


def ask_lines(
    row: dict,
    spectrum: SpectrumLines,
    gate: LineGate,
    *,
    resolution: Callable[[float], float] | None = None,
    artifact_peak_ids: frozenset[str] = frozenset(),
    owner_of: Callable[[str], dict | None] | None = None,
) -> dict | None:
    """Ask one monoisotopic row whether the spectrum holds its expected lines,
    and record what it found.

    Records what was asked of each line (:data:`peak_facts.PREDICTED_ENVELOPE`)
    and what they came to (:func:`line_facts`) on the row, where an earlier
    ask's facts give way to this one's, and decides nothing: the tiering pass
    and the curation path read the absent-line rule off them
    (``absent_line.ask_absent_line``).

    :param row: A committed monoisotopic row.
    :param spectrum: The sample's peaks.
    :param gate: What the run asks lines at.
    :param resolution: The file's resolving power as a function of m/z, or None.
    :param artifact_peak_ids: The peaks the artifact pre-pass claimed.
    :param owner_of: As :func:`expected_lines` takes it: the tiering pass's
        own rows only, never a rival or a hand assignment.
    :return: What :func:`expected_lines` read, or None where it read nothing.
    """
    expected = expected_lines(
        row,
        spectrum,
        gate,
        resolution=resolution,
        artifact_peak_ids=artifact_peak_ids,
        owner_of=owner_of,
    )
    if expected is not None:
        provenance_of(row)[PREDICTED_ENVELOPE] = expected
    facts = line_facts(row, expected, detect_from=gate.detect_from)
    record_fact(row, ABSENT_LINE, facts.get(ABSENT_LINE))
    record_fact(row, UNREAD_LINE, facts.get(UNREAD_LINE))
    return expected


__all__ = [
    "M2_HALOGENS",
    "_halogens_of",
    "ask_lines",
    "expected_lines",
    "line_facts",
    "predicted_envelope",
]
