"""Whether a ``p_correct`` is served, and off which curve it was read.

The engine computes a calibrated ``p_correct`` for each row it reads at a
confidence curve, and the run records that curve once
(``PeakAssignmentRun.confidence_calibration``). Every read that serves the
value - the ledger, the detail, an edit's response, the fold view, the batch
members and their CSV, and a verdict's snapshot of it in the verdict records,
the Verifications sheet and the deposit's copy of that sheet
(``verification.served_verdicts``) - asks :func:`serves_p_correct` first, so
one function decides it.

The decision of 2026-11-22 (``docs/dev/assignment_confidence.md``): a value
read off a provisional curve is not served. The fields stay where a client
reads them and carry None; the curve stays beside it, saying ``provisional``.

Imports nothing of the package, so any reader can ask it.
"""


def _carries_own_calibration(provenance: dict) -> bool:
    """Whether a row states its own confidence calibration.

    True for a row written before the curve moved to the run, or seeded that
    way. The engine wrote ``calibrated`` and ``calibration`` together, so either
    key alone is the whole answer: such a row speaks for itself and the run's
    record does not apply to it.

    One predicate rather than one per reader, so the detail read and the ledger
    read cannot resolve the same row differently - a response saying
    ``calibrated: false`` beside a provisional flag read off the run would be
    contradicting itself.
    """
    return "calibration" in provenance or "calibrated" in provenance


def _row_calibration(provenance: dict, run_calibration: dict | None) -> dict | None:
    """The confidence calibration a row's ``p_correct`` was read off.

    The row's own block when it carries one, else the run's - but only for a row
    that carries a ``p_correct`` at all. The run's curve says nothing about a
    row it did not calibrate: Stage B rows, unassigned placeholders and imported
    rows (whose ``p_correct`` is stripped at ingest) have none.

    :param provenance: The row's stored provenance.
    :param run_calibration: The run's ``confidence_calibration``, or None.
    :return: The curve that applies to this row, or None.
    """
    if _carries_own_calibration(provenance):
        return provenance.get("calibration")
    return run_calibration if "p_correct" in provenance else None


def serves_p_correct(calibration: dict | None) -> bool:
    """Whether a ``p_correct`` read off this curve is served.

    The one place every read asks (the ledger, the detail, the fold view, the
    batch members and their CSV, the verdict records): a value is served only off a curve that says
    it is not provisional. The engine still computes ``p_correct`` and the run
    still records its curve; a provisional curve's value is withheld because
    nobody can stand behind it as a probability yet (decision of 2026-11-22,
    ``docs/dev/assignment_confidence.md``). A curve that stops being
    provisional serves again with no reader changed.

    Fails closed: no curve, or one that does not say ``provisional: false``,
    serves nothing.

    :param calibration: The curve the value was read off (:func:`_row_calibration`
        for a run's row), or None.
    """
    return isinstance(calibration, dict) and calibration.get("provisional") is False


def served_p_correct(provenance: dict | None, run_calibration: dict | None):
    """A row's ``p_correct`` as a read serves it: the stored value where its
    curve (:func:`_row_calibration`) is served (:func:`serves_p_correct`),
    else None.

    :param provenance: The row's stored provenance.
    :param run_calibration: The run's ``confidence_calibration``, or None.
    """
    if not isinstance(provenance, dict):
        return None
    if not serves_p_correct(_row_calibration(provenance, run_calibration)):
        return None
    return provenance.get("p_correct")


__all__ = [
    "_carries_own_calibration",
    "_row_calibration",
    "served_p_correct",
    "serves_p_correct",
]
