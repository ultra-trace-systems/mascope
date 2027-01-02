"""
Tests: a ``rematch`` flag never lowers a pending ``recalibrate``.

``update_sample_batch_status(..., never_lower=True)`` leaves a batch with
samples alone when it already waits on a stronger pending status: a
recalibration ends in a rematch, so it covers one. The edit flaggers that ask
for a rematch pass it - the ionization-mode edit
(``tests/integration/api/ionization/test_ionization_mode_update.py``), and,
covered here through their routes, the target collection create, update and
delete, a target ion edit, a compound formula change and deletion, a sample
copy into another batch, and a change of a batch's collections. A rematch
forced on a batch pending a recalibration puts it back at ``recalibrate``,
whether it fails or ends with any outcome. A flag an edit sets while a
rematch runs survives the rematch's final write (``only_over``), and two
pending needs keep the stronger; a second rematch asked for meanwhile is
locked out by the first's claim (``rematch_claim``), and the outcome log says
the status the batch holds. A batch without samples still goes to
``ready``, and the socket event carries the status each batch holds, not the
one asked for. A calibration apply to one file of a batch pending a
recalibration leaves the batch at ``recalibrate``, and keeps one set while
the apply ran; one that raises releases the batches it held, to
``recalibrate`` or ``rematch``, and leaves a status set meanwhile. An apply
flags a batch another run holds at ``processing``, but leaves the one its
caller holds; it holds only the batches its ``processing`` write changed
(``updated_batch_ids``), so one that lost a batch to another run, an apply
that read it free too included, does not release it, and one cancelled or
failed once that write has committed releases what it took. A batch **Recalibrate** that fails keeps the ``recalibrate``
it did not do, and one that succeeds keeps another batch's; it holds its
batch at ``processing`` through every file's apply, so a second one is
locked out until it ends, also one that read the batch free before the
first claimed it (the claim is one conditional write). One cancelled, or
ended by an error that is not an ``ApiException``, releases its batch as a
failed apply does, unless its claim lost the batch to another run. Another
batch at ``recalibrate`` whose every sample the run re-fitted, in the mode it
was fitted in and on the collection that mode still offers, goes to
``rematch``, whether the run finishes or ends in a warning; one with a file
the run did not fit, a sample in another mode, or a collection or a mode
edited while the run went on keeps ``recalibrate``.
"""

import asyncio
import contextvars
import functools
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import anyio
import pytest
import pytest_asyncio
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from test_utils import captured_logs

from mascope_backend.api.controllers.calibration import calibration_controller
from mascope_backend.api.controllers.calibration.lib import recalibration_done
from mascope_backend.api.controllers.calibration.lib.recalibration_done import (
    REFITTED_FILES_KEY,
    refitted_files,
)
from mascope_backend.api.controllers.match import match_controller
from mascope_backend.api.controllers.sample.batches.status import service
from mascope_backend.api.controllers.target.ions import target_ions_controller
from mascope_backend.api.lib.exceptions.api_exceptions import ApiException
from mascope_backend.db import (
    Dataset,
    IonizationMechanism,
    IonizationMode,
    Sample,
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
from mascope_match.params import BaseMatchParams


_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
_NOW_NAIVE = datetime(2026, 1, 1)


@pytest_asyncio.fixture(scope="session")
async def status_dataset(async_session_factory):
    """A workspace, dataset and sample file to host the batches."""
    workspace_id = gen_id()
    dataset_id = gen_id()
    file_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=workspace_id,
                workspace_name="Batch Status Workspace",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        session.add(
            Dataset(
                dataset_id=dataset_id,
                workspace_id=workspace_id,
                dataset_name="Batch Status Dataset",
                dataset_type="ANALYSIS",
                dataset_utc_created=_NOW,
            )
        )
        session.add(
            SampleFile(
                sample_file_id=file_id,
                filename=f"test-orbion_{file_id}.raw",
                instrument="test-orbion",
                datetime=_NOW_NAIVE,
                datetime_utc=_NOW,
                length=60.0,
                range={"min": 0, "max": 500},
                polarity="+",
            )
        )
        await session.commit()
    return {"dataset_id": dataset_id, "file_id": file_id}


async def _batch(
    async_session_factory,
    ctx,
    status,
    with_sample=True,
    ionization_mode_id=None,
    batch_type=None,
):
    """A batch at ``status``, with one sample item unless ``with_sample`` is off.

    ``batch_type`` sets ``sample_batch_type`` when given, else the column's
    default stands.
    """
    batch_id = gen_id()
    extra = {} if batch_type is None else {"sample_batch_type": batch_type}
    async with async_session_factory() as session:
        session.add(
            SampleBatch(
                sample_batch_id=batch_id,
                dataset_id=ctx["dataset_id"],
                sample_batch_name=f"Status Batch {batch_id}",
                sample_batch_utc_created=_NOW,
                status=status,
                **extra,
            )
        )
        if with_sample:
            session.add(
                SampleItem(
                    sample_item_id=gen_id(),
                    sample_batch_id=batch_id,
                    sample_file_id=ctx["file_id"],
                    ionization_mode_id=ionization_mode_id,
                    sample_item_name="Status Item",
                    sample_item_type="SAMPLE",
                    sample_item_attributes={},
                    polarity="+",
                    tic=1000.0,
                    t0=0.0,
                    t1=60.0,
                    sample_item_utc_created=_NOW,
                )
            )
        await session.commit()
    return batch_id


async def _collection(async_session_factory, batch_id=None):
    """A global TARGETS collection with one compound, optionally on a batch."""
    collection_id = gen_id()
    compound_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            TargetCollection(
                target_collection_id=collection_id,
                target_collection_name=f"Status Targets {collection_id}",
                target_collection_type="TARGETS",
                workspace_id=None,
            )
        )
        session.add(
            TargetCompound(
                target_compound_id=compound_id,
                target_compound_name=f"Status Compound {compound_id}",
                target_compound_formula="C6H12O6",
            )
        )
        await session.flush()
        session.add(
            TargetCompoundInTargetCollection(
                target_compound_id=compound_id,
                target_collection_id=collection_id,
            )
        )
        if batch_id is not None:
            session.add(
                TargetCollectionInSampleBatch(
                    target_collection_id=collection_id,
                    sample_batch_id=batch_id,
                )
            )
        await session.commit()
    return collection_id, compound_id


async def _status(async_session_factory, batch_id):
    async with async_session_factory() as session:
        return (await session.get(SampleBatch, batch_id)).status


# ============= The service =============


@pytest.mark.asyncio
async def test_never_lower_keeps_recalibrate_and_emits_it(
    async_session_factory, status_dataset, monkeypatch
):
    """A guarded rematch keeps 'recalibrate', raises 'ready', and emits each."""
    emit = AsyncMock()
    monkeypatch.setattr(service, "emit_record_updated", emit)
    pending = await _batch(async_session_factory, status_dataset, "recalibrate")
    idle = await _batch(async_session_factory, status_dataset, "ready")

    result = await service.update_sample_batch_status(
        sample_batch_ids=[pending, idle],
        status="rematch",
        independent_transaction=True,
        never_lower=True,
    )

    assert await _status(async_session_factory, pending) == "recalibrate"
    assert await _status(async_session_factory, idle) == "rematch"
    assert result["data"]["updated_batches"] == 1
    emitted = {
        call.kwargs["record_id"]: call.kwargs["record"]["status"]
        for call in emit.await_args_list
    }
    assert emitted == {pending: "recalibrate", idle: "rematch"}


@pytest.mark.asyncio
async def test_unguarded_rematch_still_lowers(async_session_factory, status_dataset):
    """Without the guard the requested status is written, as other callers expect."""
    batch_id = await _batch(async_session_factory, status_dataset, "recalibrate")

    await service.update_sample_batch_status(
        sample_batch_ids=[batch_id], status="rematch"
    )

    assert await _status(async_session_factory, batch_id) == "rematch"


@pytest.mark.asyncio
async def test_never_lower_still_readies_a_batch_without_samples(
    async_session_factory, status_dataset
):
    """A batch with no samples has nothing to recalibrate: it goes to 'ready'."""
    batch_id = await _batch(
        async_session_factory, status_dataset, "recalibrate", with_sample=False
    )

    await service.update_sample_batch_status(
        sample_batch_ids=[batch_id], status="rematch", never_lower=True
    )

    assert await _status(async_session_factory, batch_id) == "ready"


@pytest.mark.asyncio
async def test_only_over_leaves_other_statuses_alone(
    async_session_factory, status_dataset
):
    """``only_over`` writes over the statuses it names and no other."""
    running = await _batch(async_session_factory, status_dataset, "processing")
    flagged = await _batch(async_session_factory, status_dataset, "rematch")

    result = await service.update_sample_batch_status(
        sample_batch_ids=[running, flagged], status="ready", only_over=["processing"]
    )

    assert await _status(async_session_factory, running) == "ready"
    assert await _status(async_session_factory, flagged) == "rematch"
    assert result["data"]["updated_batches"] == 1


@pytest.mark.asyncio
async def test_the_service_returns_the_ids_it_changed(
    async_session_factory, status_dataset
):
    """``updated_batch_ids`` names exactly the batches the write changed: not
    one already at the target, nor one a guard left alone. A batch without
    samples, written ``ready``, is among them."""
    free = await _batch(async_session_factory, status_dataset, "ready")
    held = await _batch(async_session_factory, status_dataset, "processing")
    guarded = await _batch(async_session_factory, status_dataset, "rematch")
    empty = await _batch(
        async_session_factory, status_dataset, "rematch", with_sample=False
    )

    result = await service.update_sample_batch_status(
        sample_batch_ids=[free, held, empty], status="processing"
    )
    guarded_result = await service.update_sample_batch_status(
        sample_batch_ids=[guarded], status="ready", only_over=["processing"]
    )

    assert sorted(result["data"]["updated_batch_ids"]) == sorted([free, empty])
    assert result["data"]["updated_batches"] == 2
    assert guarded_result["data"]["updated_batch_ids"] == []


# ============= The target collection flaggers =============


@pytest.mark.asyncio
async def test_creating_a_collection_keeps_recalibrate(
    owner_client, async_session_factory, status_dataset
):
    """Creating a collection on a batch pending a recalibration keeps the flag."""
    batch_id = await _batch(async_session_factory, status_dataset, "recalibrate")
    _, compound_id = await _collection(async_session_factory)

    resp = await owner_client.post(
        "/api/target/collections",
        json={
            "target_collection_name": f"Status Created {batch_id}",
            "target_collection_type": "TARGETS",
            "target_compound_ids": [compound_id],
            "sample_batch_ids": [batch_id],
        },
    )

    assert resp.status_code == 201, resp.text
    assert await _status(async_session_factory, batch_id) == "recalibrate"


@pytest.mark.asyncio
async def test_updating_a_collection_keeps_recalibrate(
    owner_client, async_session_factory, status_dataset
):
    """Changing a batch's collection compounds keeps a pending recalibrate."""
    batch_id = await _batch(async_session_factory, status_dataset, "recalibrate")
    collection_id, compound_id = await _collection(async_session_factory, batch_id)
    _, other_compound_id = await _collection(async_session_factory)

    resp = await owner_client.patch(
        f"/api/target/collections/{collection_id}",
        json={"target_compound_ids": [compound_id, other_compound_id]},
    )

    assert resp.status_code == 200, resp.text
    assert await _status(async_session_factory, batch_id) == "recalibrate"


@pytest.mark.asyncio
async def test_deleting_a_collection_keeps_recalibrate(
    owner_client, async_session_factory, status_dataset
):
    """Deleting a batch's collection keeps a pending recalibrate."""
    batch_id = await _batch(async_session_factory, status_dataset, "recalibrate")
    collection_id, _ = await _collection(async_session_factory, batch_id)

    resp = await owner_client.delete(f"/api/target/collections/{collection_id}")

    assert resp.status_code == 200, resp.text
    assert await _status(async_session_factory, batch_id) == "recalibrate"


