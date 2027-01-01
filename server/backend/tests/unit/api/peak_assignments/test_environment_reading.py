"""What the environments of a batch say: the regimes, the context, stale.

``docs/dev/sample_filters_and_metadata.md``, section 4.6. Pure: the registry
and the samples' keys are handed in, as ``read_batch_environments`` reads them.
"""

import pytest

from mascope_backend.api.new.peak_assignments.environments import (
    CONTEXT_DISAGREE,
    CONTEXT_NONE,
    CONTEXT_ONE,
    CONTEXT_UNTAGGED,
    UNTAGGED,
    BatchEnvironments,
    EnvironmentReading,
    RegistryEntry,
    stale_samples,
    tags_of,
)


REGISTRY = {
    "forest": RegistryEntry("Boreal forest", "ambient-air", ("monoterpene_ox",)),
    "chamber": RegistryEntry("Chamber", "chamber", ("isoprene_ox",)),
    "coast": RegistryEntry("Seaside", None, ()),
}


def batch(**by_sample) -> BatchEnvironments:
    return BatchEnvironments(
        by_sample={key: tuple(tags) for key, tags in by_sample.items()},
        registry=REGISTRY,
    )


class TestTheRegimes:
    def test_the_union_of_the_batch_s_environments(self):
        assert batch(a=["forest"], b=["chamber", "coast"]).regimes() == (
            "isoprene_ox",
            "monoterpene_ox",
        )

    def test_one_untagged_sample_reads_every_list(self):
        assert batch(a=["forest"], b=[]).regimes() is None

    def test_a_key_the_registry_does_not_hold_reads_every_list(self):
        # A missing or unknown tag cannot lose an identification.
        assert batch(a=["forest"], b=["moon"]).regimes() is None

    def test_an_environment_with_no_regimes_reads_only_what_is_always_read(self):
        assert batch(a=["coast"]).regimes() == ()

    def test_an_empty_batch_reads_every_list(self):
        assert batch().regimes() is None


class TestTheReading:
    def test_a_sample_reads_the_batch_s_regimes_and_its_own_contexts(self):
        reading = batch(a=["forest"], b=["chamber"]).reading("a")
        assert reading.sample == ("forest",)
        assert reading.contexts == ("ambient-air",)
        assert reading.context == "ambient-air"
        assert reading.context_reading == CONTEXT_ONE
        assert reading.regimes == ("isoprene_ox", "monoterpene_ox")
        assert reading.regime_set == frozenset({"isoprene_ox", "monoterpene_ox"})
        assert reading.batch == (("chamber", 1), ("forest", 1))
        assert dict(reading.labels) == {"chamber": "Chamber", "forest": "Boreal forest"}

    @pytest.mark.parametrize(
        "tags, context, how",
        [
            ([], None, CONTEXT_UNTAGGED),
            (["coast"], None, CONTEXT_NONE),
            (["forest", "coast"], "ambient-air", CONTEXT_ONE),
            (["forest", "chamber"], None, CONTEXT_DISAGREE),
        ],
    )
    def test_how_the_sample_s_environments_name_a_context(self, tags, context, how):
        reading = batch(a=tags).reading("a")
        assert reading.context == context
        assert reading.context_reading == how

    def test_the_untagged_count(self):
        assert batch(a=["forest"], b=[], c=[]).reading("a").untagged == 2

    def test_the_record_reads_back(self):
        reading = batch(a=["forest"], b=["chamber"]).reading("a")
        back = EnvironmentReading.from_record(reading.record())
        assert back.reads_as(("forest",), ("isoprene_ox", "monoterpene_ox"))
        assert back.contexts == reading.contexts
        assert back.batch == reading.batch

    @pytest.mark.parametrize("record", [None, "x", {}])
    def test_nothing_recorded_reads_as_untagged(self, record):
        assert EnvironmentReading.from_record(record).reads_as((), None)
        assert EnvironmentReading.from_record(record).regimes is None


class TestStale:
    def test_a_sample_retagged_since_its_run_reads_stale(self):
        before = batch(a=[], b=[])
        now = batch(a=["forest"], b=[])
        recorded = {"a": before.reading("a"), "b": before.reading("b")}
        # Still every list for b (a sample is untagged), but a's own tags moved.
        assert stale_samples(now, recorded) == ["a"]

    def test_a_retag_that_moves_the_batch_s_regimes_moves_every_run(self):
        before = batch(a=["forest"], b=["forest"])
        now = batch(a=["forest"], b=["chamber"])
        recorded = {"a": before.reading("a"), "b": before.reading("b")}
        assert stale_samples(now, recorded) == ["a", "b"]

    def test_nothing_changed_reads_fresh_and_a_sample_with_no_run_is_not_stale(self):
        now = batch(a=["forest"], b=["forest"])
        assert stale_samples(now, {"a": now.reading("a")}) == []

    def test_the_batch_s_regimes_are_worked_out_once(self, monkeypatch):
        # A launcher asks at every change of its chemistry: one walk of the
        # batch, not one a sample (1.8 s at 2,088 samples).
        now = batch(a=["forest"], b=["forest"], c=["forest"])
        recorded = {key: now.reading(key) for key in "abc"}
        walks = []
        regimes = BatchEnvironments.regimes

        def counting(self):
            walks.append(1)
            return regimes(self)

        monkeypatch.setattr(BatchEnvironments, "regimes", counting)
        assert stale_samples(now, recorded) == []
        assert len(walks) == 1

    def test_a_run_from_before_environments_reads_as_untagged(self):
        assert stale_samples(batch(a=[]), {"a": UNTAGGED}) == []
        assert stale_samples(batch(a=["forest"]), {"a": UNTAGGED}) == ["a"]


@pytest.mark.parametrize(
    "values, tags",
    [
        (None, ()),
        ({}, ()),
        ({"environment": []}, ()),
        ({"environment": ["b", "a", "a"]}, ("a", "b")),
        ({"environment": "a"}, ("a",)),
        ({"environment": 3}, ()),
        ({"site": "x"}, ()),
    ],
)
def test_the_tags_an_effective_object_holds(values, tags):
    assert tags_of(values) == tags
