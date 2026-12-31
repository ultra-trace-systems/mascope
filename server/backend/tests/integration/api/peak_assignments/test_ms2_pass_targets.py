"""The batch's target ions the MS2 pass names (``ms2_pass.batch_target_ions``).

The third source of a window's ions: the ions of the target collections the
sample's batch holds, through the sample's mechanisms and of its polarity, as
Stage A reads the library. Read from the test database: an ion of another
batch's collection, of a mechanism the sample does not ionize by or of the
other polarity is none of them, an ion two compounds share is one, and an ion
the composition core cannot read is left out.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio

from mascope_backend.api.new.peak_assignments import ms2_pass
from mascope_backend.db import (
    Dataset,
    IonizationMechanism,
    SampleBatch,
    TargetCollection,
    TargetCollectionInSampleBatch,
    TargetCompound,
    TargetCompoundInTargetCollection,
    TargetIon,
    Workspace,
)
from mascope_backend.db.id import gen_id


_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def library(async_session_factory):
    """A batch with one collection, another batch with another, and their
    compounds' ions through three mechanisms."""
    ids = SimpleNamespace(
        workspace=gen_id(),
        dataset=gen_id(),
        batch=gen_id(),
        other_batch=gen_id(),
        collection=gen_id(),
        other_collection=gen_id(),
        plus=gen_id(),
        plus_unused=gen_id(),
        minus=gen_id(),
    )
    compounds = {name: gen_id() for name in ("a", "a_twin", "b", "elsewhere")}
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=ids.workspace,
                workspace_name=f"MS2 pass WS {ids.workspace}",
                workspace_description="MS2 pass target ions",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        session.add(
            Dataset(
                dataset_id=ids.dataset,
                workspace_id=ids.workspace,
                dataset_name=f"MS2 pass DS {ids.dataset}",
                dataset_description="MS2 pass target ions",
                dataset_type="ANALYSIS",
                dataset_utc_created=_NOW,
            )
        )
        for batch in (ids.batch, ids.other_batch):
            session.add(
                SampleBatch(
                    sample_batch_id=batch,
                    dataset_id=ids.dataset,
                    sample_batch_name=f"MS2 pass batch {batch}",
                    sample_batch_utc_created=_NOW,
                )
            )
        for mechanism, polarity in (
            (ids.plus, "+"),
            (ids.plus_unused, "+"),
            (ids.minus, "-"),
        ):
            session.add(
                IonizationMechanism(
                    ionization_mechanism_id=mechanism,
                    ionization_mechanism_polarity=polarity,
                    ionization_mechanism=f"[M+X]{polarity} {mechanism}",
                )
            )
        for collection, batch in (
            (ids.collection, ids.batch),
            (ids.other_collection, ids.other_batch),
        ):
            session.add(
                TargetCollection(
                    target_collection_id=collection,
                    target_collection_name=f"MS2 pass collection {collection}",
                    workspace_id=ids.workspace,
                )
            )
            session.add(
                TargetCollectionInSampleBatch(
                    target_collection_id=collection, sample_batch_id=batch
                )
            )
        for name, compound in compounds.items():
            session.add(
                TargetCompound(
                    target_compound_id=compound,
                    target_compound_name=f"MS2 pass {name} {compound}",
                    target_compound_formula="C8H10N4O2",
                )
            )
            session.add(
                TargetCompoundInTargetCollection(
                    target_compound_id=compound,
                    target_collection_id=(
                        ids.other_collection if name == "elsewhere" else ids.collection
                    ),
                )
            )
        ions = [
            ("a", ids.plus, "C8H11N4O2+"),
            # The same ion of another compound of the collection: one ion
            ("a_twin", ids.plus, "C8H11N4O2+"),
            ("b", ids.plus, "C10H15N2+"),
            # Through a mechanism the sample does not ionize by
            ("a", ids.plus_unused, "C9H13N4O2+"),
            # Of the other polarity, whose mechanism the sample names
            ("a", ids.minus, "C8H9N4O2-"),
            # One the core cannot read
            ("b", ids.plus, "C8H24O4Si4Na+"),
            # Of another batch's collection
            ("elsewhere", ids.plus, "C6H13O6+"),
        ]
        for name, mechanism, formula in ions:
            session.add(
                TargetIon(
                    target_ion_id=gen_id(),
                    target_compound_id=compounds[name],
                    ionization_mechanism_id=mechanism,
                    target_ion_formula=formula,
                )
            )
        await session.commit()
    return ids


@pytest.mark.asyncio
async def test_the_batchs_target_ions_through_the_samples_mechanisms(library):
    sample = SimpleNamespace(sample_batch_id=library.batch, polarity="+")

    ions = await ms2_pass.batch_target_ions(sample, [library.plus, library.minus])

    assert [ion.ion for ion in ions] == ["C10H15N2+", "C8H11N4O2+"]
    assert ions[1].mz == pytest.approx(195.087652, abs=1e-6)


@pytest.mark.asyncio
async def test_a_sample_of_the_other_polarity_reads_its_own(library):
    sample = SimpleNamespace(sample_batch_id=library.batch, polarity="-")

    ions = await ms2_pass.batch_target_ions(sample, [library.plus, library.minus])

    assert [ion.ion for ion in ions] == ["C8H9N4O2-"]


@pytest.mark.asyncio
async def test_a_sample_with_no_mechanism_reads_none(library):
    sample = SimpleNamespace(sample_batch_id=library.batch, polarity="+")

    assert await ms2_pass.batch_target_ions(sample, []) == []