@pytest.mark.asyncio
async def test_updating_a_collection_still_flags_a_ready_batch(
    owner_client, async_session_factory, status_dataset
):
    """The guard leaves the ordinary flag alone: a ready batch goes to rematch."""
    batch_id = await _batch(async_session_factory, status_dataset, "ready")
    collection_id, compound_id = await _collection(async_session_factory, batch_id)
    _, other_compound_id = await _collection(async_session_factory)

    resp = await owner_client.patch(
        f"/api/target/collections/{collection_id}",
        json={"target_compound_ids": [compound_id, other_compound_id]},
    )

    assert resp.status_code == 200, resp.text
    assert await _status(async_session_factory, batch_id) == "rematch"


# ============= The other edit flaggers =============


async def _mode(async_session_factory):
    """An ionization mechanism and a mode of it."""
    mechanism_id = gen_id()
    mode_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=mechanism_id,
                ionization_mechanism_polarity="+",
                ionization_mechanism=f"[M+H]+ {mechanism_id}",
            )
        )
        session.add(
            IonizationMode(
                ionization_mode_id=mode_id,
                ionization_mode_name=f"Status Mode {mode_id}",
                ionization_mode_polarity="+",
                ionization_mechanism_ids=[mechanism_id],
            )
        )
        await session.commit()
    return mechanism_id, mode_id


async def _ion_chain(async_session_factory, ctx, status):
    """A batch at ``status`` whose sample reads a mode with the ion's mechanism."""
    mechanism_id, mode_id = await _mode(async_session_factory)
    ion_id = gen_id()
    batch_id = await _batch(
        async_session_factory, ctx, status, ionization_mode_id=mode_id
    )
    _, compound_id = await _collection(async_session_factory, batch_id)
    async with async_session_factory() as session:
        session.add(
            TargetIon(
                target_ion_id=ion_id,
                target_compound_id=compound_id,
                ionization_mechanism_id=mechanism_id,
                target_ion_formula="C6H13O6+",
            )
        )
        await session.commit()
    return batch_id, ion_id


_ION_PARAMS = BaseMatchParams(
    probable_match_threshold=0.8,
    possible_match_threshold=0.7,
    mz_tolerance=5,
    isotope_ratio_tolerance=0.2,
    peak_min_intensity=0,
    isotope_abundance_threshold=1e-5,
).model_dump()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "after"), [("recalibrate", "recalibrate"), ("ready", "rematch")]
)
async def test_editing_a_target_ion_keeps_recalibrate(
    owner_client, async_session_factory, status_dataset, before, after
):
    """New match parameters on an ion flag its batches, a pending recalibrate kept."""
    batch_id, ion_id = await _ion_chain(async_session_factory, status_dataset, before)

    resp = await owner_client.patch(
        f"/api/target/ions/{ion_id}",
        json={"match_params": {"test-orbion": _ION_PARAMS}},
    )

    assert resp.status_code == 200, resp.text
    assert await _status(async_session_factory, batch_id) == after


@pytest.mark.asyncio
async def test_editing_an_ion_for_two_instruments_reloads_both_ones_batches(
    owner_client, async_session_factory, status_dataset, monkeypatch
):
    """The reload names the batches of every instrument the edit changed."""
    first, ion_id = await _ion_chain(async_session_factory, status_dataset, "ready")
    other_file = gen_id()
    async with async_session_factory() as session:
        session.add(
            SampleFile(
                sample_file_id=other_file,
                filename=f"other-orbion_{other_file}.raw",
                instrument="other-orbion",
                datetime=_NOW_NAIVE,
                datetime_utc=_NOW,
                length=60.0,
                range={"min": 0, "max": 500},
                polarity="+",
            )
        )
        await session.commit()
        mode_id = await session.scalar(
            select(SampleItem.ionization_mode_id).where(
                SampleItem.sample_batch_id == first
            )
        )
        collection_id = await session.scalar(
            select(TargetCollectionInSampleBatch.target_collection_id).where(
                TargetCollectionInSampleBatch.sample_batch_id == first
            )
        )
    second = await _batch(
        async_session_factory,
        {**status_dataset, "file_id": other_file},
        "ready",
        ionization_mode_id=mode_id,
    )
    async with async_session_factory() as session:
        session.add(
            TargetCollectionInSampleBatch(
                target_collection_id=collection_id, sample_batch_id=second
            )
        )
        await session.commit()
    reload = AsyncMock()
    monkeypatch.setattr(target_ions_controller, "emit_record_reload", reload)

    resp = await owner_client.patch(
        f"/api/target/ions/{ion_id}",
        json={
            "match_params": {"test-orbion": _ION_PARAMS, "other-orbion": _ION_PARAMS}
        },
    )

    assert resp.status_code == 200, resp.text
    assert await _status(async_session_factory, first) == "rematch"
    assert await _status(async_session_factory, second) == "rematch"
    reload.assert_awaited_once()
    assert sorted(reload.await_args.kwargs["room"]) == sorted([first, second])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "after"), [("recalibrate", "recalibrate"), ("ready", "rematch")]
)
async def test_changing_a_compound_formula_keeps_recalibrate(
    owner_client, async_session_factory, status_dataset, before, after
):
    """A formula change flags the compound's batches, a pending recalibrate kept."""
    batch_id = await _batch(async_session_factory, status_dataset, before)
    _, compound_id = await _collection(async_session_factory, batch_id)

    resp = await owner_client.patch(
        "/api/target/compounds",
        json=[
            {
                "target_compound_id": compound_id,
                "target_compound_name": f"Status Compound {compound_id}",
                "target_compound_formula": "C6H14O6",
            }
        ],
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["result"]["updated_compounds_results"] == 1, resp.text
    assert await _status(async_session_factory, batch_id) == after


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "after"), [("recalibrate", "recalibrate"), ("ready", "rematch")]
)
async def test_deleting_a_compound_keeps_recalibrate(
    owner_client, async_session_factory, status_dataset, before, after
):
    """Deleting a compound flags its batches, a pending recalibrate kept."""
    batch_id = await _batch(async_session_factory, status_dataset, before)
    _, compound_id = await _collection(async_session_factory, batch_id)

    resp = await owner_client.delete(f"/api/target/compounds/{compound_id}")

    assert resp.status_code == 200, resp.text
    assert await _status(async_session_factory, batch_id) == after


@pytest_asyncio.fixture(scope="module")
async def sample_view(async_engine):
    """``sample_view``, which ``Base.metadata.create_all`` does not create."""
    async with async_engine.begin() as conn:
        await conn.execute(text(Sample.drop_view()))
        await conn.execute(text(Sample.create_view()))


async def _first_item(async_session_factory, batch_id):
    async with async_session_factory() as session:
        return (
            await session.execute(
                select(SampleItem.sample_item_id).where(
                    SampleItem.sample_batch_id == batch_id
                )
            )
        ).scalar_one()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "after"), [("recalibrate", "recalibrate"), ("ready", "rematch")]
)
async def test_copying_samples_into_a_batch_keeps_recalibrate(
    owner_client, async_session_factory, status_dataset, sample_view, before, after
):
    """A copy from another batch flags the target, a pending recalibrate kept."""
    _, mode_id = await _mode(async_session_factory)
    source_id = await _batch(
        async_session_factory, status_dataset, "ready", ionization_mode_id=mode_id
    )
    target_id = await _batch(async_session_factory, status_dataset, before)
    item_id = await _first_item(async_session_factory, source_id)

    resp = await owner_client.post(
        "/api/sample/items/copy",
        json={"sample_batch_id": target_id, "sample_item_ids": [item_id]},
    )

    # The copy runs as a background task, which the test client awaits
    assert resp.status_code == 202, resp.text
    async with async_session_factory() as session:
        copied = (
            await session.execute(
                select(func.count()).where(SampleItem.sample_batch_id == target_id)
            )
        ).scalar_one()
    assert copied == 2
    assert await _status(async_session_factory, target_id) == after


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "after"), [("recalibrate", "recalibrate"), ("ready", "rematch")]
)
async def test_changing_a_batch_collections_keeps_recalibrate(
    owner_client, async_session_factory, status_dataset, before, after
):
    """A new collection set flags the batch, a pending recalibrate kept, and the
    response carries the status the batch holds."""
    batch_id = await _batch(async_session_factory, status_dataset, before)
    collection_id, _ = await _collection(async_session_factory, batch_id)
    other_id, _ = await _collection(async_session_factory)

    resp = await owner_client.patch(
        f"/api/sample/batches/{batch_id}",
        json={"target_collection_ids": [collection_id, other_id]},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["status"] == after
    assert await _status(async_session_factory, batch_id) == after


# ============= A failed rematch =============


def _failing_removal(async_session_factory, batch_id, flag=None):
    """A removal step that fails, after setting the batch to ``flag`` if given:
    an edit flagging it while the rematch runs."""

    async def _remove(**_):
        if flag is not None:
            async with async_session_factory() as session:
                (await session.get(SampleBatch, batch_id)).status = flag
                await session.commit()
        raise ApiException("Removal failed", "Removal failed", 500)

    return _remove


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "after"), [("recalibrate", "recalibrate"), ("rematch", "rematch")]
)
async def test_a_failed_rematch_goes_back_to_its_pending_status(
    owner_client, async_session_factory, status_dataset, monkeypatch, before, after
):
    """A rematch forced on a batch pending a recalibration that fails leaves
    it pending the recalibration; one pending a rematch stays at rematch."""
    batch_id = await _batch(async_session_factory, status_dataset, before)
    monkeypatch.setattr(
        match_controller,
        "match_remove_batch",
        _failing_removal(async_session_factory, batch_id),
    )

    resp = await owner_client.post(
        f"/api/match/rematch/batch/{batch_id}", params={"force": True}
    )

    assert resp.status_code == 202, resp.text
    assert await _status(async_session_factory, batch_id) == after


@pytest.mark.asyncio
async def test_a_failed_rematch_keeps_a_recalibrate_flagged_meanwhile(
    owner_client, async_session_factory, status_dataset, monkeypatch
):
    """An edit that asked for a recalibration while the rematch ran keeps it
    when the rematch fails."""
    batch_id = await _batch(async_session_factory, status_dataset, "rematch")
    monkeypatch.setattr(
        match_controller,
        "match_remove_batch",
        _failing_removal(async_session_factory, batch_id, flag="recalibrate"),
    )

    resp = await owner_client.post(f"/api/match/rematch/batch/{batch_id}")

    assert resp.status_code == 202, resp.text
    assert await _status(async_session_factory, batch_id) == "recalibrate"


@pytest.mark.asyncio
async def test_a_failed_rematch_leaves_a_status_set_meanwhile(
    owner_client, async_session_factory, status_dataset, monkeypatch
):
    """A failed rematch writes only over its own ``processing``: a batch set
    to ``ready`` meanwhile, as the batch status route can, stays there, where
    a write that only never lowers would put it back at ``rematch``."""
    batch_id = await _batch(async_session_factory, status_dataset, "rematch")
    monkeypatch.setattr(
        match_controller,
        "match_remove_batch",
        _failing_removal(async_session_factory, batch_id, flag="ready"),
    )

    resp = await owner_client.post(f"/api/match/rematch/batch/{batch_id}")

    assert resp.status_code == 202, resp.text
    assert await _status(async_session_factory, batch_id) == "ready"


# ============= A finished rematch =============


def _step(status):
    """A removal or compute step that reports ``status`` over one sample."""

    async def _run(**_):
        return {
            "status": status,
            "data": {"total_samples_count": 1, "computed_samples_count": 1},
        }

    return _run


