"""Unit tests for the fine structure memo (MAS-1915).

Inside an open memo each ion's fine structure is predicted once at the same
charge, threshold and, for a labelled ion, purity, and every later asker gets
that prediction, read-only and bit for bit what it is without a memo; outside
one nothing is kept. ``predict_isotopes`` asks through it. See
``fine_structure_memo.py``.
"""

import asyncio

import numpy as np
import pytest

from mascope_tools.composition import fine_structure_memo, line_model
from mascope_tools.composition.config import ENVELOPE_ABUNDANCE_FLOOR
from mascope_tools.composition.custom_elements import label_purity, labelled_purity
from mascope_tools.composition.fine_structure_memo import FineStructureMemo, open_memo
from mascope_tools.composition.line_model import (
    predict_isotopes,
    predict_resolved_isotopes,
)


ION = "C10H17O3"
LABELLED = "C9H16O7^N"
DEEP = 1e-5


@pytest.fixture
def predictions(monkeypatch):
    """What the line model predicted, rather than read from a memo."""
    calls: list[tuple] = []
    predict = line_model._fine_structure.__wrapped__

    def counting(*asked):
        calls.append(asked)
        return predict(*asked)

    monkeypatch.setattr(
        line_model, "_fine_structure", fine_structure_memo.memoised(counting)
    )
    return calls


@pytest.mark.parametrize("threshold", [None, DEEP])
@pytest.mark.parametrize("purity", [None, 0.9])
@pytest.mark.parametrize(
    "ion, charge", [(ION, 1), ("C2H4Br2", -1), ("C20H32O6", 2), (LABELLED, -1)]
)
def test_the_memos_answer_is_the_prediction(ion, charge, purity, threshold):
    plain = predict_isotopes(ion, charge, purity, threshold)
    with open_memo():
        first = predict_isotopes(ion, charge, purity, threshold)
        again = predict_isotopes(ion, charge, purity, threshold)
    for answer in (first, again):
        for array, expected in zip(answer[:2], plain[:2]):
            assert array.dtype == expected.dtype
            assert array.tobytes() == expected.tobytes()
        assert list(answer[2]) == list(plain[2])


def test_an_ion_is_predicted_once(predictions):
    with open_memo() as memo:
        first = predict_isotopes(ION, 1)
        assert predict_isotopes(ION, 1) is first
    assert len(predictions) == len(memo.structures) == 1


def test_a_default_and_the_value_it_stands_for_are_one_question(predictions):
    with open_memo():
        predict_isotopes(LABELLED, -1)
        predict_isotopes(
            LABELLED, -1, label_purity("^N"), threshold=ENVELOPE_ABUNDANCE_FLOOR
        )
    assert len(predictions) == 1


@pytest.mark.parametrize(
    "other",
    [("C10H17O4", 1, None, DEEP), (ION, -1, None, DEEP), (ION, 1, None, 1e-3)],
    ids=["formula", "charge", "threshold"],
)
def test_another_question_is_predicted(predictions, other):
    with open_memo():
        kept = predict_isotopes(ION, 1, None, DEEP)
        predict_isotopes(*other)
        assert predict_isotopes(ION, 1, None, DEEP) is kept
    assert len(predictions) == 2


def test_a_labelled_ion_is_predicted_at_each_purity(predictions):
    """The purity passed, or the one in effect where none is."""
    with open_memo():
        default = predict_isotopes(LABELLED, -1, None, DEEP)
        passed = predict_isotopes(LABELLED, -1, 0.9, DEEP)
        with labelled_purity(0.9):
            in_effect = predict_isotopes(LABELLED, -1, None, DEEP)
        with labelled_purity(0.8):
            another = predict_isotopes(LABELLED, -1, None, DEEP)
        assert predict_isotopes(LABELLED, -1, None, DEEP) is default
    assert in_effect is passed
    assert len(predictions) == 3
    lightest = [answer[1][np.argmin(answer[0])] for answer in (default, passed)]
    assert lightest[0] < lightest[1] < another[1][np.argmin(another[0])]


