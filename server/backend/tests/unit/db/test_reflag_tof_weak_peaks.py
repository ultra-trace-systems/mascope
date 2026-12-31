"""
Unit tests for the run of ``reflag_tof_weak_peaks``: which files it reads,
which axis it takes, what it writes and records, and what a dry run leaves
alone.

Stores and props are stand-ins here; the flag a store gets is tested on
detected and calibrated stores in
``tests/unit/libraries/signal/test_reflag_tof_stores.py``.
"""

import asyncio

import numpy as np
import pytest

from mascope_backend.db.scripts import reflag_tof_weak_peaks as script


def _candidate(n, instrument="TOF A"):
    return {"sample_file_id": f"sf-{n}", "filename": f"f{n}", "instrument": instrument}


def _record(result="current", rule=None):
    return {
        script.RECORD_FIELD: {
            "rule": script.rule() if rule is None else rule,
            "result": result,
        }
    }


# --- which axis -------------------------------------------------------------------


class TestAxis:
    def test_a_share_at_the_bound_matches_rounded_up_to_a_whole_peak(self):
        assert script.axis_matches(script.AxisFit(judged=40, mismatched=1), 0.01)
        assert not script.axis_matches(script.AxisFit(judged=40, mismatched=2), 0.01)
        assert script.axis_matches(script.AxisFit(judged=1000, mismatched=10), 0.01)
        assert not script.axis_matches(script.AxisFit(judged=1000, mismatched=11), 0.01)

    def test_the_axis_that_matches_is_taken(self):
        chosen = script.choose_axis(
            {
                script.RECORDED: script.AxisFit(500, 1),
                script.CACHED: script.AxisFit(500, 60),
            }
        )

        assert chosen == script.RECORDED

    def test_of_two_that_match_the_better_one_is_taken(self):
        chosen = script.choose_axis(
            {
                script.RECORDED: script.AxisFit(500, 4),
                script.CACHED: script.AxisFit(500, 1),
            }
        )

        assert chosen == script.CACHED

    def test_a_tie_goes_to_the_recorded_axis(self):
        chosen = script.choose_axis(
            {
                script.RECORDED: script.AxisFit(500, 0),
                script.CACHED: script.AxisFit(500, 0),
            }
        )

        assert chosen == script.RECORDED

    @pytest.mark.parametrize(
        "recorded, cached, expected",
        [
            (25, 34, script.RECORDED),
            (34, 25, script.CACHED),
            (30, 60, script.RECORDED),
            (25, 28, script.RECORDED),
            (28, 25, script.CACHED),
            (25, 25, script.RECORDED),
        ],
    )
    def test_of_two_axes_the_better_one_is_taken_up_to_three_per_cent(
        self, recorded, cached, expected
    ):
        chosen = script.choose_axis(
            {
                script.RECORDED: script.AxisFit(1000, recorded),
                script.CACHED: script.AxisFit(1000, cached),
            }
        )

        assert chosen == expected

    def test_two_axes_both_past_three_per_cent_are_refused(self):
        chosen = script.choose_axis(
            {
                script.RECORDED: script.AxisFit(1000, 31),
                script.CACHED: script.AxisFit(1000, 40),
            }
        )

        assert isinstance(chosen, script.Refused)
        assert chosen.reason == "fitted on neither axis"

    def test_one_axis_is_held_to_one_per_cent(self):
        """It has no other axis to be compared with."""
        assert script.choose_axis({script.CACHED: script.AxisFit(1000, 10)}) == (
            script.CACHED
        )
        chosen = script.choose_axis({script.CACHED: script.AxisFit(1000, 20)})
        assert isinstance(chosen, script.Refused)
        assert chosen.reason == "not fitted on its cached axis"

    def test_two_axes_and_neither_matches_is_refused_with_the_shares(self):
        chosen = script.choose_axis(
            {
                script.RECORDED: script.AxisFit(500, 30),
                script.CACHED: script.AxisFit(500, 60),
            }
        )

        assert isinstance(chosen, script.Refused)
        assert chosen.reason == "fitted on neither axis"
        assert "30 of 500" in chosen.detail
        assert "60 of 500" in chosen.detail

    def test_two_axes_no_peak_can_judge_cannot_be_told_apart(self):
        chosen = script.choose_axis(
            {script.RECORDED: script.AxisFit(0, 0), script.CACHED: script.AxisFit(0, 0)}
        )

        assert isinstance(chosen, script.Refused)
        assert chosen.reason == "axis cannot be told"

    def test_the_one_axis_provenance_gives_is_checked(self):
        assert script.choose_axis({script.CACHED: script.AxisFit(500, 2)}) == (
            script.CACHED
        )
        chosen = script.choose_axis({script.CACHED: script.AxisFit(500, 60)})
        assert isinstance(chosen, script.Refused)
        assert chosen.reason == "not fitted on its cached axis"

    def test_the_one_axis_stands_where_no_peak_can_judge_it(self):
        """Its provenance gives it; the check has nothing to say."""
        assert script.choose_axis({script.CACHED: script.AxisFit(0, 0)}) == (
            script.CACHED
        )