# Each outcome of the (removal, compute) pair, and the status it maps to for
# a batch that was pending a rematch
_OUTCOMES = [
    pytest.param("skipped", "skipped", "ready", id="skipped"),
    pytest.param("success", "success", "ready", id="success"),
    pytest.param("skipped", "partial", "rematch", id="partial"),
    pytest.param("success", "failed", "rematch", id="failed"),
    pytest.param("failed", "success", "rematch", id="fallback"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("remove_status", "compute_status", "outcome"), _OUTCOMES)
@pytest.mark.parametrize("before", ["recalibrate", "rematch"])
async def test_a_finished_rematch_keeps_a_pending_recalibrate(
    owner_client,
    async_session_factory,
    status_dataset,
    monkeypatch,
    remove_status,
    compute_status,
    outcome,
    before,
):
    """A rematch forced on a batch pending a recalibration ends at
    ``recalibrate`` whatever its outcome; one pending a rematch ends at the
    outcome's status."""
    batch_id = await _batch(async_session_factory, status_dataset, before)
    monkeypatch.setattr(match_controller, "match_remove_batch", _step(remove_status))
    monkeypatch.setattr(match_controller, "match_compute_batch", _step(compute_status))

    resp = await owner_client.post(
        f"/api/match/rematch/batch/{batch_id}", params={"force": True}
    )

    assert resp.status_code == 202, resp.text
    expected = "recalibrate" if before == "recalibrate" else outcome
    assert await _status(async_session_factory, batch_id) == expected


def _flagging_step(async_session_factory, batch_id, status, flag):
    """A compute step that reports ``status``, after setting the batch to
    ``flag``: an edit flagging it while the rematch runs."""

    async def _run(**_):
        async with async_session_factory() as session:
            (await session.get(SampleBatch, batch_id)).status = flag
            await session.commit()
        return await _step(status)()

    return _run


@pytest.mark.asyncio
@pytest.mark.parametrize(("remove_status", "compute_status", "outcome"), _OUTCOMES)
@pytest.mark.parametrize(
    ("before", "flag", "after"),
    [
        pytest.param("rematch", "rematch", "rematch", id="rematch-flagged-rematch"),
        pytest.param(
            "rematch", "recalibrate", "recalibrate", id="rematch-flagged-recalibrate"
        ),
        pytest.param(
            "recalibrate", "rematch", "recalibrate", id="recalibrate-flagged-rematch"
        ),
        pytest.param(
            "recalibrate",
            "recalibrate",
            "recalibrate",
            id="recalibrate-flagged-recalibrate",
        ),
    ],
)
async def test_a_finished_rematch_keeps_a_flag_set_meanwhile(
    owner_client,
    async_session_factory,
    status_dataset,
    monkeypatch,
    remove_status,
    compute_status,
    outcome,
    before,
    flag,
    after,
):
    """An edit that flagged the batch while the rematch ran asked for work
    after the run's matches: whatever the outcome, its flag stays, and a
    recalibration the run still owes is not lowered to it."""
    batch_id = await _batch(async_session_factory, status_dataset, before)
    monkeypatch.setattr(match_controller, "match_remove_batch", _step(remove_status))
    monkeypatch.setattr(
        match_controller,
        "match_compute_batch",
        _flagging_step(async_session_factory, batch_id, compute_status, flag),
    )

    resp = await owner_client.post(
        f"/api/match/rematch/batch/{batch_id}", params={"force": True}
    )

    assert resp.status_code == 202, resp.text
    assert await _status(async_session_factory, batch_id) == after


@pytest.mark.asyncio
async def test_a_failed_rematch_owed_a_recalibration_keeps_it_over_a_rematch_flag(
    owner_client, async_session_factory, status_dataset, monkeypatch
):
    """A rematch forced on a batch pending a recalibration that fails after an
    edit asked for a rematch meanwhile still ends at ``recalibrate``."""
    batch_id = await _batch(async_session_factory, status_dataset, "recalibrate")
    monkeypatch.setattr(
        match_controller,
        "match_remove_batch",
        _failing_removal(async_session_factory, batch_id, flag="rematch"),
    )

    resp = await owner_client.post(
        f"/api/match/rematch/batch/{batch_id}", params={"force": True}
    )

    assert resp.status_code == 202, resp.text
    assert await _status(async_session_factory, batch_id) == "recalibrate"


@pytest.mark.asyncio
async def test_the_outcome_log_says_the_status_the_batch_holds(
    owner_client, async_session_factory, status_dataset, monkeypatch
):
    """A run whose status the batch did not take, because an edit flagged it
    meanwhile, logs the status the batch holds and why, not its own."""
    batch_id = await _batch(async_session_factory, status_dataset, "rematch")
    monkeypatch.setattr(match_controller, "match_remove_batch", _step("success"))
    monkeypatch.setattr(
        match_controller,
        "match_compute_batch",
        _flagging_step(async_session_factory, batch_id, "success", "rematch"),
    )

    with captured_logs("INFO") as records:
        resp = await owner_client.post(f"/api/match/rematch/batch/{batch_id}")

    assert resp.status_code == 202, resp.text
    outcome = [
        r["message"] for r in records if "rematch status: success" in r["message"]
    ]
    assert len(outcome) == 1, outcome
    assert outcome[0].endswith(
        "batch status - rematch (not ready: the batch was flagged while the"
        " rematch ran)."
    )


# ============= Two rematches =============


def _overlapping_step(async_session_factory, owner_client, batch_id, first, second):
    """A compute step that reports ``first`` on its first call, after an edit
    flags the batch ``rematch`` and a second rematch of it is asked for while
    this one runs; on a later call, a second run's, it reports ``second``.

    ``calls`` counts the calls, ``during`` holds the status the batch held
    once the second rematch's request was done."""
    state = {"calls": 0, "during": None}

    async def _run(**_):
        state["calls"] += 1
        if state["calls"] > 1:
            return await _step(second)()
        async with async_session_factory() as session:
            (await session.get(SampleBatch, batch_id)).status = "rematch"
            await session.commit()
        resp = await owner_client.post(f"/api/match/rematch/batch/{batch_id}")
        assert resp.status_code == 202, resp.text
        state["during"] = await _status(async_session_factory, batch_id)
        return await _step(first)()

    return _run, state


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first", "second", "after_second"),
    [
        pytest.param("success", "partial", "rematch", id="success-then-partial"),
        pytest.param("partial", "success", "ready", id="partial-then-success"),
    ],
)
async def test_a_second_rematch_is_locked_out_while_the_first_runs(
    owner_client,
    async_session_factory,
    status_dataset,
    monkeypatch,
    first,
    second,
    after_second,
):
    """An edit that flags the batch while a rematch runs takes its
    ``processing``, but a second rematch asked for then is still locked out:
    it neither runs nor touches the status, and the first run, finishing,
    leaves the edit's flag. Once the first is done, a rematch runs again and
    its outcome lands."""
    batch_id = await _batch(async_session_factory, status_dataset, "rematch")
    step, state = _overlapping_step(
        async_session_factory, owner_client, batch_id, first, second
    )
    monkeypatch.setattr(match_controller, "match_remove_batch", _step("skipped"))
    monkeypatch.setattr(match_controller, "match_compute_batch", step)

    resp = await owner_client.post(f"/api/match/rematch/batch/{batch_id}")

    assert resp.status_code == 202, resp.text
    assert state["calls"] == 1
    assert state["during"] == "rematch"
    assert await _status(async_session_factory, batch_id) == "rematch"

    resp = await owner_client.post(f"/api/match/rematch/batch/{batch_id}")

    assert resp.status_code == 202, resp.text
    assert state["calls"] == 2
    assert await _status(async_session_factory, batch_id) == after_second


# ============= A calibration apply =============


async def _file_in_batches(async_session_factory, ctx, statuses, batch_type=None):
    """A sample file of its own, with one sample item in a batch per status."""
    file_id = gen_id()
    async with async_session_factory() as session:
        session.add(
            SampleFile(
                sample_file_id=file_id,
                filename=f"test-orbion_{file_id}.raw",
                instrument="test-orbion",
                datetime=_NOW_NAIVE,
                datetime_utc=_NOW,
                length=60.0,
                range={"min": 0, "max": 500},
                polarity="+",
            )
        )
        await session.commit()
    batch_ids = [
        await _batch(
            async_session_factory,
            {**ctx, "file_id": file_id},
            status,
            batch_type=batch_type,
        )
        for status in statuses
    ]
    return file_id, batch_ids


class _ApplyFailed(Exception):
    """The error a step of a mocked calibration apply raises."""


#: The steps of the apply after its ``processing`` write that a test can make
#: raise, in the order they run.
_APPLY_STEPS = ["apply", "get_sum_signal", "update_sample_file", "match_remove"]


def _mock_apply_file_work(monkeypatch, during_apply=None, fail_at=None):
    """Mock out the file work of ``calibration_mz_apply``, for any file of
    ``_file_in_batches``.

    The batch lookups and status writes stay real; ``during_apply`` runs where
    the fit is applied, while the batches are held at ``processing``.
    ``fail_at``, one of ``_APPLY_STEPS``, makes that step raise
    ``_ApplyFailed`` (after ``during_apply`` has run). Returns the mock of
    ``match_remove_sample``.
    """

    def _step(name):
        if fail_at == name:
            raise _ApplyFailed(name)

    async def _apply(_fit):
        if during_apply is not None:
            await during_apply()
        _step("apply")

    def _sample_file(filename):
        return SimpleNamespace(
            sample_file_id=filename.removeprefix("test-orbion_").removesuffix(".raw"),
            mz_calibration=None,
            instrument="test-orbion",
            range=None,
            to_dict=dict,
        )

    handler = SimpleNamespace(apply=_apply)
    sum_signal = SimpleNamespace(mz=SimpleNamespace(values=[100.0, 200.0]))
    ctrl = calibration_controller
    monkeypatch.setattr(
        ctrl,
        "fetch_sample_file",
        AsyncMock(side_effect=lambda filename: _sample_file(filename)),
    )
    monkeypatch.setattr(ctrl, "send_progress_user_notification", AsyncMock())
    monkeypatch.setattr(
        ctrl, "get_calibration_handler", MagicMock(return_value=handler)
    )
    monkeypatch.setattr(
        ctrl,
        "get_sum_signal",
        MagicMock(side_effect=lambda _f: _step("get_sum_signal") or sum_signal),
    )
    monkeypatch.setattr(ctrl, "fit_seal_valid", MagicMock(return_value=True))
    monkeypatch.setattr(ctrl, "stamp_quality_verdict", MagicMock(return_value=[]))
    monkeypatch.setattr(ctrl, "carry_acquisition_drift", MagicMock(return_value=False))
    monkeypatch.setattr(
        ctrl,
        "update_sample_file",
        AsyncMock(side_effect=lambda *a, **k: _step("update_sample_file")),
    )
    monkeypatch.setattr(ctrl, "SampleFileUpdate", MagicMock())
    match_remove = AsyncMock(side_effect=lambda **k: _step("match_remove"))
    monkeypatch.setattr(ctrl, "match_remove_sample", match_remove)
    return match_remove


async def _apply_calibration(
    monkeypatch, file_id, during_apply=None, fail_at=None, held_sample_batch_id=None
):
    """Run ``calibration_mz_apply`` on ``file_id`` with the file work mocked out
    (``_mock_apply_file_work``); returns the mock of ``match_remove_sample``."""
    match_remove = _mock_apply_file_work(monkeypatch, during_apply, fail_at)
    await calibration_controller.calibration_mz_apply.__wrapped__(
        fit={"verified": True},
        filename=f"test-orbion_{file_id}.raw",
        held_sample_batch_id=held_sample_batch_id,
        user_id=None,
    )
    return match_remove


@pytest.mark.asyncio
async def test_a_calibration_apply_keeps_a_pending_recalibrate(
    async_session_factory, status_dataset, sample_view, monkeypatch
):
    """Applying a fit to one file of a batch pending a recalibration leaves
    the batch at ``recalibrate``: its other files still owe it. A batch
    without one goes to ``rematch``, as before."""
    file_id, (pending, idle) = await _file_in_batches(
        async_session_factory, status_dataset, ["recalibrate", "ready"]
    )
    seen = {}

    async def _during():
        seen["pending"] = await _status(async_session_factory, pending)

    await _apply_calibration(monkeypatch, file_id, during_apply=_during)

    assert seen["pending"] == "processing"
    assert await _status(async_session_factory, pending) == "recalibrate"
    assert await _status(async_session_factory, idle) == "rematch"