def test_an_unlabelled_ion_reads_no_purity(predictions):
    with open_memo():
        kept = predict_isotopes(ION, 1)
        assert predict_isotopes(ION, 1, 0.9) is kept
        with labelled_purity(0.8):
            assert predict_isotopes(ION, 1) is kept
    assert len(predictions) == 1


@pytest.mark.parametrize("ion", [ION, LABELLED])
def test_no_asker_can_change_what_the_next_reads(ion):
    with open_memo():
        mzs, shares, labels = predict_isotopes(ion, 1)
        with pytest.raises(ValueError):
            mzs[0] = 0.0
        with pytest.raises(ValueError):
            shares[0] = 0.0
        assert isinstance(labels, tuple)


@pytest.mark.parametrize("ion", ["not an ion", "^Q"])
def test_a_failed_prediction_is_not_kept(predictions, ion):
    with open_memo() as memo:
        for _ in range(2):
            assert [len(part) for part in predict_isotopes(ion, 1)] == [0, 0, 0]
    assert len(predictions) == 2
    assert memo.structures == {}


def test_outside_a_memo_nothing_is_kept(predictions):
    with open_memo():
        predict_isotopes(ION, 1)
    mzs, shares, labels = predict_isotopes(ION, 1)
    assert mzs.flags.writeable and shares.flags.writeable
    assert isinstance(labels, list)
    with open_memo() as memo:
        assert memo.structures == {}
        predict_isotopes(ION, 1)
    assert len(predictions) == 3


def test_a_memo_handed_over_keeps_what_an_earlier_block_predicted(predictions):
    """A batch pass keeps its memo between its stages."""
    kept = FineStructureMemo()
    for _ in range(2):
        with open_memo(kept) as memo:
            assert memo is kept
            predict_isotopes(ION, 1)
    assert len(predictions) == 1


def test_a_block_inside_a_memo_reads_through_it(predictions):
    """A sample's run inside a batch pass shares the pass's memo, and leaves
    it open; a block handed another memo keeps to that one."""
    with open_memo() as outer:
        predict_isotopes(ION, 1)
        with open_memo() as inner:
            assert inner is outer
            predict_isotopes(ION, 1)
        assert len(predictions) == 1
        with open_memo(FineStructureMemo()):
            predict_isotopes(ION, 1)
        assert len(predictions) == 2
        predict_isotopes(ION, 1)
    assert len(predictions) == 2


def test_a_memo_closes_when_its_block_raises(predictions):
    with pytest.raises(RuntimeError), open_memo():
        raise RuntimeError
    predict_isotopes(ION, 1)
    predict_isotopes(ION, 1)
    assert len(predictions) == 2


def test_an_envelope_is_resolved_from_the_memos_lines(predictions):
    """The finder's and the rules' envelopes ask through it, at two files'
    resolving powers, and read what they read without one."""
    powers = (lambda mz: 5_000.0, lambda mz: 120_000.0)
    plain = [predict_resolved_isotopes(ION, 1, 0.01, power) for power in powers]
    predictions.clear()
    with open_memo():
        kept = [predict_resolved_isotopes(ION, 1, 0.01, power) for power in powers]
    assert len(predictions) == 1
    for answer, expected in zip(kept, plain):
        np.testing.assert_array_equal(answer[0], expected[0])
        np.testing.assert_array_equal(answer[1], expected[1])
        assert list(answer[2]) == list(expected[2])


@pytest.mark.asyncio
async def test_the_memo_reaches_a_worker_thread(predictions):
    """The assignment's stages run off the event loop (``asyncio.to_thread``)."""
    with open_memo():
        predict_isotopes(ION, 1)
        await asyncio.to_thread(predict_isotopes, ION, 1)
    assert len(predictions) == 1
