"""What the environments of a run's samples say: the lists read and the context.

``docs/dev/sample_filters_and_metadata.md``, section 4.6. A sample is tagged
with environments in its acquisition metadata (the shipped ``environment``
field, read through its file's effective merge: ``acquisition_service.
effective_by_file``). The environment registry joins each key to a chemistry
context and to regimes, which the reference lists declare theirs in.

**The lists.** A source is read for a set of regimes when any of four rules
holds (``mascope_reference.selection.SourceSelection.read_for``): no
environment is in play, the source is always active, it declares no regimes,
or its regimes meet the set. In a batch the set is the union over its samples
(decision 6), and every sample of the batch is read under it, so one batch has
one reading of the lists. One untagged sample makes the set "everything"
(None), and so does a key the registry does not hold: a missing or unknown tag
cannot lose an identification.

**The context.** ``auto`` resolves per sample: a sample whose environments
name exactly one chemistry context takes it (``profiles.resolve_profile``);
none, or several, falls to what ``auto`` read before environments.

**Stale.** A run records its reading (:meth:`EnvironmentReading.record`), and
a fold without a run keeps it for the sample (``environment_records``).
Metadata is read through (decision 9), so nothing is written when a tag
changes: a sample reads stale when its current reading differs from the one
recorded, compared on read (:func:`stale_samples`, decision 15, MAS-107).
Nothing re-runs.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from mascope_backend.api.new.metadata.acquisition_service import effective_by_file
from mascope_backend.api.new.metadata.environment_service import (
    ENVIRONMENT_FIELD_KEY,
)
from mascope_backend.db import Environment, SampleItem


#: How the context a sample's environments name was read, for the preview and
#: the snapshot: the sample has no environment; its environments name exactly
#: one context, which ``auto`` may take; they name none; they name several.
CONTEXT_UNTAGGED = "untagged"
CONTEXT_ONE = "one"
CONTEXT_NONE = "none"
CONTEXT_DISAGREE = "disagree"


@dataclass(frozen=True)
class RegistryEntry:
    """What the registry says of one environment key.

    :param label: Its label.
    :param chemistry_context: The shipped context it names, or None.
    :param regimes: The regimes its samples read the lists of.
    """

    label: str
    chemistry_context: str | None
    regimes: tuple[str, ...]


@dataclass(frozen=True)
class EnvironmentReading:
    """What a run of one sample reads off the environments of its batch.

    :param sample: The sample's own environment keys, sorted.
    :param contexts: The distinct chemistry contexts the sample's
        environments name, sorted; an environment that names none adds none.
    :param batch: Each environment key of the batch and how many of its
        samples carry it, by key.
    :param untagged: How many samples of the batch carry no environment.
    :param regimes: The union of the regimes the batch's environments name,
        sorted; None where no environment is in play - an untagged sample, or
        a key the registry does not hold - which reads every list.
    :param labels: Each key's label, by key, for the preview.
    """

    sample: tuple[str, ...] = ()
    contexts: tuple[str, ...] = ()
    batch: tuple[tuple[str, int], ...] = ()
    untagged: int = 0
    regimes: tuple[str, ...] | None = None
    labels: tuple[tuple[str, str], ...] = ()

    @property
    def regime_set(self) -> frozenset[str] | None:
        """The regimes as Stage A reads them; None reads every list."""
        return None if self.regimes is None else frozenset(self.regimes)

    @property
    def context_reading(self) -> str:
        """How the sample's environments name a context (``CONTEXT_*``)."""
        if not self.sample:
            return CONTEXT_UNTAGGED
        if len(self.contexts) == 1:
            return CONTEXT_ONE
        return CONTEXT_NONE if not self.contexts else CONTEXT_DISAGREE

    @property
    def context(self) -> str | None:
        """The one context the sample's environments name, or None."""
        return self.contexts[0] if len(self.contexts) == 1 else None

    def record(self) -> dict:
        """What a run records of it, in its resolved-profile snapshot."""
        return {
            "sample": list(self.sample),
            "contexts": list(self.contexts),
            "context_reading": self.context_reading,
            "batch": dict(self.batch),
            "untagged": self.untagged,
            "regimes": None if self.regimes is None else list(self.regimes),
        }

    @classmethod
    def from_record(cls, record) -> EnvironmentReading:
        """The reading a run recorded (:meth:`record`).

        A run recorded before environments were read records nothing, and
        read as an untagged sample does: every list, no context from a tag.

        :param record: The recorded dict, or anything else for none.
        :return: The reading.
        """
        if not isinstance(record, dict):
            return UNTAGGED
        regimes = record.get("regimes")
        batch = record.get("batch")
        return cls(
            sample=tuple(record.get("sample") or ()),
            contexts=tuple(record.get("contexts") or ()),
            batch=tuple(sorted(batch.items())) if isinstance(batch, dict) else (),
            untagged=int(record.get("untagged") or 0),
            regimes=None if regimes is None else tuple(regimes),
        )

    def reads_as(
        self, sample: tuple[str, ...], regimes: tuple[str, ...] | None
    ) -> bool:
        """Whether a sample of these environments, in a batch of these
        regimes, would be read as this reading was: the stale test."""
        return self.sample == sample and self.regimes == regimes