@pytest.mark.asyncio
async def test_a_calibration_apply_keeps_a_recalibrate_set_while_it_ran(
    async_session_factory, status_dataset, sample_view, monkeypatch
):
    """A ``recalibrate`` written over the apply's ``processing`` while it ran
    survives the apply's final ``rematch`` write. It stands for a rematch
    forced from ``recalibrate`` that was running when the apply started, so
    the batch was already at ``processing``, and that finished inside the
    apply's window. No edit can write it there: the ionization-mode update,
    the one edit that sets ``recalibrate``, refuses while a batch it touches
    is ``processing``."""
    file_id, (batch_id,) = await _file_in_batches(
        async_session_factory, status_dataset, ["processing"]
    )

    async def _during():
        await service.update_sample_batch_status(
            sample_batch_ids=[batch_id], status="recalibrate"
        )

    await _apply_calibration(monkeypatch, file_id, during_apply=_during)

    assert await _status(async_session_factory, batch_id) == "recalibrate"


@pytest.mark.asyncio
async def test_a_calibration_apply_flags_a_batch_another_run_holds(
    async_session_factory, status_dataset, sample_view, monkeypatch
):
    """A batch already at ``processing`` when an apply on its own starts (a
    forced rematch holds it) is flagged ``rematch`` by the apply: the file's
    matches are gone, and the rematch's own final write goes only over
    ``processing``, so it keeps the flag."""
    file_id, (batch_id,) = await _file_in_batches(
        async_session_factory, status_dataset, ["processing"]
    )

    await _apply_calibration(monkeypatch, file_id)

    assert await _status(async_session_factory, batch_id) == "rematch"


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_at", [None, "apply"])
async def test_a_calibration_apply_leaves_the_batch_its_caller_holds(
    async_session_factory, status_dataset, sample_view, monkeypatch, fail_at
):
    """An apply told which batch its caller holds (a batch **Recalibrate**)
    leaves that batch at ``processing``, whether it ends or raises: the
    caller ends the hold. It still removes the matches of that batch's
    sample. Every other batch of the file is written as without it, one held
    by another run included."""
    file_id, (held, pending, idle, other_run) = await _file_in_batches(
        async_session_factory,
        status_dataset,
        ["processing", "recalibrate", "ready", "processing"],
    )
    seen = {}

    async def _during():
        seen["pending"] = await _status(async_session_factory, pending)
        seen["idle"] = await _status(async_session_factory, idle)

    if fail_at is None:
        match_remove = await _apply_calibration(
            monkeypatch, file_id, during_apply=_during, held_sample_batch_id=held
        )
        after = {"pending": "recalibrate", "idle": "rematch", "other_run": "rematch"}
        async with async_session_factory() as session:
            held_items = (
                await session.scalars(
                    select(SampleItem.sample_item_id).where(
                        SampleItem.sample_batch_id == held
                    )
                )
            ).all()
        removed = {c.kwargs["sample_item_id"] for c in match_remove.await_args_list}
        assert set(held_items) <= removed
    else:
        with pytest.raises(_ApplyFailed):
            await _apply_calibration(
                monkeypatch,
                file_id,
                during_apply=_during,
                fail_at=fail_at,
                held_sample_batch_id=held,
            )
        after = {
            "pending": "recalibrate",
            "idle": "rematch",
            "other_run": "processing",
        }

    assert seen == {"pending": "processing", "idle": "processing"}
    assert await _status(async_session_factory, held) == "processing"
    assert {
        "pending": await _status(async_session_factory, pending),
        "idle": await _status(async_session_factory, idle),
        "other_run": await _status(async_session_factory, other_run),
    } == after


@pytest.mark.asyncio
@pytest.mark.parametrize("during", ["rematch", "processing"])
async def test_a_calibration_apply_leaves_an_acquisition_batch_alone(
    async_session_factory, status_dataset, sample_view, monkeypatch, during
):
    """The apply never holds an ACQUISITION batch, so it never writes its
    status, not even to restore a ``recalibrate`` it read at the start. A
    batch **Recalibrate** finishing (``rematch``) or a forced rematch holding
    it (``processing``) while the apply ran keeps what it wrote."""
    file_id, (batch_id,) = await _file_in_batches(
        async_session_factory,
        status_dataset,
        ["recalibrate"],
        batch_type="ACQUISITION",
    )
    seen = {}

    async def _during():
        seen["start"] = await _status(async_session_factory, batch_id)
        await service.update_sample_batch_status(
            sample_batch_ids=[batch_id], status=during
        )

    await _apply_calibration(monkeypatch, file_id, during_apply=_during)

    assert seen["start"] == "recalibrate"
    assert await _status(async_session_factory, batch_id) == during


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_at", _APPLY_STEPS)
async def test_a_failed_calibration_apply_releases_its_batches(
    async_session_factory, status_dataset, sample_view, monkeypatch, fail_at
):
    """An apply that raises after its ``processing`` write puts each batch it
    held back: one pending a recalibration at ``recalibrate``, any other at
    ``rematch``, since the file's axis and matches may already have changed.
    The apply's own error propagates."""
    file_id, (pending, idle) = await _file_in_batches(
        async_session_factory, status_dataset, ["recalibrate", "ready"]
    )
    seen = {}

    async def _during():
        seen["pending"] = await _status(async_session_factory, pending)
        seen["idle"] = await _status(async_session_factory, idle)

    with pytest.raises(_ApplyFailed):
        await _apply_calibration(
            monkeypatch, file_id, during_apply=_during, fail_at=fail_at
        )

    assert seen == {"pending": "processing", "idle": "processing"}
    assert await _status(async_session_factory, pending) == "recalibrate"
    assert await _status(async_session_factory, idle) == "rematch"


@pytest.mark.asyncio
async def test_a_cancelled_calibration_apply_releases_its_batches(
    async_session_factory, status_dataset, sample_view, monkeypatch
):
    """A cancelled apply releases the batches it held as a failed one does.

    The app runs a background task inside the http middlewares' anyio task
    group, whose cancellation is level-triggered: every later await of the
    cancelled task is cancelled too, the release's writes included unless
    they are shielded. So the apply is cancelled through a real anyio scope,
    not by raising ``CancelledError``, which only the first await sees."""
    file_id, (pending, idle) = await _file_in_batches(
        async_session_factory, status_dataset, ["recalibrate", "ready"]
    )
    applying = asyncio.Event()

    async def _during():
        applying.set()
        await asyncio.Event().wait()

    before = asyncio.all_tasks()
    async with anyio.create_task_group() as tg:
        tg.start_soon(
            functools.partial(
                _apply_calibration, monkeypatch, file_id, during_apply=_during
            )
        )
        await applying.wait()
        tg.cancel_scope.cancel()

    # The shielded writes run on past the cancelled task: wait for them
    await asyncio.gather(*(asyncio.all_tasks() - before - {asyncio.current_task()}))
    assert await _status_after_cancel(async_session_factory, pending) == "recalibrate"
    assert await _status_after_cancel(async_session_factory, idle) == "rematch"


async def _status_after_cancel(async_session_factory, batch_id):
    """``_status``, read once more when the first read meets a pooled
    connection the cancel tore down (``InterfaceError: connection is
    closed``)."""
    try:
        return await _status(async_session_factory, batch_id)
    except DBAPIError:
        return await _status(async_session_factory, batch_id)


@pytest.mark.asyncio
async def test_a_failed_calibration_apply_leaves_a_batch_held_by_another_run(
    async_session_factory, status_dataset, sample_view, monkeypatch
):
    """A batch already at ``processing`` when the apply started is held by
    another run, a batch **Recalibrate** applying each of its files or a
    forced rematch. The failed apply leaves it to that run to release."""
    file_id, (held,) = await _file_in_batches(
        async_session_factory, status_dataset, ["processing"]
    )

    with pytest.raises(_ApplyFailed):
        await _apply_calibration(monkeypatch, file_id, fail_at="apply")

    assert await _status(async_session_factory, held) == "processing"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "during"), [("recalibrate", "rematch"), ("ready", "ready")]
)
async def test_a_failed_calibration_apply_keeps_a_status_set_while_it_ran(
    async_session_factory, status_dataset, sample_view, monkeypatch, before, during
):
    """A status written over the apply's ``processing`` while it ran is not
    the apply's hold: the release leaves it, whether the batch waited on a
    recalibration or not."""
    file_id, (batch_id,) = await _file_in_batches(
        async_session_factory, status_dataset, [before]
    )

    async def _during():
        await service.update_sample_batch_status(
            sample_batch_ids=[batch_id], status=during
        )

    with pytest.raises(_ApplyFailed):
        await _apply_calibration(
            monkeypatch, file_id, during_apply=_during, fail_at="apply"
        )

    assert await _status(async_session_factory, batch_id) == during


@pytest.mark.asyncio
async def test_a_failed_calibration_apply_leaves_an_acquisition_batch_alone(
    async_session_factory, status_dataset, sample_view, monkeypatch
):
    """The apply never holds an ACQUISITION batch, so its release does not
    write one either, not even the ``recalibrate`` it read at the start."""
    file_id, (batch_id,) = await _file_in_batches(
        async_session_factory,
        status_dataset,
        ["recalibrate"],
        batch_type="ACQUISITION",
    )

    async def _during():
        await service.update_sample_batch_status(
            sample_batch_ids=[batch_id], status="processing"
        )

    with pytest.raises(_ApplyFailed):
        await _apply_calibration(
            monkeypatch, file_id, during_apply=_during, fail_at="apply"
        )

    assert await _status(async_session_factory, batch_id) == "processing"


@pytest.mark.asyncio
async def test_a_failed_release_still_raises_the_apply_error(
    async_session_factory, status_dataset, sample_view, monkeypatch
):
    """When releasing the batches fails too, the failure is logged and the
    apply's own error is the one raised."""
    file_id, (batch_id,) = await _file_in_batches(
        async_session_factory, status_dataset, ["ready"]
    )
    real_update = calibration_controller.update_sample_batch_status

    async def _update(**kwargs):
        if kwargs["status"] != "processing":
            raise RuntimeError("database gone")
        return await real_update(**kwargs)

    monkeypatch.setattr(calibration_controller, "update_sample_batch_status", _update)

    with captured_logs("ERROR") as records:
        with pytest.raises(_ApplyFailed):
            await _apply_calibration(monkeypatch, file_id, fail_at="apply")

    assert await _status(async_session_factory, batch_id) == "processing"
    assert any("database gone" in r["message"] for r in records)


#: Which of two concurrent applies a task belongs to, for the mocks they share
_WHO = contextvars.ContextVar("who", default=None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "after"), [("ready", "rematch"), ("recalibrate", "recalibrate")]
)
async def test_two_applies_that_both_read_a_batch_free_release_it_once(
    async_session_factory, status_dataset, sample_view, monkeypatch, before, after
):
    """Two applies on one file both read its batch free, before either writes
    ``processing``. The one whose write changed no row did not take the
    batch: when it raises, it leaves the batch at ``processing`` for the
    other, which is still applying, and does not write back the
    ``recalibrate`` it read. The other ends the hold as usual."""
    file_id, (batch_id,) = await _file_in_batches(
        async_session_factory, status_dataset, [before]
    )
    ctrl = calibration_controller
    real_fetch = ctrl.fetch_affected_sample_data
    real_update = ctrl.update_sample_batch_status
    reads = []
    both_read = asyncio.Event()
    winner_claimed = asyncio.Event()
    loser_done = asyncio.Event()
    claims = {}
    seen = {}

    async def _fetch(**kwargs):
        affected = await real_fetch(**kwargs)
        reads.append([b.status for b in affected.affected_sample_batches])
        if len(reads) == 2:
            both_read.set()
        await both_read.wait()
        return affected

    async def _update(**kwargs):
        if kwargs["status"] != "processing":
            return await real_update(**kwargs)
        # The winner's write goes first, the loser's after it
        if _WHO.get() == "loser":
            await winner_claimed.wait()
        result = await real_update(**kwargs)
        claims[_WHO.get()] = result["data"]["updated_batch_ids"]
        winner_claimed.set()
        return result

    async def _during():
        if _WHO.get() == "loser":
            raise _ApplyFailed("loser")
        await loser_done.wait()
        seen["after_loser"] = await _status(async_session_factory, batch_id)

    _mock_apply_file_work(monkeypatch, during_apply=_during)
    monkeypatch.setattr(ctrl, "fetch_affected_sample_data", _fetch)
    monkeypatch.setattr(ctrl, "update_sample_batch_status", _update)

    async def _run(who):
        _WHO.set(who)
        try:
            await ctrl.calibration_mz_apply.__wrapped__(
                fit={"verified": True},
                filename=f"test-orbion_{file_id}.raw",
                user_id=None,
            )
        finally:
            if who == "loser":
                loser_done.set()

    winner, loser = await asyncio.gather(
        _run("winner"), _run("loser"), return_exceptions=True
    )

    assert winner is None
    assert isinstance(loser, _ApplyFailed)
    assert reads == [[before], [before]]
    assert claims == {"winner": [batch_id], "loser": []}
    assert seen["after_loser"] == "processing"
    assert await _status(async_session_factory, batch_id) == after


