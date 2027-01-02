"""Each ion's fine structure, predicted once while a memo is open (MAS-1915).

An assignment asks for the same ion's fine structure again and again: the
finder for a candidate's envelope, the tiering rules for a committed row's,
the seeded measurement for a target ion's lines, and every sample of a batch
for the ions the samples before it asked for. The prediction
(``line_model.predict_isotopes``) reads the ion's formula and charge, the
abundance threshold and, for an ion with a labelled element, the purity that
element is read at. It reads no file and no sample, so inside an open memo each
ion is predicted once at those inputs and every later asker gets that
prediction. Its arrays are handed out read-only and its labels as a tuple, so
no asker changes what the next one reads.

The caller that opens a memo decides how long it lives: the assignment keeps
one for a batch pass, or for one sample's run, and drops it with the pass. It
has no size limit because it has an end. Outside a memo nothing is kept.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class FineStructureMemo:
    """The fine structures predicted so far, by formula, charge, purity (None
    for an ion with no labelled element) and threshold."""

    structures: dict[tuple, tuple] = field(default_factory=dict)


#: The memo open in this context, if any. Carried into worker threads
#: (``asyncio.to_thread`` copies the context) and the tasks a block starts.
_OPEN: ContextVar[FineStructureMemo | None] = ContextVar(
    "fine_structure_memo", default=None
)


@contextmanager
def open_memo(memo: FineStructureMemo | None = None) -> Iterator[FineStructureMemo]:
    """Predict each fine structure once inside the block.

    :param memo: The memo to keep them in. None reads through the one already
        open, so a sample's run inside a batch pass shares the pass's, and
        opens an empty one where there is none.
    :return: The open memo.
    """
    if memo is None:
        memo = _OPEN.get() or FineStructureMemo()
    token = _OPEN.set(memo)
    try:
        yield memo
    finally:
        _OPEN.reset(token)


def memoised(predict: Callable) -> Callable:
    """The line model's predictor asking the open memo first, if one is.

    Outside a memo it predicts as it always did. An empty answer is a formula
    the predictor could not read, and is not kept.

    :param predict: The predictor, its inputs resolved: the purity in effect
        for a labelled ion and None for any other, and the threshold.
    """

    @functools.wraps(predict)
    def remembered(
        ion_formula: str, ion_charge: int, purity: float | None, threshold: float
    ) -> tuple:
        memo = _OPEN.get()
        if memo is None:
            return predict(ion_formula, ion_charge, purity, threshold)
        key = (ion_formula, ion_charge, purity, threshold)
        kept = memo.structures.get(key)
        if kept is None:
            mzs, shares, labels = predict(ion_formula, ion_charge, purity, threshold)
            if not len(mzs):
                return mzs, shares, labels
            mzs.setflags(write=False)
            shares.setflags(write=False)
            kept = memo.structures[key] = (mzs, shares, tuple(labels))
        return kept

    return remembered


__all__ = ["FineStructureMemo", "memoised", "open_memo"]
