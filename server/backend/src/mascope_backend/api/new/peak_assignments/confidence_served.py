"""Whether a ``p_correct`` is served, and off which curve it was read.

The engine computes a calibrated ``p_correct`` for each row it reads at a
confidence curve, and the run records that curve once
(``PeakAssignmentRun.confidence_calibration``). Every read that serves the
value - the ledger, the detail, an edit's response, the fold view, the batch
members and their CSV, and a verdict's snapshot of it in the verdict records,
the Verifications sheet and the deposit's copy of that sheet
(``verification.served_verdicts``) - asks :func:`serves_p_correct` first, so
one function decides it. A detail record's ``alternatives`` and
``provenance`` also hold earlier readings of the row - a hand edit's displaced
winner and the row it replaced, the row a batch claim rewrote, a batch peak's
displaced members - each with the ``p_correct`` it was read at, and a
corroboration ``boost`` read off the same curve: :func:`served_detail` serves
every one of them by the same test.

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


#: The key under which an imported row keeps the external engine's own record.
#: Its ``p_correct`` is that engine's number, not one read off Mascope's curve,
#: so it is served as stored.
EXTERNAL_RECORD_KEY = "engine_provenance"


def _served_value(value, run_calibration: dict | None):
    """A copy of ``value`` with every reading in it served, at any depth.

    A dict that carries a ``p_correct`` key serves it as
    :func:`served_p_correct` does: off its own ``calibration`` block where it
    states one, else off the run's curve. A ``corroboration`` block's ``boost``
    is the difference of two values read off the same curve
    (``engine._fold_adduct_corroboration``), so it is served only beside a
    ``p_correct`` that is. The external engine's record is not entered.
    """
    if isinstance(value, list):
        return [_served_value(item, run_calibration) for item in value]
    if not isinstance(value, dict):
        return value
    served = {
        key: item
        if key == EXTERNAL_RECORD_KEY
        else _served_value(item, run_calibration)
        for key, item in value.items()
    }
    serves = "p_correct" in value and serves_p_correct(
        _row_calibration(value, run_calibration)
    )
    if "p_correct" in value and not serves:
        served["p_correct"] = None
    corroboration = served.get("corroboration")
    if isinstance(corroboration, dict) and "boost" in corroboration and not serves:
        served["corroboration"] = {**corroboration, "boost": None}
    return served


def served_detail(record: dict, run_calibration: dict | None) -> dict:
    """A detail record's ``alternatives`` and ``provenance`` as a read serves
    them.

    Every ``p_correct`` inside them, the earlier readings a hand edit or a batch
    claim keeps on the row included, is served off its own curve or the run's
    (:func:`serves_p_correct`), and each corroboration ``boost`` only beside a
    served ``p_correct``. The stored row is not touched: an undo restores from
    it, value and all. The record is not mutated.

    :param record: The detail record, with the row's stored ``alternatives``
        and ``provenance``.
    :param run_calibration: The run's ``confidence_calibration``, or None for a
        row with no run (a batch-derived row): then no value read off the run's
        curve is served.
    :return: ``{"alternatives": ..., "provenance": ...}``, new containers.
    """
    return {
        "alternatives": _served_value(record.get("alternatives"), run_calibration),
        "provenance": _served_value(record.get("provenance"), run_calibration),
    }


__all__ = [
    "EXTERNAL_RECORD_KEY",
    "_carries_own_calibration",
    "_row_calibration",
    "served_detail",
    "served_p_correct",
    "serves_p_correct",
]