#: The reading of a sample no environment is in play for: every list.
UNTAGGED = EnvironmentReading()


def tags_of(values: Mapping | None) -> tuple[str, ...]:
    """The environment keys an effective acquisition metadata object holds.

    :param values: The object, field key to value; None for a sample with no
        file.
    :return: The keys, sorted and distinct; empty where none is set.
    """
    tags = (values or {}).get(ENVIRONMENT_FIELD_KEY)
    if isinstance(tags, str):
        tags = [tags]
    if not isinstance(tags, list):
        return ()
    return tuple(sorted({str(tag) for tag in tags if tag}))


@dataclass(frozen=True)
class BatchEnvironments:
    """The environments of every sample of one batch, and what they mean.

    :param by_sample: Each sample's environment keys, by sample id.
    :param registry: What the registry says of each key they name; a key it
        does not hold is absent.
    """

    by_sample: Mapping[str, tuple[str, ...]]
    registry: Mapping[str, RegistryEntry]

    def regimes(self) -> tuple[str, ...] | None:
        """The union of the batch's regimes; None where any sample is
        untagged or names a key the registry does not hold."""
        regimes: set[str] = set()
        for tags in self.by_sample.values():
            if not tags:
                return None
            for tag in tags:
                entry = self.registry.get(tag)
                if entry is None:
                    return None
                regimes.update(entry.regimes)
        return tuple(sorted(regimes)) if self.by_sample else None

    def counts(self) -> tuple[tuple[str, int], ...]:
        """Each key and how many samples carry it, by key."""
        counts = Counter(tag for tags in self.by_sample.values() for tag in tags)
        return tuple(sorted(counts.items()))

    def untagged(self) -> int:
        """How many samples carry no environment."""
        return sum(1 for tags in self.by_sample.values() if not tags)

    def contexts_of(self, tags: Iterable[str]) -> tuple[str, ...]:
        """The distinct contexts the keys' registry rows name, sorted."""
        return tuple(
            sorted(
                {
                    entry.chemistry_context
                    for entry in (self.registry.get(tag) for tag in tags)
                    if entry is not None and entry.chemistry_context
                }
            )
        )

    def reading(self, sample_item_id: str | None) -> EnvironmentReading:
        """The reading a run of one of the batch's samples takes.

        :param sample_item_id: The sample; None, or one the batch does not
            hold, reads as a sample with no environment of its own.
        :return: The reading, the batch's regimes and counts with the
            sample's own keys and contexts.
        """
        tags = self.by_sample.get(sample_item_id, ()) if sample_item_id else ()
        counts = self.counts()
        return EnvironmentReading(
            sample=tags,
            contexts=self.contexts_of(tags),
            batch=counts,
            untagged=self.untagged(),
            regimes=self.regimes(),
            labels=tuple(
                (key, self.registry[key].label if key in self.registry else key)
                for key, _ in counts
            ),
        )


async def read_batch_environments(
    session: AsyncSession, sample_batch_id: str | None
) -> BatchEnvironments:
    """The environments of every sample of a batch, read live.

    Each sample reads its file's effective acquisition metadata (a sample
    names no part yet), and the registry rows of the keys named, retired ones
    included: a key keeps its meaning once retired.

    :param session: An open session.
    :param sample_batch_id: The batch; None reads no sample.
    :return: The batch's environments.
    """
    if sample_batch_id is None:
        return BatchEnvironments(by_sample={}, registry={})
    samples = (
        await session.execute(
            select(SampleItem.sample_item_id, SampleItem.sample_file_id).where(
                SampleItem.sample_batch_id == sample_batch_id
            )
        )
    ).all()
    merged = await effective_by_file(
        session, [file_id for _, file_id in samples if file_id is not None]
    )
    by_sample = {
        sample_id: tags_of(merged.get(file_id)) for sample_id, file_id in samples
    }
    keys = {tag for tags in by_sample.values() for tag in tags}
    registry = {}
    if keys:
        registry = {
            row.key: RegistryEntry(
                label=row.label,
                chemistry_context=row.chemistry_context,
                regimes=tuple(row.regimes or ()),
            )
            for row in await session.scalars(
                select(Environment).where(Environment.key.in_(sorted(keys)))
            )
        }
    return BatchEnvironments(by_sample=by_sample, registry=registry)


def stale_samples(
    batch: BatchEnvironments, recorded: Mapping[str, EnvironmentReading]
) -> list[str]:
    """The samples read under other environments than they would be now: their
    own changed, or the regimes of their batch did.

    The batch's regimes are worked out once, so the cost is one comparison a
    sample: a launcher asks at every change of its chemistry.

    :param batch: The batch's environments now.
    :param recorded: The reading each sample was last assigned under, by
        sample id; a sample never assigned is absent and cannot be stale.
    :return: The stale samples' ids, sorted.
    """
    regimes = batch.regimes()
    return sorted(
        sample_id
        for sample_id, reading in recorded.items()
        if sample_id in batch.by_sample
        and not reading.reads_as(batch.by_sample[sample_id], regimes)
    )