# --- which files are read -------------------------------------------------------


class TestCurrent:
    def test_a_file_recorded_under_the_rule_is_current(self):
        assert script.is_current(_record())

    def test_a_file_recorded_under_another_rule_is_read_again(self):
        assert not script.is_current(_record(rule={**script.rule(), "version": 0}))

    def test_a_file_refused_before_two_axes_had_their_own_bound_is_read_again(self):
        """Without ``REFLAG_RETRY``: its record holds the rule it was
        refused under."""
        before = script.rule()
        del before["axis_mismatch_share_of_two"]

        assert not script.is_current(_record(script.REFUSED, rule=before))

    def test_a_file_never_read_is_not_current(self):
        assert not script.is_current({})

    @pytest.mark.parametrize("result", [script.UNREADABLE, script.REFUSED])
    def test_an_unreadable_or_refused_file_is_read_again_only_on_retry(self, result):
        props = _record(result)

        assert script.is_current(props)
        assert not script.is_current(props, retry=True)

    def test_a_changed_file_is_not_read_again_on_retry(self):
        assert script.is_current(_record(script.CHANGED), retry=True)


def _survey(props_of, left_out=lambda name: None, store=lambda name: True, n=5):
    candidates = [_candidate(i) for i in range(n)]
    return asyncio.run(script.survey(candidates, props_of, left_out, store))


def test_a_file_stored_as_zarr_alone_is_counted_apart_and_not_offered():
    kinds = {"f1": script.TOF_ZARR, "f3": "other"}

    pending, counts = _survey(lambda name: {}, left_out=kinds.get)

    assert [c["filename"] for c in pending] == ["f0", "f2", "f4"]
    assert counts[script.TOF_ZARR] == 1
    assert counts["other"] == 1
    assert counts["surveyed"] == 5


def test_files_read_already_and_files_with_no_store_are_left_out():
    props = {"f0": _record(), "f1": {}, "f2": None, "f3": {}, "f4": {}}

    pending, counts = _survey(props.get, store=lambda name: name != "f4")

    assert [c["filename"] for c in pending] == ["f1", "f3"]
    assert counts["current"] == 1
    assert counts["no_props"] == 1
    assert counts["no_store"] == 1


# --- what a run writes --------------------------------------------------------------


def _reflag(turned_weak=3, turned_kept=0, axis="recorded", stale=False):
    return script.Reflag(
        is_weak=np.zeros(10, dtype=bool),
        turned_weak=turned_weak,
        turned_kept=turned_kept,
        axis=axis,
        stale_signal_to_noise=stale,
        inputs={},
    )


class Recorder:
    """Stand-ins for every writer, in one log of what was done in order."""

    def __init__(self, stores, batches=None, samples=None, write_raises=None):
        self.stores = stores
        self.batches = batches or {}
        self.samples = samples or {}
        self.write_raises = write_raises or {}
        self.log = []

    async def read(self, candidate):
        found = self.stores[candidate["filename"]]
        if isinstance(found, Exception):
            raise found
        return found

    def write(self, filename, reflag):
        if filename in self.write_raises:
            raise self.write_raises[filename]
        self.log.append(("write", filename))

    def record(self, filename, result, refused=None):
        self.log.append(("record", filename, result, refused))

    async def samples_of(self, sample_file_id):
        return (
            self.samples.get(sample_file_id, []),
            self.batches.get(sample_file_id, []),
        )

    async def queue(self, batch_ids):
        self.log.append(("rematch", tuple(batch_ids)))

    async def remove(self, sample_item_ids):
        self.log.append(("remove", tuple(sample_item_ids)))

    def run(self, pending, dry_run=False):
        if dry_run:
            return asyncio.run(
                script.reflag(
                    pending, self.read, None, None, self.samples_of, None, None
                )
            )
        return asyncio.run(
            script.reflag(
                pending,
                self.read,
                self.write,
                self.record,
                self.samples_of,
                self.queue,
                self.remove,
            )
        )