@pytest.mark.asyncio
@pytest.mark.parametrize("before", ["ready", "recalibrate"])
async def test_a_failed_apply_leaves_a_batch_taken_between_its_read_and_its_write(
    async_session_factory, status_dataset, sample_view, monkeypatch, before
):
    """Another run takes the batch after the apply read it free and before
    its ``processing`` write: the write changes no row, so the apply never
    held the batch, and raising does not release it."""
    file_id, (batch_id,) = await _file_in_batches(
        async_session_factory, status_dataset, [before]
    )
    real_fetch = calibration_controller.fetch_affected_sample_data

    async def _fetch(**kwargs):
        affected = await real_fetch(**kwargs)
        # The other run's hold, taken after this apply's read
        await service.update_sample_batch_status(
            sample_batch_ids=[batch_id], status="processing"
        )
        return affected

    monkeypatch.setattr(calibration_controller, "fetch_affected_sample_data", _fetch)

    with pytest.raises(_ApplyFailed):
        await _apply_calibration(monkeypatch, file_id, fail_at="apply")

    assert await _status(async_session_factory, batch_id) == "processing"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "after"), [("ready", "rematch"), ("recalibrate", "recalibrate")]
)
async def test_an_apply_cancelled_after_its_hold_commits_releases_it(
    async_session_factory, status_dataset, sample_view, monkeypatch, before, after
):
    """The ``processing`` write commits, then awaits its select and its emit:
    a cancel there, before the fit is applied, releases what the write took,
    once the shielded claim has ended. The cancel goes through a real anyio
    scope, as the app's http middlewares' task group cancels a background
    task."""
    file_id, (batch_id,) = await _file_in_batches(
        async_session_factory, status_dataset, [before]
    )
    applied = []

    async def _during():
        applied.append(None)

    real_emit = service.emit_record_updated
    holding = asyncio.Event()
    go_on = asyncio.Event()

    async def _emit(**kwargs):
        if kwargs["record"]["status"] == "processing":
            holding.set()
            await go_on.wait()
        return await real_emit(**kwargs)

    monkeypatch.setattr(service, "emit_record_updated", _emit)
    tasks_before = asyncio.all_tasks()
    async with anyio.create_task_group() as tg:
        tg.start_soon(
            functools.partial(
                _apply_calibration, monkeypatch, file_id, during_apply=_during
            )
        )
        await holding.wait()
        assert await _status(async_session_factory, batch_id) == "processing"
        tg.cancel_scope.cancel()
    go_on.set()

    # The shielded writes run on past the cancelled task: wait for them
    await asyncio.gather(
        *(asyncio.all_tasks() - tasks_before - {asyncio.current_task()})
    )

    assert applied == []
    assert await _status_after_cancel(async_session_factory, batch_id) == after


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "after"), [("ready", "rematch"), ("recalibrate", "recalibrate")]
)
async def test_an_apply_whose_claim_raises_after_its_commit_releases_it(
    async_session_factory, status_dataset, sample_view, monkeypatch, before, after
):
    """A ``processing`` write that raises in its emit has committed: the apply
    cannot tell what it took, so it releases every batch it read free, and
    raises the write's error. It applies nothing."""
    file_id, (batch_id,) = await _file_in_batches(
        async_session_factory, status_dataset, [before]
    )
    applied = []

    async def _during():
        applied.append(None)

    async def _emit(**_):
        raise _ApplyFailed("emit")

    monkeypatch.setattr(service, "emit_record_updated", _emit)
    real_update = calibration_controller.update_sample_batch_status

    async def _update(**kwargs):
        if kwargs.get("only_over") == ["processing"]:
            # The release: its own emit stays quiet
            monkeypatch.setattr(service, "emit_record_updated", AsyncMock())
        return await real_update(**kwargs)

    monkeypatch.setattr(calibration_controller, "update_sample_batch_status", _update)

    # The status service's decorator raises it as an ``ApiException``
    with pytest.raises(ApiException):
        await _apply_calibration(monkeypatch, file_id, during_apply=_during)

    assert applied == []
    assert await _status(async_session_factory, batch_id) == after


# ============= A batch recalibration =============


async def _recalibrate_batch(
    monkeypatch, batch_id, result=None, error=None, during=None
):
    """Run ``calibration_mz_calibrate_batch`` on ``batch_id`` with the per-sample
    work mocked out: it runs ``during``, then returns ``result`` or raises
    ``error``.

    The batch lookups and status writes are real."""

    async def _calibrate_samples(**_):
        if during is not None:
            await during()
        if error is not None:
            raise error
        return result

    monkeypatch.setattr(
        calibration_controller, "calibration_mz_calibrate_samples", _calibrate_samples
    )
    await calibration_controller.calibration_mz_calibrate_batch.__wrapped__(
        sample_batch_id=batch_id,
        mz_calibration_params=MagicMock(),
        user_id=None,
    )


def _warning(failed, below_bar):
    """The warning ``calibration_mz_calibrate_samples`` raises for a run with
    ``failed`` samples not re-fitted and ``below_bar`` below the quality bar."""
    return ApiException(
        user_message="Some samples did not calibrate",
        tech_message={
            "summary": {
                "failed": failed,
                "below_bar": below_bar,
                "total": failed + below_bar + 1,
            },
            "_notification_data": {"affected_sample_batch_ids": []},
        },
        status_code=200,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "error", "after"),
    [
        pytest.param(
            "recalibrate",
            ApiException("failed", {"error_id": "x"}, 500),
            "recalibrate",
            id="recalibrate-error",
        ),
        pytest.param(
            "recalibrate", _warning(failed=1, below_bar=0), "recalibrate", id="failed"
        ),
        pytest.param(
            "ready",
            ApiException("failed", {"error_id": "x"}, 500),
            "rematch",
            id="ready-error",
        ),
    ],
)
async def test_a_failed_batch_recalibration_keeps_the_recalibrate_it_owes(
    async_session_factory,
    status_dataset,
    sample_view,
    monkeypatch,
    before,
    error,
    after,
):
    """A batch **Recalibrate** that raises leaves a batch that waited on a
    recalibration at ``recalibrate`` when some sample was not re-fitted, so a
    refresh cannot clear it; a batch that waited on nothing goes to
    ``rematch``. One whose every sample was re-fitted, some below the quality
    bar, did the recalibration: the files the warning names say so
    (``test_a_failed_batch_recalibration_lowers_the_batches_it_re_fitted``)."""
    batch_id = await _batch(async_session_factory, status_dataset, before)

    with pytest.raises(ApiException):
        await _recalibrate_batch(monkeypatch, batch_id, error=error)

    assert await _status(async_session_factory, batch_id) == after


@pytest.mark.asyncio
async def test_a_batch_recalibration_keeps_another_batch_pending_recalibrate(
    async_session_factory, status_dataset, sample_view, monkeypatch
):
    """Recalibrating a batch clears its own ``recalibrate`` to ``rematch``, and
    flags ``rematch`` on the other batches with a sample of a re-fitted file,
    but one of those waiting on a recalibration keeps it when the run names
    no file of it as re-fitted. One whose every file the run re-fitted owes
    it no more
    (``test_a_batch_recalibration_lowers_another_batch_it_re_fitted_every_file_of``)."""
    _file_id, (recalibrated, pending, idle) = await _file_in_batches(
        async_session_factory,
        status_dataset,
        ["recalibrate", "recalibrate", "ready"],
    )
    result = {
        "message": "done",
        "_notification_data": {
            "affected_sample_batch_ids": [recalibrated, pending, idle],
        },
    }

    await _recalibrate_batch(monkeypatch, recalibrated, result=result)

    assert await _status(async_session_factory, recalibrated) == "rematch"
    assert await _status(async_session_factory, pending) == "recalibrate"
    assert await _status(async_session_factory, idle) == "rematch"


@pytest.mark.asyncio
async def test_a_batch_recalibration_keeps_a_recalibrate_set_while_it_ran(
    async_session_factory, status_dataset, sample_view, monkeypatch
):
    """A ``recalibrate`` written over the recalibrated batch's ``processing``
    while its samples were calibrated asked for a recalibration after this
    one, so the run's final ``rematch`` write keeps it."""
    batch_id = await _batch(async_session_factory, status_dataset, "ready")
    seen = {}

    async def _during():
        seen["start"] = await _status(async_session_factory, batch_id)
        await service.update_sample_batch_status(
            sample_batch_ids=[batch_id], status="recalibrate"
        )

    result = {
        "message": "done",
        "_notification_data": {"affected_sample_batch_ids": [batch_id]},
    }
    await _recalibrate_batch(monkeypatch, batch_id, result=result, during=_during)

    assert seen["start"] == "processing"
    assert await _status(async_session_factory, batch_id) == "recalibrate"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "error"),
    [
        pytest.param("ready", _warning(failed=1, below_bar=0), id="ready-failed"),
        pytest.param(
            "ready", ApiException("failed", {"error_id": "x"}, 500), id="ready-error"
        ),
    ],
)
async def test_a_failed_batch_recalibration_keeps_a_recalibrate_set_while_it_ran(
    async_session_factory, status_dataset, sample_view, monkeypatch, before, error
):
    """A ``recalibrate`` written over the batch's ``processing`` while a batch
    **Recalibrate** went on asked for a recalibration after this one, so the
    failed run's ``rematch`` write keeps it, as the finished run's does."""
    batch_id = await _batch(async_session_factory, status_dataset, before)
    seen = {}

    async def _during():
        seen["start"] = await _status(async_session_factory, batch_id)
        await service.update_sample_batch_status(
            sample_batch_ids=[batch_id], status="recalibrate"
        )

    with pytest.raises(ApiException):
        await _recalibrate_batch(monkeypatch, batch_id, error=error, during=_during)

    assert seen["start"] == "processing"
    assert await _status(async_session_factory, batch_id) == "recalibrate"


async def _add_item(async_session_factory, batch_id, file_id):
    """One more sample item, of ``file_id``, in ``batch_id``."""
    async with async_session_factory() as session:
        session.add(
            SampleItem(
                sample_item_id=gen_id(),
                sample_batch_id=batch_id,
                sample_file_id=file_id,
                sample_item_name="Status Item",
                sample_item_type="SAMPLE",
                sample_item_attributes={},
                polarity="+",
                tic=1000.0,
                t0=0.0,
                t1=60.0,
                sample_item_utc_created=_NOW,
            )
        )
        await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("before", ["ready", "recalibrate"])
