"""The absent-line rule: an absent line of a row's envelope caps it.

Split out of :mod:`tiering`, whose docstring says what the ``absent_line``
rule asks and why. Which lines are asked, and what they came to, are the line
facts (``line_facts``, ``peak_facts``), which the rule cites; how one line is
read is :mod:`line_reading`'s.
"""

from __future__ import annotations

from collections.abc import Callable

from mascope_backend.api.new.peak_assignments.line_facts import ask_lines, line_facts
from mascope_backend.api.new.peak_assignments.line_reading import (
    DETECT_DEFAULT,
    LineGate,
)
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.peak_facts import (
    ABSENT_LINE,
    UNREAD_LINE,
)
from mascope_backend.api.new.peak_assignments.tier_reasons import (
    REASON_ABSENT_LINE,
    REASON_UNREAD_LINE,
    cite,
)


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

    Cites the fact (``line_facts.line_facts``): it names the tallest absent
    line, with its predicted share and the share the gate asked lines from,
    and carries them beside the sentence.

    :param row: A committed monoisotopic row.
    :param record: What ``line_facts.expected_lines`` read for it, or None.
    :param detect_from: Where the gate's threshold came from
        (``line_reading.detect_threshold``).
    Where no asked line is absent and some could not be read, the reason is
    :data:`REASON_UNREAD_LINE`, which names them and caps nothing.

    :return: The reason, or None where every asked line is found.
    """
    facts = line_facts(row, record, detect_from=detect_from)
    if ABSENT_LINE in facts:
        return cite(REASON_ABSENT_LINE, facts[ABSENT_LINE], caps=True)
    if UNREAD_LINE in facts:
        return cite(REASON_UNREAD_LINE, facts[UNREAD_LINE], caps=False)
    return None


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

    Records what was asked and what it came to on the row
    (``line_facts.ask_lines``) and leaves its tier and its other reasons to
    the caller: the tiering pass for the rows a run commits, the curation path
    for a hand assignment.

    :param row: A committed monoisotopic row.
    :param spectrum: The sample's peaks.
    :param gate: What the run asks lines at.
    :param resolution: The file's resolving power as a function of m/z, or None.
    :param artifact_peak_ids: The peaks the artifact pre-pass claimed.
    :param owner_of: As ``line_facts.expected_lines`` takes it: the tiering
        pass's own rows only, never a rival or a hand assignment.
    :return: What ``line_facts.expected_lines`` read, and the reason
        (:func:`absent_line_reason`); each None where there is none.
    """
    expected = ask_lines(
        row,
        spectrum,
        gate,
        resolution=resolution,
        artifact_peak_ids=artifact_peak_ids,
        owner_of=owner_of,
    )
    return expected, absent_line_reason(row, expected, detect_from=gate.detect_from)
