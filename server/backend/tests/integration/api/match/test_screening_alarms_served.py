"""
Integration tests for the ``alarming`` flag the API serves on a match.

A match of a Screening collection is an alarm; a Targets or a Calibrants
collection's never is (``APP_ALARMING_COLLECTION_TYPES`` in
``api/models/target/collections/config.py``). These read the flag where the app
reads it: the Match tab's ion and collection records, the sample listing
(``get_samples``) and one sample (``get_sample``), for a sample that all three
kinds of collection matched.

The records flag a Screening row whatever its category: the chip draws the mark
only from the possible category up (``matchAlarm`` in the frontend's
``lib/matchCategories.js``). A sample is flagged only when its Screening
collection matched at possible or above, the rule that also lets that match
stand for the sample (``set_alarm_mode``), so a sample the screening list left
clean shows its Targets finding without the mark.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio

from mascope_backend.api.controllers.samples.samples_controller import (
    get_sample,
    get_samples,
)
from mascope_backend.api.new.match.records.collection.service import (
    get_match_collection_records,
)
from mascope_backend.api.new.match.records.ion.service import get_match_ion_records
from mascope_backend.db import (
    Dataset,
    IonizationMechanism,
    IonizationMode,
    MatchCollection,
    MatchIon,
    MatchSample,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCollection,
    TargetCollectionInSampleBatch,
    TargetCompound,
    TargetCompoundInTargetCollection,
    TargetIon,
    Workspace,
)
from mascope_backend.db.id import gen_id


_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
_NOW_NAIVE = datetime(2026, 1, 1)


@pytest_asyncio.fixture(params=[1, 0], ids=["screening-possible", "screening-below"])
async def matched_sample(request, async_session_factory):
    """
    One sample matched probably by a Targets and a Calibrants collection's
    ions, and by a Screening collection's ion at the category of the param: 1,
    possible, an alarm; or 0, below possible, nothing found.
    """
    screening_category = request.param
    ids = SimpleNamespace(
        workspace=gen_id(),
        dataset=gen_id(),
        batch=gen_id(),
        file=gen_id(),
        item=gen_id(),
        mechanism=gen_id(),
        mode=gen_id(),
        targets=gen_id(),
        screening=gen_id(),
        calibrants=gen_id(),
        compound=gen_id(),
        screened=gen_id(),
        calibrant=gen_id(),
        ion=gen_id(),
        screened_ion=gen_id(),
        calibrant_ion=gen_id(),
        screening_category=screening_category,
    )
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=ids.workspace,
                workspace_name=f"Screening WS {ids.workspace}",
                workspace_description="Screening alarms test workspace",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        session.add(
            Dataset(
                dataset_id=ids.dataset,
                workspace_id=ids.workspace,
                dataset_name=f"Alarm DS {ids.dataset}",
                dataset_description="Screening alarms test dataset",
                dataset_type="ANALYSIS",
                dataset_utc_created=_NOW,
            )
        )
        session.add(
            SampleBatch(
                sample_batch_id=ids.batch,
                dataset_id=ids.dataset,
                sample_batch_name="Alarm Batch",
                sample_batch_utc_created=_NOW,
            )
        )
        session.add(
            SampleFile(
                sample_file_id=ids.file,
                filename=f"test-orbion_{ids.file}.raw",
                instrument="test-orbion",
                datetime=_NOW_NAIVE,
                datetime_utc=_NOW,
                length=60.0,
                range={"min": 0, "max": 500},
                polarity="+",
            )
        )
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=ids.mechanism,
                ionization_mechanism_polarity="+",
                ionization_mechanism=f"[M+H]+ {ids.mechanism}",
            )
        )
        session.add(
            IonizationMode(
                ionization_mode_id=ids.mode,
                ionization_mode_name="Alarm Mode",
                ionization_mode_polarity="+",
                ionization_mechanism_ids=[ids.mechanism],
            )
        )
        session.add(
            SampleItem(
                sample_item_id=ids.item,
                sample_batch_id=ids.batch,
                sample_file_id=ids.file,
                ionization_mode_id=ids.mode,
                sample_item_name="Alarm Item",
                sample_item_type="ANALYSIS",
                sample_item_attributes={},
                polarity="+",
                tic=1000.0,
                t0=0.0,
                t1=60.0,
                sample_item_utc_created=_NOW,
            )
        )
        for collection, kind, compound, ion, category in (
            (ids.targets, "TARGETS", ids.compound, ids.ion, 2),
            (
                ids.screening,
                "SCREENING",
                ids.screened,
                ids.screened_ion,
                screening_category,
            ),
            (ids.calibrants, "CALIBRANTS", ids.calibrant, ids.calibrant_ion, 2),
        ):
            session.add(
                TargetCollection(
                    target_collection_id=collection,
                    target_collection_name=f"Alarm {kind} {collection}",
                    target_collection_type=kind,
                    workspace_id=ids.workspace,
                )
            )
            session.add(
                TargetCollectionInSampleBatch(
                    target_collection_id=collection, sample_batch_id=ids.batch
                )
            )
            session.add(
                TargetCompound(
                    target_compound_id=compound,
                    target_compound_name=f"Alarm compound {compound}",
                    target_compound_formula="C6H12O6",
                )
            )
            session.add(
                TargetCompoundInTargetCollection(
                    target_compound_id=compound, target_collection_id=collection
                )
            )
            session.add(
                TargetIon(
                    target_ion_id=ion,
                    target_compound_id=compound,
                    ionization_mechanism_id=ids.mechanism,
                    target_ion_formula="C6H13O6+",
                )
            )
            await session.flush()
            session.add(
                MatchIon(
                    match_ion_id=gen_id(32),
                    sample_item_id=ids.item,
                    target_ion_id=ion,
                    match_score=0.9,
                    match_category=category,
                    sample_peak_intensity_sum=100.0,
                    match_ion_utc_created=_NOW,
                )
            )
            session.add(
                MatchCollection(
                    match_collection_id=gen_id(32),
                    sample_item_id=ids.item,
                    target_collection_id=collection,
                    match_score=0.9,
                    match_category=category,
                    sample_peak_intensity_sum=100.0,
                    match_collection_utc_created=_NOW,
                )
            )
        session.add(
            MatchSample(
                match_sample_id=gen_id(32),
                sample_item_id=ids.item,
                match_score=0.9,
                match_category=2,
                sample_peak_intensity_sum=300.0,
                match_sample_utc_created=_NOW,
            )
        )
        await session.commit()
    return ids


async def _ion_alarming(ids) -> dict[str, bool]:
    records = await get_match_ion_records(sample_item_ids=[ids.item])
    return {r["target_ion_id"]: r["match"]["alarming"] for r in records["data"]}


async def _collection_alarming(ids) -> dict[str, bool]:
    records = await get_match_collection_records(sample_item_id=ids.item)
    return {r["target_collection_id"]: r["match"]["alarming"] for r in records["data"]}


async def _sample_alarming(ids) -> bool:
    samples = await get_samples(sample_item_id=ids.item)
    (sample,) = samples["data"]
    return sample["match"]["alarming"]


@pytest.mark.asyncio
async def test_the_ion_records_flag_the_screening_match_only(matched_sample):
    alarming = await _ion_alarming(matched_sample)

    assert alarming == {
        matched_sample.ion: False,
        matched_sample.screened_ion: True,
        matched_sample.calibrant_ion: False,
    }


@pytest.mark.asyncio
async def test_the_collection_records_flag_screening_only(matched_sample):
    alarming = await _collection_alarming(matched_sample)

    assert alarming == {
        matched_sample.targets: False,
        matched_sample.screening: True,
        matched_sample.calibrants: False,
    }


@pytest.mark.asyncio
async def test_the_sample_listing_flags_a_screening_match_from_possible_up(
    matched_sample,
):
    alarming = await _sample_alarming(matched_sample)

    assert alarming is (matched_sample.screening_category >= 1)


@pytest.mark.asyncio
async def test_one_sample_is_flagged_for_a_screening_match_from_possible_up(
    matched_sample,
):
    sample = await get_sample(sample_item_id=matched_sample.item)

    assert sample["data"]["match"]["alarming"] is (
        matched_sample.screening_category >= 1
    )