async def test_a_batch_recalibration_holds_its_batch_until_it_ends(
    async_session_factory, status_dataset, sample_view, monkeypatch, before
):
    """A batch **Recalibrate** runs the real per-sample calibration and apply
    of each of its files, with only the fit and the file work mocked. Its
    batch stays at ``processing`` after the first file's apply, so a second
    **Recalibrate** started then is locked out, and reads ``rematch`` when
    the run ends. Another batch that shares a file and waits on a
    recalibration keeps ``recalibrate``: its sample has no ionization mode,
    so no fit covers it."""
    first_file, (batch_id, sharing) = await _file_in_batches(
        async_session_factory, status_dataset, [before, "recalibrate"]
    )
    second_file, _ = await _file_in_batches(async_session_factory, status_dataset, [])
    await _add_item(async_session_factory, batch_id, second_file)
    ctrl = calibration_controller
    monkeypatch.setattr(ctrl, "move_to_current_versions", AsyncMock())
    seen = []

    async def _fit(**_):
        # Each file is fitted before it is applied: at the second fit, the
        # first file's apply has returned and the next has not begun. The
        # second run is asked for once: one that was let in fits files too.
        status = await _status(async_session_factory, batch_id)
        if len(seen) == 1:
            seen.append((status, "asking"))
            second_run = await ctrl.calibration_mz_calibrate_batch.__wrapped__(
                sample_batch_id=batch_id,
                mz_calibration_params=MagicMock(),
                user_id=None,
            )
            seen[1] = (status, second_run["status"])
        elif not seen:
            seen.append((status, None))
        return {"data": {"fit": {"verified": True}}}

    monkeypatch.setattr(ctrl, "calibration_mz_fit", _fit)
    match_remove = _mock_apply_file_work(monkeypatch)

    await ctrl.calibration_mz_calibrate_batch.__wrapped__(
        sample_batch_id=batch_id,
        mz_calibration_params=MagicMock(),
        user_id=None,
    )

    assert seen == [("processing", None), ("processing", "locked")]
    # Both files were applied: the second run, locked out, applied none.
    assert match_remove.await_count == 3
    assert await _status(async_session_factory, batch_id) == "rematch"
    assert await _status(async_session_factory, sharing) == "recalibrate"


class _FitFailed(Exception):
    """An error a mocked fit raises that is not an ``ApiException``."""


async def _two_file_batch(async_session_factory, ctx, before):
    """A batch at ``before`` with one sample item in each of two files."""
    first_file, (batch_id,) = await _file_in_batches(
        async_session_factory, ctx, [before]
    )
    second_file, _ = await _file_in_batches(async_session_factory, ctx, [])
    await _add_item(async_session_factory, batch_id, second_file)
    return batch_id


def _mock_fits(monkeypatch, at, during):
    """Mock ``calibration_mz_fit`` and the apply's file work; returns the
    statuses the fits saw.

    At the fit of file number ``at`` (0 or 1), ``during`` runs first; every
    fit returns a verified fit.
    """
    ctrl = calibration_controller
    monkeypatch.setattr(ctrl, "move_to_current_versions", AsyncMock())
    calls = []

    async def _fit(**_):
        calls.append(None)
        if len(calls) - 1 == at:
            await during()
        return {"data": {"fit": {"verified": True}}}

    monkeypatch.setattr(ctrl, "calibration_mz_fit", _fit)
    _mock_apply_file_work(monkeypatch)
    return calls


async def _run_batch_recalibration(batch_id):
    await calibration_controller.calibration_mz_calibrate_batch.__wrapped__(
        sample_batch_id=batch_id,
        mz_calibration_params=MagicMock(),
        user_id=None,
    )


async def _cancel_batch_recalibration_at(monkeypatch, batch_id, at):
    """Run a batch **Recalibrate** of ``batch_id`` in a real anyio task group
    and cancel the group's scope while file number ``at`` is being fitted;
    returns once the shielded release has run."""
    fitting = asyncio.Event()

    async def _hang():
        fitting.set()
        await asyncio.Event().wait()

    _mock_fits(monkeypatch, at=at, during=_hang)
    before = asyncio.all_tasks()
    async with anyio.create_task_group() as tg:
        tg.start_soon(_run_batch_recalibration, batch_id)
        await fitting.wait()
        tg.cancel_scope.cancel()

    # The shielded writes run on past the cancelled task: wait for them
    await asyncio.gather(*(asyncio.all_tasks() - before - {asyncio.current_task()}))


@pytest.mark.asyncio
@pytest.mark.parametrize("at", [0, 1], ids=["first-file", "second-file"])
@pytest.mark.parametrize(
    ("before", "after"), [("ready", "rematch"), ("recalibrate", "recalibrate")]
)
async def test_a_cancelled_batch_recalibration_releases_its_batch(
    async_session_factory, status_dataset, sample_view, monkeypatch, at, before, after
):
    """A batch **Recalibrate** cancelled while a file is fitted releases its
    batch: back to ``recalibrate`` when it waited on one, else to
    ``rematch``, since the files applied before the cancel have new axes.

    The cancel goes through a real anyio scope, as the app's http
    middlewares' task group cancels a background task: level-triggered, so
    an unshielded release would be cancelled in turn."""
    batch_id = await _two_file_batch(async_session_factory, status_dataset, before)

    await _cancel_batch_recalibration_at(monkeypatch, batch_id, at)

    assert await _status_after_cancel(async_session_factory, batch_id) == after


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "after"), [("ready", "rematch"), ("recalibrate", "recalibrate")]
)
async def test_a_batch_recalibration_cancelled_after_its_hold_commits_releases_it(
    async_session_factory, status_dataset, sample_view, monkeypatch, before, after
):
    """The ``processing`` write commits, then awaits its select and its emit:
    a cancel there, before any file is fitted, releases the batch too, once
    the shielded claim has ended."""
    batch_id = await _two_file_batch(async_session_factory, status_dataset, before)
    fits = _mock_fits(monkeypatch, at=None, during=None)
    real_emit = service.emit_record_updated
    holding = asyncio.Event()
    go_on = asyncio.Event()

    async def _emit(**kwargs):
        if kwargs["record"]["status"] == "processing":
            holding.set()
            await go_on.wait()
        return await real_emit(**kwargs)

    monkeypatch.setattr(service, "emit_record_updated", _emit)
    tasks_before = asyncio.all_tasks()
    async with anyio.create_task_group() as tg:
        tg.start_soon(_run_batch_recalibration, batch_id)
        await holding.wait()
        assert await _status(async_session_factory, batch_id) == "processing"
        tg.cancel_scope.cancel()
    go_on.set()

    # The shielded writes run on past the cancelled task: wait for them
    await asyncio.gather(
        *(asyncio.all_tasks() - tasks_before - {asyncio.current_task()})
    )

    assert fits == []
    assert await _status_after_cancel(async_session_factory, batch_id) == after


def _failing_last_write(monkeypatch):
    """Make the route's last status write, its unguarded ``rematch``, raise
    ``_FitFailed``; the release's writes, ``only_over``, stay real."""
    real_update = calibration_controller.update_sample_batch_status

    async def _update(**kwargs):
        if kwargs["status"] == "rematch" and kwargs.get("only_over") is None:
            raise _FitFailed("last write")
        return await real_update(**kwargs)

    monkeypatch.setattr(calibration_controller, "update_sample_batch_status", _update)


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["samples", "last-write"])
@pytest.mark.parametrize(
    ("before", "after"), [("ready", "rematch"), ("recalibrate", "recalibrate")]
)
async def test_a_batch_recalibration_that_raises_releases_its_batch(
    async_session_factory,
    status_dataset,
    sample_view,
    monkeypatch,
    source,
    before,
    after,
):
    """An error that is not an ``ApiException`` releases the batch as a cancel
    does, and is the error the run raises: one from the per-sample work (a
    file's own errors reach the route as ``ApiException``, so it is raised
    by the per-sample call), or one from the route's last status write."""
    batch_id = await _batch(async_session_factory, status_dataset, before)
    if source == "samples":
        error, result = _FitFailed("per-sample work"), None
    else:
        _failing_last_write(monkeypatch)
        error = None
        result = {
            "message": "done",
            "_notification_data": {"affected_sample_batch_ids": [batch_id]},
        }

    with pytest.raises(_FitFailed):
        await _recalibrate_batch(monkeypatch, batch_id, result=result, error=error)

    assert await _status(async_session_factory, batch_id) == after


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True], ids=["error", "cancel"])
async def test_a_released_batch_recalibration_keeps_a_recalibrate_set_while_it_ran(
    async_session_factory, status_dataset, sample_view, monkeypatch, cancel
):
    """A ``recalibrate`` written over the batch's ``processing`` while the run
    went on asked for a recalibration after this one: the release writes only
    over ``processing``, so it stays."""
    batch_id = await _two_file_batch(async_session_factory, status_dataset, "ready")
    seen = {}

    async def _flag():
        seen["start"] = await _status(async_session_factory, batch_id)
        await service.update_sample_batch_status(
            sample_batch_ids=[batch_id], status="recalibrate"
        )

    if cancel:
        fitting = asyncio.Event()

        async def _during():
            await _flag()
            fitting.set()
            await asyncio.Event().wait()

        _mock_fits(monkeypatch, at=1, during=_during)
        before = asyncio.all_tasks()
        async with anyio.create_task_group() as tg:
            tg.start_soon(_run_batch_recalibration, batch_id)
            await fitting.wait()
            tg.cancel_scope.cancel()
        await asyncio.gather(*(asyncio.all_tasks() - before - {asyncio.current_task()}))
    else:
        with pytest.raises(_FitFailed):
            await _recalibrate_batch(
                monkeypatch, batch_id, error=_FitFailed("second"), during=_flag
            )

    assert seen["start"] == "processing"
    assert await _status_after_cancel(async_session_factory, batch_id) == "recalibrate"


@pytest.mark.asyncio
async def test_a_failed_release_still_raises_the_batch_recalibration_error(
    async_session_factory, status_dataset, sample_view, monkeypatch
):
    """When releasing the batch fails too, the failure is logged and the run's
    own error is the one raised."""
    batch_id = await _batch(async_session_factory, status_dataset, "ready")
    real_update = calibration_controller.update_sample_batch_status

    async def _update(**kwargs):
        if kwargs.get("only_over") == ["processing"]:
            raise RuntimeError("database gone")
        return await real_update(**kwargs)

    monkeypatch.setattr(calibration_controller, "update_sample_batch_status", _update)

    with captured_logs("ERROR") as records:
        with pytest.raises(_FitFailed):
            await _recalibrate_batch(monkeypatch, batch_id, error=_FitFailed("x"))

    assert await _status(async_session_factory, batch_id) == "processing"
    assert any(
        "database gone" in r["message"] and "batch" in r["message"] for r in records
    )


@pytest.mark.asyncio
async def test_a_failed_batch_recalibration_is_released_once(
    async_session_factory, status_dataset, sample_view, monkeypatch
):
    """An ``ApiException`` from the per-sample work ends the hold with its own
    write; the release does not run after it, so it cannot take back a
    ``processing`` another run claimed once the batch was free."""
    batch_id = await _batch(async_session_factory, status_dataset, "ready")
    real_update = calibration_controller.update_sample_batch_status
    writes = []

    async def _update(**kwargs):
        writes.append((kwargs["status"], kwargs.get("only_over")))
        return await real_update(**kwargs)

    monkeypatch.setattr(calibration_controller, "update_sample_batch_status", _update)

    with pytest.raises(ApiException):
        await _recalibrate_batch(
            monkeypatch, batch_id, error=ApiException("failed", {"error_id": "x"}, 500)
        )

    claimable = ["ready", "rematch", "recalibrate"]
    assert writes == [("processing", claimable), ("rematch", None)]
    assert await _status(async_session_factory, batch_id) == "rematch"


def _count_batch_runs(monkeypatch, batch_id, wait_for=None):
    """Mock the per-sample work of a batch **Recalibrate**; returns a list
    with one entry for each run that got that far.

    With ``wait_for``, each such run waits on it first (five seconds at most),
    so the run that gets in cannot end before another has claimed."""
    runs = []

    async def _calibrate_samples(**_):
        runs.append(None)
        if wait_for is not None:
            try:
                await asyncio.wait_for(wait_for.wait(), timeout=5)
            except TimeoutError:
                pass
        return {
            "message": "done",
            "_notification_data": {"affected_sample_batch_ids": [batch_id]},
        }

    monkeypatch.setattr(
        calibration_controller, "calibration_mz_calibrate_samples", _calibrate_samples
    )
    return runs


