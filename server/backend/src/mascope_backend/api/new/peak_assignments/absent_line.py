"""The absent-line rule: the lines a row's envelope should show, asked.

Split out of :mod:`tiering`, whose docstring says what the ``absent_line``
rule asks and why. Which lines are asked is here (:func:`expected_lines`,
:func:`ask_absent_line`); how one line is read is :mod:`line_reading`'s,
which this module reads and leaves as it is.
"""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np

from mascope_backend.api.new.peak_assignments.envelope_rules import predicted_envelope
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
from mascope_backend.api.new.peak_assignments.row_evidence import (
    provenance_of as _provenance,
)
from mascope_backend.api.new.peak_assignments.tier_reasons import (
    PREDICTED_ENVELOPE,
    REASON_ABSENT_LINE,
    REASON_UNREAD_LINE,
    _count_word,
    _percent,
    _reason,
)
from mascope_tools.composition.heuristic_filter import element_counts
from mascope_tools.composition.line_model import line_detectable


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
        ``state`` (``line_reading.read_line``); None where the ion predicts no
        line or the spectrum does not hold the row's own peak.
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
    under_floor = 0
    for index in range(1, len(mzs)):
        share, line_mz = float(shares[index]), float(mzs[index])
        expected = None if snr is None else share * snr
        detectable = line_detectable(
            share,
            snr,
            detect_snr=gate.detect_snr,
            rel_detect_no_snr=gate.rel_detect_no_snr,
        )
        if index != m2 and not detectable:
            continue
        if not (index == m2 and tof_m2) and under_list_floor(
            spectrum, gate, line_mz, share * own_intensity, own_peak
        ):
            under_floor += 1
            continue
        entry: dict = {
            "line": str(labels[index]),
            "predicted_mz": round(line_mz, 6),
            "predicted_share": round(share, 6),
        }
        if expected is not None:
            entry["expected_snr"] = round(expected, 2)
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
    return {
        "snr": None if snr is None else round(snr, 2),
        "detect_snr": None if snr is None else gate.detect_snr,
        "asks_share": round(
            gate.rel_detect_no_snr if snr is None else gate.detect_snr / snr, 6
        ),
        "under_list_floor": under_floor,
        "lines": asked,
    }


def absent_line_reason(
    row: dict, record: dict | None, *, detect_from: str = DETECT_DEFAULT
) -> dict | None:
    """A line the spectrum should have shown is not there (step 3.4e).

    Asked of every committed monoisotopic row, whoever named its formula: the
    statement is about the spectrum. No second channel and no list lifts it:
    a second channel says the neutral is in the sample, and cannot put a
    bromine line into a spectrum that lacks one. A line the window holds no
    peak of is absent; one only an artifact's peak sits on, or one beyond the
    m/z the spectrum measured, is untestable and takes nothing.

    Names the tallest absent line, with its predicted share and the share the
    gate asked lines from, and carries them beside the sentence.

    :param row: A committed monoisotopic row.
    :param record: What :func:`expected_lines` read for it, or None.
    :param detect_from: Where the gate's threshold came from
        (``line_reading.detect_threshold``).
    Where no asked line is absent and some could not be read, the reason is
    :data:`REASON_UNREAD_LINE`, which names them and caps nothing.

    :return: The reason, or None where every asked line is found.
    """
    asked = (record or {}).get("lines") or []
    absent = [line for line in asked if line.get("state") == LINE_ABSENT]
    if not absent:
        unread = [line for line in asked if line.get("state") == LINE_UNTESTABLE]
        if not unread:
            return None
        unread.sort(key=lambda line: -float(line["predicted_share"]))
        more = f"; and {len(unread) - 3} more" if len(unread) > 3 else ""
        return {
            **_reason(
                REASON_UNREAD_LINE,
                "; ".join(unread_line_detail(line) for line in unread[:3]) + more,
                caps=False,
            ),
            "lines": [line["line"] for line in unread],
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
        **_reason(REASON_ABSENT_LINE, detail, caps=True),
        "line": lead["line"],
        "line_mz": lead["predicted_mz"],
        "predicted_share": lead["predicted_share"],
        "asks_share": record["asks_share"],
        "absent": len(absent),
    }


def ask_absent_line(
    row: dict,
    spectrum: SpectrumLines,
    gate: LineGate,
    *,
    resolution: Callable[[float], float] | None = None,
    artifact_peak_ids: frozenset[str] = frozenset(),
    owner_of: Callable[[str], dict | None] | None = None,
) -> tuple[dict | None, dict | None]:
    """Ask one monoisotopic row whether the spectrum holds its expected lines.

    Records what was asked on the row (:data:`PREDICTED_ENVELOPE`) and leaves
    its tier and its other reasons to the caller: the tiering pass for the
    rows a run commits, the curation path for a hand assignment.

    :param row: A committed monoisotopic row.
    :param spectrum: The sample's peaks.
    :param gate: What the run asks lines at.
    :param resolution: The file's resolving power as a function of m/z, or None.
    :param artifact_peak_ids: The peaks the artifact pre-pass claimed.
    :param owner_of: As :func:`expected_lines` takes it: the tiering pass's
        own rows only, never a rival or a hand assignment.
    :return: What :func:`expected_lines` read, and the reason
        (:func:`absent_line_reason`); each None where there is none.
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
        _provenance(row)[PREDICTED_ENVELOPE] = expected
    return expected, absent_line_reason(row, expected, detect_from=gate.detect_from)