def test_a_changed_file_has_its_batches_queued_its_matches_removed_then_its_store():
    recorder = Recorder(
        {"f0": _reflag()},
        batches={"sf-0": ["b1", "b2"]},
        samples={"sf-0": ["s1", "s2"]},
    )

    outcome = recorder.run([_candidate(0)])

    assert recorder.log == [
        ("rematch", ("b1", "b2")),
        ("remove", ("s1", "s2")),
        ("write", "f0"),
    ]
    assert outcome.counts["changed"] == 1
    assert outcome.counts["on_recorded"] == 1
    assert outcome.instruments["TOF A"] == [1, 3, 0]


def test_a_refused_file_is_recorded_with_its_reason_and_not_written():
    refused = script.Refused("fitted on neither axis", "30 of 500 peaks off")
    recorder = Recorder(
        {"f0": refused, "f1": _reflag()},
        batches={"sf-0": ["b1"]},
        samples={"sf-0": ["s1"]},
    )

    outcome = recorder.run([_candidate(0), _candidate(1)])

    assert ("record", "f0", script.REFUSED, refused) in recorder.log
    assert ("rematch", ("b1",)) not in recorder.log
    assert ("write", "f1") in recorder.log
    assert outcome.counts["refused"] == 1
    assert outcome.refusals == {"fitted on neither axis": 1}


def test_a_file_flagged_by_the_rule_already_is_recorded_and_not_written():
    recorder = Recorder({"f0": _reflag(0, 0)}, batches={"sf-0": ["b1"]})

    outcome = recorder.run([_candidate(0)])

    assert recorder.log == [("record", "f0", script.CURRENT, None)]
    assert outcome.batches == set()


def test_an_unreadable_store_is_recorded_so_the_next_run_moves_past_it():
    recorder = Recorder({"f0": ValueError("broken")})

    outcome = recorder.run([_candidate(0)])

    assert recorder.log == [("record", "f0", script.UNREADABLE, None)]
    assert outcome.counts["unreadable"] == 1


def test_a_store_that_moved_is_not_recorded_and_is_read_again():
    recorder = Recorder({"f0": _reflag()}, write_raises={"f0": script.Moved("f0")})

    outcome = recorder.run([_candidate(0)])

    assert not [entry for entry in recorder.log if entry[0] in ("record", "write")]
    assert outcome.counts["moved"] == 1
    assert outcome.counts["changed"] == 0


def test_a_dry_run_writes_nothing_and_counts_what_it_would_do():
    recorder = Recorder(
        {
            "f0": _reflag(5, 1, axis="cached", stale=True),
            "f1": _reflag(0, 0, stale=True),
            "f2": script.Refused("no cached sum signal", "none"),
        },
        batches={"sf-0": ["b1"]},
        samples={"sf-0": ["s1", "s2"]},
    )

    outcome = recorder.run([_candidate(0), _candidate(1), _candidate(2)], dry_run=True)

    assert recorder.log == []
    assert outcome.counts["changed"] == 1
    assert outcome.counts["turned_weak"] == 5
    assert outcome.counts["turned_kept"] == 1
    assert outcome.counts["on_cached"] == 1
    assert outcome.counts["stale_signal_to_noise"] == 2
    assert outcome.counts["refused"] == 1
    assert outcome.batches == {"b1"}
    assert outcome.samples == {"s1", "s2"}


def test_the_reader_fetches_the_files_functions_then_reads_its_store():
    seen = []

    async def functions_of(filename):
        seen.append(("functions", filename))
        return "shape", "resolution"

    def read(filename, functions):
        seen.append(("read", filename, functions))
        return None

    asyncio.run(script.reader(functions_of, read)(_candidate(0)))

    assert seen == [("functions", "f0"), ("read", "f0", ("shape", "resolution"))]