@pytest.mark.asyncio
@pytest.mark.parametrize("before", ["ready", "rematch", "recalibrate"])
async def test_two_batch_recalibrations_that_both_read_the_batch_free_run_once(
    async_session_factory, status_dataset, sample_view, monkeypatch, before
):
    """Two batch **Recalibrate** runs of one batch that both read it before
    either claims it: the claim is one conditional write, so exactly one
    runs and the other answers ``locked``. The run that gets in waits until
    the other has answered, so it cannot end and free the batch first."""
    batch_id = await _batch(async_session_factory, status_dataset, before)
    real_fetch = calibration_controller.fetch_sample_batch
    reads = []
    both_read = asyncio.Event()

    async def _fetch(sample_batch_id):
        batch = await real_fetch(sample_batch_id)
        reads.append(batch.status)
        if len(reads) == 2:
            both_read.set()
        await both_read.wait()
        return batch

    monkeypatch.setattr(calibration_controller, "fetch_sample_batch", _fetch)
    one_answered = asyncio.Event()
    runs = _count_batch_runs(monkeypatch, batch_id, wait_for=one_answered)

    async def _run():
        try:
            return (
                await calibration_controller.calibration_mz_calibrate_batch.__wrapped__(
                    sample_batch_id=batch_id,
                    mz_calibration_params=MagicMock(),
                    user_id=None,
                )
            )
        finally:
            one_answered.set()

    results = await asyncio.gather(_run(), _run())

    assert reads == [before, before]
    assert sorted(r["status"] for r in results) == ["locked", "success"]
    assert len(runs) == 1
    assert await _status(async_session_factory, batch_id) == "rematch"


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True], ids=["answer", "cancel"])
async def test_a_batch_recalibration_that_loses_its_claim_leaves_the_winner_hold(
    async_session_factory, status_dataset, sample_view, monkeypatch, cancel
):
    """Another run claims the batch after this one read it free: this one's
    claim changes no row, so it answers ``locked`` and runs nothing. One
    cancelled while that claim is under way (here in its emit, after the
    commit) releases nothing either: a release would write over the other
    run's ``processing`` and show the batch as free while that run goes on."""
    batch_id = await _batch(async_session_factory, status_dataset, "ready")
    real_fetch = calibration_controller.fetch_sample_batch

    async def _fetch(sample_batch_id):
        batch = await real_fetch(sample_batch_id)
        # The other run's claim, made after this run's check
        await service.update_sample_batch_status(
            sample_batch_ids=[sample_batch_id], status="processing"
        )
        return batch

    monkeypatch.setattr(calibration_controller, "fetch_sample_batch", _fetch)
    runs = _count_batch_runs(monkeypatch, batch_id)

    if cancel:
        real_emit = service.emit_record_updated
        claiming = asyncio.Event()
        go_on = asyncio.Event()

        async def _emit(**kwargs):
            claiming.set()
            await go_on.wait()
            return await real_emit(**kwargs)

        monkeypatch.setattr(service, "emit_record_updated", _emit)
        tasks_before = asyncio.all_tasks()
        async with anyio.create_task_group() as tg:
            tg.start_soon(_run_batch_recalibration, batch_id)
            await claiming.wait()
            tg.cancel_scope.cancel()
        go_on.set()
        # The shielded claim and release run on past the cancelled task
        await asyncio.gather(
            *(asyncio.all_tasks() - tasks_before - {asyncio.current_task()})
        )
    else:
        result = (
            await calibration_controller.calibration_mz_calibrate_batch.__wrapped__(
                sample_batch_id=batch_id,
                mz_calibration_params=MagicMock(),
                user_id=None,
            )
        )
        assert result["status"] == "locked"

    assert runs == []
    assert await _status_after_cancel(async_session_factory, batch_id) == "processing"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "after"), [("ready", "rematch"), ("recalibrate", "recalibrate")]
)
async def test_a_batch_recalibration_whose_claim_raises_after_its_commit_releases_it(
    async_session_factory, status_dataset, sample_view, monkeypatch, before, after
):
    """A claim that raises in its emit has committed its ``processing``: the
    run cannot tell whether it took the batch, so it releases it as a taken
    one, and raises the claim's error. It runs nothing."""
    batch_id = await _batch(async_session_factory, status_dataset, before)
    runs = _count_batch_runs(monkeypatch, batch_id)

    async def _emit(**_):
        raise _FitFailed("emit")

    monkeypatch.setattr(service, "emit_record_updated", _emit)
    real_update = calibration_controller.update_sample_batch_status

    async def _update(**kwargs):
        if kwargs.get("only_over") == ["processing"]:
            # The release: its own emit stays quiet
            monkeypatch.setattr(service, "emit_record_updated", AsyncMock())
        return await real_update(**kwargs)

    monkeypatch.setattr(calibration_controller, "update_sample_batch_status", _update)

    # The status service's decorator raises it as an ``ApiException``
    with pytest.raises(ApiException):
        await _run_batch_recalibration(batch_id)

    assert runs == []
    assert await _status(async_session_factory, batch_id) == after


# ============= A batch Recalibrate lowers the batches it did =============


@pytest.fixture
def offered(monkeypatch):
    """The collection version a mode's collection offers a fit, as a test sets
    it: ``offered["sha"]`` is its hash, the collection's id its id. An edit of
    the collection is a new hash, and a hash of None a collection that offers
    no isotope."""
    state = {"sha": "v1"}

    async def _version(collection_id, _mechanism_ids):
        if collection_id is None or state["sha"] is None:
            return None
        return {"id": collection_id, "isotopes_sha256": state["sha"]}

    monkeypatch.setattr(recalibration_done, "collection_version", _version)
    return state


async def _calibration_mode(
    async_session_factory, supersedes=None, collection_id=None, active=True
):
    """An active mode with a calibration collection of its own, or
    ``collection_id``; with ``supersedes``, the next version of that mode,
    which it makes inactive. ``active`` off makes a mode no version of which
    is active."""
    if collection_id is None:
        collection_id, _ = await _collection(async_session_factory)
    mode_id = gen_id()
    async with async_session_factory() as session:
        if supersedes is not None:
            await session.execute(
                update(IonizationMode)
                .where(IonizationMode.ionization_mode_id == supersedes)
                .values(is_active=False)
            )
        session.add(
            IonizationMode(
                ionization_mode_id=mode_id,
                ionization_mode_name=f"Calibration Mode {mode_id}",
                ionization_mode_polarity="+",
                ionization_mechanism_ids=[],
                calibration_collection_id=collection_id,
                supersedes_id=supersedes,
                version=1 if supersedes is None else 2,
                is_active=active,
            )
        )
        await session.commit()
    return mode_id


async def _file(async_session_factory, ctx, mz_calibration=None):
    """A sample file of its own, in no batch yet."""
    file_id, _ = await _file_in_batches(async_session_factory, ctx, [])
    if mz_calibration is not None:
        async with async_session_factory() as session:
            await session.execute(
                update(SampleFile)
                .where(SampleFile.sample_file_id == file_id)
                .values(mz_calibration=mz_calibration)
            )
            await session.commit()
    return file_id


async def _batch_of(async_session_factory, ctx, status, items):
    """A batch at ``status`` with one sample item per ``(file, mode)``."""
    batch_id = await _batch(async_session_factory, ctx, status, with_sample=False)
    async with async_session_factory() as session:
        for file_id, mode_id in items:
            session.add(
                SampleItem(
                    sample_item_id=gen_id(),
                    sample_batch_id=batch_id,
                    sample_file_id=file_id,
                    ionization_mode_id=mode_id,
                    sample_item_name="Status Item",
                    sample_item_type="SAMPLE",
                    sample_item_attributes={},
                    polarity="+",
                    tic=1000.0,
                    t0=0.0,
                    t1=60.0,
                    sample_item_utc_created=_NOW,
                )
            )
        await session.commit()
    return batch_id


def _refitted(fitted, affected):
    """A finished run's result: ``fitted`` maps each re-fitted file to the
    mode it was fitted in, ``affected`` lists the batches of its files."""
    return {
        "message": "done",
        "data": {REFITTED_FILES_KEY: refitted_files(fitted)},
        "_notification_data": {"affected_sample_batch_ids": affected},
    }


def _refitted_warning(fitted, affected, failed, below_bar):
    """The warning of a run that re-fitted ``fitted``, with ``failed`` samples
    not re-fitted and ``below_bar`` re-fitted below the quality bar."""
    return ApiException(
        user_message="Some samples did not calibrate",
        tech_message={
            "summary": {
                "failed": failed,
                "below_bar": below_bar,
                "total": len(fitted) + failed,
            },
            REFITTED_FILES_KEY: refitted_files(fitted),
            "_notification_data": {"affected_sample_batch_ids": affected},
        },
        status_code=200,
    )


async def _collection_of(async_session_factory, mode_id):
    async with async_session_factory() as session:
        return (await session.get(IonizationMode, mode_id)).calibration_collection_id


async def _shared_files(async_session_factory, ctx, mode_id, other_mode_id=None):
    """Batch A (F1, F2) and batch B (F1), both at ``recalibrate``; B's sample
    of F1 is in ``other_mode_id`` when given. Returns (A, B, F1, F2)."""
    f1 = await _file(async_session_factory, ctx)
    f2 = await _file(async_session_factory, ctx)
    a = await _batch_of(
        async_session_factory, ctx, "recalibrate", [(f1, mode_id), (f2, mode_id)]
    )
    b = await _batch_of(
        async_session_factory, ctx, "recalibrate", [(f1, other_mode_id or mode_id)]
    )
    return a, b, f1, f2


@pytest.mark.asyncio
async def test_a_batch_recalibration_lowers_another_batch_it_re_fitted_every_file_of(
    async_session_factory, status_dataset, sample_view, monkeypatch, offered
):
    """A (F1, F2) and B (F1) wait at ``recalibrate``; recalibrating A, through
    the real per-sample calibration and apply with only the fit and the file
    work mocked, re-fits F1, B's only file, so B owes the recalibration no
    more and reads ``rematch``, as A does. C holds F1 and F3, which the run did
    not fit: it keeps ``recalibrate``. D waited on nothing and reads
    ``rematch``. E's sample of F1 has no mode, so no fit covers it."""
    mode_id = await _calibration_mode(async_session_factory)
    a, b, f1, _f2 = await _shared_files(async_session_factory, status_dataset, mode_id)
    f3 = await _file(async_session_factory, status_dataset)
    c = await _batch_of(
        async_session_factory,
        status_dataset,
        "recalibrate",
        [(f1, mode_id), (f3, mode_id)],
    )
    d = await _batch_of(async_session_factory, status_dataset, "ready", [(f1, mode_id)])
    e = await _batch_of(
        async_session_factory, status_dataset, "recalibrate", [(f1, None)]
    )
    _mock_fits(monkeypatch, at=-1, during=None)

    await _run_batch_recalibration(a)

    assert await _status(async_session_factory, a) == "rematch"
    assert await _status(async_session_factory, b) == "rematch"
    assert await _status(async_session_factory, c) == "recalibrate"
    assert await _status(async_session_factory, d) == "rematch"
    assert await _status(async_session_factory, e) == "recalibrate"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome", "after"),
    [
        pytest.param("failed", "recalibrate", id="f1-failed"),
        pytest.param("below-bar", "rematch", id="f1-below-bar"),
        pytest.param("error", "recalibrate", id="error-names-no-file"),
    ],
)
async def test_a_failed_batch_recalibration_lowers_the_batches_it_re_fitted(
    async_session_factory,
    status_dataset,
    sample_view,
    monkeypatch,
    offered,
    outcome,
    after,
):
    """A batch **Recalibrate** that ends in a warning reads the files it
    re-fitted off the warning, for its own batch and for the others. F1's fit
    failed: neither A nor B was recalibrated. F1 was fitted below the quality
    bar: it was re-fitted all the same, so both read ``rematch``. An error
    that names no file leaves both at ``recalibrate``."""
    mode_id = await _calibration_mode(async_session_factory)
    a, b, f1, f2 = await _shared_files(async_session_factory, status_dataset, mode_id)
    error = {
        "failed": _refitted_warning({f2: mode_id}, [a, b], failed=1, below_bar=0),
        "below-bar": _refitted_warning(
            {f1: mode_id, f2: mode_id}, [a, b], failed=0, below_bar=1
        ),
        "error": ApiException("failed", {"error_id": "x"}, 500),
    }[outcome]

    with pytest.raises(ApiException):
        await _recalibrate_batch(monkeypatch, a, error=error)

    assert await _status(async_session_factory, a) == after
    assert await _status(async_session_factory, b) == after


@pytest.mark.asyncio
async def test_a_batch_recalibration_keeps_a_batch_whose_sample_is_in_another_mode(
    async_session_factory, status_dataset, sample_view, monkeypatch, offered
):
    """B's sample of F1 is in another mode than the one F1 was fitted in: a
    fit on one mode's collection says nothing of the other's, so B keeps
    ``recalibrate``."""
    mode_id = await _calibration_mode(async_session_factory)
    # On the same collection: the mode alone tells them apart.
    other_mode_id = await _calibration_mode(
        async_session_factory,
        collection_id=await _collection_of(async_session_factory, mode_id),
    )
    a, b, f1, f2 = await _shared_files(
        async_session_factory, status_dataset, mode_id, other_mode_id
    )

    await _recalibrate_batch(
        monkeypatch, a, result=_refitted({f1: mode_id, f2: mode_id}, [a, b])
    )

    assert await _status(async_session_factory, a) == "rematch"
    assert await _status(async_session_factory, b) == "recalibrate"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("edited", "after"),
    [
        pytest.param(False, "rematch", id="same"),
        pytest.param(True, "recalibrate", id="edited"),
    ],
)
async def test_a_collection_edited_while_the_run_went_on_keeps_recalibrate(
    async_session_factory,
    status_dataset,
    sample_view,
    monkeypatch,
    offered,
    edited,
    after,
):
    """F1's record names no collection version, an Orbitrap fit's: B is
    lowered only when its mode offers the same collection version at the end
    of the run as at its start. An edit meanwhile flags nothing new on a batch
    already at ``recalibrate``, so the run must not lower it."""
    mode_id = await _calibration_mode(async_session_factory)
    a, b, f1, f2 = await _shared_files(async_session_factory, status_dataset, mode_id)

    async def _during():
        if edited:
            offered["sha"] = "v2"

    await _recalibrate_batch(
        monkeypatch,
        a,
        result=_refitted({f1: mode_id, f2: mode_id}, [a, b]),
        during=_during,
    )

    assert await _status(async_session_factory, b) == after


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("recorded", "offered_at_end", "after"),
    [
        pytest.param("v1", "v1", "rematch", id="current"),
        pytest.param("v0", "v1", "recalibrate", id="fitted-on-an-earlier-version"),
        pytest.param("v2", "v2", "rematch", id="fitted-after-an-edit"),
    ],
)
async def test_a_tof_record_says_what_its_file_was_fitted_on(
    async_session_factory,
    status_dataset,
    sample_view,
    monkeypatch,
    offered,
    recorded,
    offered_at_end,
    after,
):
    """A TOF record names the collection version it was fitted on, and that
    is what B is judged by, not the run's start: B is lowered when it is the
    version the mode offers at the end of the run."""
    mode_id = await _calibration_mode(async_session_factory)
    collection_id = await _collection_of(async_session_factory, mode_id)
    record = {
        "quality": {"collection": {"id": collection_id, "isotopes_sha256": recorded}}
    }
    f1 = await _file(async_session_factory, status_dataset, mz_calibration=record)
    a = await _batch_of(
        async_session_factory, status_dataset, "recalibrate", [(f1, mode_id)]
    )
    b = await _batch_of(
        async_session_factory, status_dataset, "recalibrate", [(f1, mode_id)]
    )

    async def _during():
        offered["sha"] = offered_at_end

    await _recalibrate_batch(
        monkeypatch, a, result=_refitted({f1: mode_id}, [a, b]), during=_during
    )

    assert await _status(async_session_factory, b) == after


async def _set_optional_anchor(async_session_factory, mode_id, optional):
    """Make every compound of the mode's collection an optional anchor, or
    none, as the collection editor's ``optional_anchor_compound_ids`` does."""
    collection_id = await _collection_of(async_session_factory, mode_id)
    async with async_session_factory() as session:
        await session.execute(
            update(TargetCompoundInTargetCollection)
            .where(
                TargetCompoundInTargetCollection.target_collection_id == collection_id
            )
            .values(optional_anchor=optional)
        )
        await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("tof", [False, True], ids=["no-record", "tof-record"])
@pytest.mark.parametrize(
    ("edited", "after"),
    [
        pytest.param(False, "rematch", id="same-anchors"),
        pytest.param(True, "recalibrate", id="anchors-edited"),
    ],
)
async def test_an_optional_anchor_edit_while_the_run_went_on_keeps_recalibrate(
    async_session_factory,
    status_dataset,
    sample_view,
    monkeypatch,
    offered,
    tof,
    edited,
    after,
):
    """An edit of only the collection's optional anchors leaves its isotopes,
    and so the collection version, as they were, yet it moves the bar a fit is
    held to and flags ``recalibrate``. A TOF record names no anchor either. So
    B, whose F1 was fitted while the anchors changed, keeps ``recalibrate``,
    whatever its record says."""
    mode_id = await _calibration_mode(async_session_factory)
    collection_id = await _collection_of(async_session_factory, mode_id)
    record = (
        {"quality": {"collection": {"id": collection_id, "isotopes_sha256": "v1"}}}
        if tof
        else None
    )
    f1 = await _file(async_session_factory, status_dataset, mz_calibration=record)
    a = await _batch_of(
        async_session_factory, status_dataset, "recalibrate", [(f1, mode_id)]
    )
    b = await _batch_of(
        async_session_factory, status_dataset, "recalibrate", [(f1, mode_id)]
    )

    async def _during():
        if edited:
            await _set_optional_anchor(async_session_factory, mode_id, True)

    await _recalibrate_batch(
        monkeypatch, a, result=_refitted({f1: mode_id}, [a, b]), during=_during
    )

    assert await _status(async_session_factory, b) == after


@pytest.mark.asyncio
async def test_a_tof_file_on_a_collection_that_offered_nothing_at_the_start_keeps_recalibrate(
    async_session_factory, status_dataset, sample_view, monkeypatch, offered
):
    """The collection offered no isotope when the run started and was filled
    while it ran; F1's TOF record names the version it offers at the end. Its
    optional anchors at the start are unknown, so B keeps ``recalibrate``."""
    mode_id = await _calibration_mode(async_session_factory)
    collection_id = await _collection_of(async_session_factory, mode_id)
    record = {"quality": {"collection": {"id": collection_id, "isotopes_sha256": "v1"}}}
    f1 = await _file(async_session_factory, status_dataset, mz_calibration=record)
    a = await _batch_of(
        async_session_factory, status_dataset, "recalibrate", [(f1, mode_id)]
    )
    b = await _batch_of(
        async_session_factory, status_dataset, "recalibrate", [(f1, mode_id)]
    )
    offered["sha"] = None

    async def _during():
        offered["sha"] = "v1"

    await _recalibrate_batch(
        monkeypatch, a, result=_refitted({f1: mode_id}, [a, b]), during=_during
    )

    assert await _status(async_session_factory, b) == "recalibrate"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("edited", "after"),
    [
        pytest.param(False, "rematch", id="earlier-version"),
        pytest.param(True, "recalibrate", id="edited-meanwhile"),
    ],
)
async def test_a_sample_on_an_earlier_version_of_the_fitted_mode_counts(
    async_session_factory,
    status_dataset,
    sample_view,
    monkeypatch,
    offered,
    edited,
    after,
):
    """B's sample of F1 is still bound under an earlier version of the mode F1
    was fitted in. B's rematch moves it onto that current version, whose
    collection the fit was made on, so it counts and B reads ``rematch``. A
    mode edited while the run went on has another current version than the
    one the file was fitted in: B keeps ``recalibrate``."""
    earlier = await _calibration_mode(async_session_factory)
    current = await _calibration_mode(async_session_factory, supersedes=earlier)
    f1 = await _file(async_session_factory, status_dataset)
    a = await _batch_of(
        async_session_factory, status_dataset, "recalibrate", [(f1, current)]
    )
    b = await _batch_of(
        async_session_factory, status_dataset, "recalibrate", [(f1, earlier)]
    )

    async def _during():
        if edited:
            # An edit that keeps the collection, of the label purity say.
            await _calibration_mode(
                async_session_factory,
                supersedes=current,
                collection_id=await _collection_of(async_session_factory, current),
            )

    await _recalibrate_batch(
        monkeypatch, a, result=_refitted({f1: current}, [a, b]), during=_during
    )

    assert await _status(async_session_factory, b) == after


@pytest.mark.asyncio
async def test_a_failed_batch_recalibration_keeps_a_recalibrate_set_on_a_batch_it_did(
    async_session_factory, status_dataset, sample_view, monkeypatch, offered
):
    """The run re-fitted every file of its batch, one below the bar, so it did
    the recalibration; a ``recalibrate`` written over the batch's
    ``processing`` while it went on asked for another, and stays."""
    mode_id = await _calibration_mode(async_session_factory)
    a, _b, f1, f2 = await _shared_files(async_session_factory, status_dataset, mode_id)

    async def _during():
        await service.update_sample_batch_status(
            sample_batch_ids=[a], status="recalibrate"
        )

    with pytest.raises(ApiException):
        await _recalibrate_batch(
            monkeypatch,
            a,
            error=_refitted_warning(
                {f1: mode_id, f2: mode_id}, [a], failed=0, below_bar=1
            ),
            during=_during,
        )

    assert await _status(async_session_factory, a) == "recalibrate"


@pytest.mark.asyncio
async def test_a_batch_another_run_takes_while_it_is_judged_keeps_that_hold(
    async_session_factory, status_dataset, sample_view, monkeypatch, offered
):
    """B is read at ``recalibrate`` and judged done, but another run takes it
    to ``processing`` before the write: the write goes only over
    ``recalibrate``, so that run's hold stays."""
    mode_id = await _calibration_mode(async_session_factory)
    a, b, f1, f2 = await _shared_files(async_session_factory, status_dataset, mode_id)
    judge = calibration_controller.recalibration_done

    async def _judged_then_taken(*args, **kwargs):
        done = await judge(*args, **kwargs)
        await service.update_sample_batch_status(
            sample_batch_ids=[b], status="processing"
        )
        return done

    monkeypatch.setattr(
        calibration_controller, "recalibration_done", _judged_then_taken
    )

    await _recalibrate_batch(
        monkeypatch, a, result=_refitted({f1: mode_id, f2: mode_id}, [a, b])
    )

    assert await _status(async_session_factory, b) == "processing"


@pytest.mark.asyncio
async def test_a_mode_whose_collection_offers_nothing_keeps_recalibrate(
    async_session_factory, status_dataset, sample_view, monkeypatch, offered
):
    """A collection that offers a fit no isotope has no version, at the start
    as at the end: that is no evidence of an unchanged collection, so B keeps
    ``recalibrate``."""
    mode_id = await _calibration_mode(async_session_factory)
    a, b, f1, f2 = await _shared_files(async_session_factory, status_dataset, mode_id)

    async def _nothing(_collection_id, _mechanism_ids):
        return None

    monkeypatch.setattr(recalibration_done, "collection_version", _nothing)

    await _recalibrate_batch(
        monkeypatch, a, result=_refitted({f1: mode_id, f2: mode_id}, [a, b])
    )

    assert await _status(async_session_factory, b) == "recalibrate"


@pytest.mark.asyncio
async def test_a_sample_of_a_retired_mode_does_not_stop_the_run(
    async_session_factory, status_dataset, sample_view, monkeypatch, offered
):
    """A sample bound under a mode no version of which is active has no mode
    to be fitted in: the run reads the others' collections and ends, and B,
    whose sample of F2 is such a one, keeps ``recalibrate``."""
    mode_id = await _calibration_mode(async_session_factory)
    retired = await _calibration_mode(async_session_factory, active=False)
    f1 = await _file(async_session_factory, status_dataset)
    f2 = await _file(async_session_factory, status_dataset)
    a = await _batch_of(
        async_session_factory,
        status_dataset,
        "recalibrate",
        [(f1, mode_id), (f2, retired)],
    )
    b = await _batch_of(
        async_session_factory,
        status_dataset,
        "recalibrate",
        [(f1, mode_id), (f2, retired)],
    )

    await _recalibrate_batch(
        monkeypatch, a, result=_refitted({f1: mode_id, f2: retired}, [a, b])
    )

    assert await _status(async_session_factory, a) == "rematch"
    assert await _status(async_session_factory, b) == "recalibrate"
