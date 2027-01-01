"""
A batch built from a filter: building it, the refresh preview, the refresh,
and editing its recipe (``docs/dev/sample_filters_and_metadata.md``,
sections 4.3 and 5, phase 1).

**The recipe** is ``sample_batch.source_filter`` (:class:`BatchRecipe`): the
filter, who built the batch and when, who last edited the filter and when,
when it was last refreshed, and the exclusion list. A batch without one is a
batch as it has always been: it has nothing to refresh.

**What a recipe selects** is what the finder finds for the same filter
(``api.new.samples.search.service.resolve``): the acquisition record of the
instruments the person asking reads, so a refresh asked by another editor
of the batch reads that editor's instruments. Each sample found is named by
its origin key (``api.controllers.sample.lib.origin_key``), the key its copy
is made with; two samples of one key are one part, copied once.

**Appending** (:func:`append_from_recipe`) copies what the recipe selects
and the batch neither holds nor has excluded, through the copy path
(``copy_sample_items``), under the batch's claim (``recipe.claim``) so two
appends never copy one part twice. Building a batch is its first append. An
append never removes a sample, never copies again one the batch holds, and
never changes a copy. The copy path sets the batch to ``rematch`` as for any
copy between batches: the new copies carry no matches, so the batch needs
matching against its collections, as a pasted selection does.

**The batch ledger.** The copy path folds nothing into the batch peaks: a
copy carries no assignment run and no member of any batch peak. The batch's
assignment status counts the new copies as ``new_samples`` since its last
pass (``peak_assignments.batch_assignment_status``), and *Assign batch*
offers the pass that takes them in, so an append does not ask for a fold of
its own.

**The preview** (:func:`preview_refresh`) says what an append would copy
now, the samples the recipe selects that the exclusion list keeps out, and
the copies whose acquisition sample now reads under another ionization mode
than the copy does: a chemistry corrected since the copy was made, which a
refresh leaves as it is (decision 10). Two versions of one mode are one
mode: an edit of a mode moves the copies with the next re-process, not a
corrected chemistry.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from mascope_backend.api.controllers.sample.batches.recipe.claim import (
    appending_batches,
    recipe_claim,
)
from mascope_backend.api.controllers.sample.batches.recipe.schema import (
    MAX_LISTED,
    BatchFromFilterBody,
    BatchRecipe,
)
from mascope_backend.api.controllers.sample.batches.sample_batches_controller import (
    create_sample_batch,
)
from mascope_backend.api.controllers.sample.items.sample_items_controller import (
    copy_sample_items,
)
from mascope_backend.api.controllers.sample.lib.origin_key import copy_origin_key
from mascope_backend.api.lib.api_features import (
    api_controller,
    api_controller_background_task,
)
from mascope_backend.api.lib.exceptions.api_exceptions import (
    ApiException,
    NotFoundException,
)
from mascope_backend.api.models.sample.batches.config import sample_batch_config
from mascope_backend.api.models.sample.batches.sample_batch_pydantic_model import (
    SampleBatchCreate,
    SampleBatchRead,
)
from mascope_backend.api.new.ionization.modes.versions import root_ids
from mascope_backend.api.new.samples.search.filter_schema import SampleFilter
from mascope_backend.api.new.samples.search.service import in_scope, resolve
from mascope_backend.db import (
    Dataset,
    IonizationMode,
    Sample,
    SampleBatch,
    SampleItem,
    User,
    async_session,
)
from mascope_backend.db.id import gen_id
from mascope_backend.socket.records import emit_record_reload, emit_record_updated


#: The code of the 409 that asks to confirm a build above its threshold.
CONFIRMATION_REQUIRED_CODE = "confirmation_required"
#: The code of the 409 for a refresh of a batch that has no recipe.
NO_RECIPE_CODE = "no_recipe"
#: The code of the 409 for a recipe this server cannot read.
RECIPE_UNREADABLE_CODE = "recipe_unreadable"
#: The code of the 409 for a refresh while another append to the batch runs.
APPEND_RUNNING_CODE = "append_running"

#: The only batch type a recipe is kept on.
ANALYSIS = "ANALYSIS"


@dataclass(frozen=True)
class Part:
    """One sample a recipe selects, named by its origin key."""

    origin_key: str
    sample_item_id: str
    sample_item_name: str
    sample_file_id: str
    filename: str
    instrument: str | None
    datetime_utc: datetime | None
    polarity: str | None
    ionization_mode_id: str | None

    def listed(self) -> dict:
        """The sample as a preview lists it."""
        return {
            "origin_key": self.origin_key,
            "sample_item_id": self.sample_item_id,
            "sample_item_name": self.sample_item_name,
            "sample_file_id": self.sample_file_id,
            "filename": self.filename,
            "instrument": self.instrument,
            "datetime_utc": self.datetime_utc,
            "polarity": self.polarity,
            "ionization_mode_id": self.ionization_mode_id,
        }


async def recipe_parts(
    session: AsyncSession, sample_filter: SampleFilter, user: User
) -> list[Part]:
    """The samples *sample_filter* selects for *user*, one per origin key,
    earliest first.

    :param session: The session the query runs in.
    :param sample_filter: The recipe's filter.
    :param user: The person asking, whose instruments bound the record.
    :return: The parts, in the order of their start and then their id.
    """
    selection = await resolve(session, sample_filter, user)
    rows = (
        await session.execute(
            selection.apply(
                select(
                    Sample.sample_item_id,
                    Sample.sample_item_name,
                    Sample.sample_file_id,
                    Sample.filename,
                    Sample.instrument,
                    Sample.datetime_utc,
                    Sample.polarity,
                    Sample.ionization_mode_id,
                    Sample.t0,
                    Sample.t1,
                    Sample.origin_key,
                ).select_from(Sample)
            ).order_by(Sample.datetime_utc.nulls_last(), Sample.sample_item_id)
        )
    ).all()
    parts: dict[str, Part] = {}
    for row in rows:
        key = copy_origin_key(row)
        if key not in parts:
            parts[key] = Part(
                origin_key=key,
                sample_item_id=row.sample_item_id,
                sample_item_name=row.sample_item_name,
                sample_file_id=row.sample_file_id,
                filename=row.filename,
                instrument=row.instrument,
                datetime_utc=row.datetime_utc,
                polarity=row.polarity,
                ionization_mode_id=row.ionization_mode_id,
            )
    return list(parts.values())


async def recipe_keys(
    session: AsyncSession, sample_filter: SampleFilter, user: User
) -> set[str]:
    """The origin keys of :func:`recipe_parts`, without the samples: what a
    count needs."""
    selection = await resolve(session, sample_filter, user)
    rows = await session.execute(
        selection.apply(
            select(
                Sample.sample_file_id,
                Sample.polarity,
                Sample.t0,
                Sample.t1,
                Sample.origin_key,
            ).select_from(Sample)
        )
    )
    return {copy_origin_key(row) for row in rows}


async def held_keys(session: AsyncSession, sample_batch_id: str) -> set[str]:
    """The origin keys of the copies the batch holds."""
    return set(
        await session.scalars(
            select(SampleItem.origin_key)
            .distinct()
            .where(
                SampleItem.sample_batch_id == sample_batch_id,
                SampleItem.origin_key.is_not(None),
            )
        )
    )


async def _batch(
    session: AsyncSession, sample_batch_id: str, *, for_update: bool = False
) -> SampleBatch:
    batch = await session.get(SampleBatch, sample_batch_id, with_for_update=for_update)
    if batch is None:
        raise NotFoundException(f"Sample batch with ID '{sample_batch_id}' not found")
    return batch


def read_recipe(batch: SampleBatch) -> BatchRecipe:
    """The batch's recipe, read through its model.

    :raises ApiException: 409 ``no_recipe`` for a batch built by hand, and
        409 ``recipe_unreadable`` for a recipe this server cannot read, such
        as a filter of another grammar version: editing the recipe
        (``PUT .../recipe``) gives it one it reads.
    """
    if batch.source_filter is None:
        raise ApiException(
            f"Batch '{batch.sample_batch_name}' was not built from a filter, so "
            "it has nothing to refresh. Give it a recipe first.",
            {"code": NO_RECIPE_CODE, "sample_batch_id": batch.sample_batch_id},
            409,
        )
    try:
        return BatchRecipe.model_validate(batch.source_filter)
    except ValidationError as error:
        raise ApiException(
            f"The recipe of batch '{batch.sample_batch_name}' cannot be read by "
            "this server. Edit its filter to refresh it.",
            {
                "code": RECIPE_UNREADABLE_CODE,
                "sample_batch_id": batch.sample_batch_id,
                "errors": error.errors(include_url=False, include_context=False),
            },
            409,
        ) from error


def _summary(parts: list[Part]) -> dict:
    """A count of *parts*, the span of their starts, and the first of them."""
    starts = [part.datetime_utc for part in parts if part.datetime_utc is not None]
    return {
        "count": len(parts),
        "datetime_utc_from": min(starts, default=None),
        "datetime_utc_to": max(starts, default=None),
        "samples": [part.listed() for part in parts[:MAX_LISTED]],
    }


async def changed_copies(
    session: AsyncSession, sample_batch_id: str, user: User
) -> list[dict]:
    """The batch's copies whose acquisition sample reads under another
    ionization mode than the copy does (the module's docstring).

    A copy's acquisition sample is the one in the record *user* reads whose
    origin key is the copy's. A copy with no key, or whose part the record
    no longer holds, is not listed: nothing says what it should read.

    :return: One entry per changed copy, ordered by the copy's name.
    """
    copies = (
        await session.execute(
            select(
                SampleItem.sample_item_id,
                SampleItem.sample_item_name,
                SampleItem.sample_file_id,
                SampleItem.ionization_mode_id,
                SampleItem.origin_key,
            ).where(
                SampleItem.sample_batch_id == sample_batch_id,
                SampleItem.origin_key.is_not(None),
            )
        )
    ).all()
    if not copies:
        return []
    record = (
        await session.execute(
            in_scope(
                select(
                    Sample.sample_item_id,
                    Sample.sample_file_id,
                    Sample.polarity,
                    Sample.t0,
                    Sample.t1,
                    Sample.origin_key,
                    Sample.ionization_mode_id,
                ).select_from(Sample),
                user,
            ).where(Sample.sample_file_id.in_({copy.sample_file_id for copy in copies}))
        )
    ).all()
    acquired = {copy_origin_key(row): row for row in record}
    pairs = [
        (copy, acquired[copy.origin_key])
        for copy in copies
        if copy.origin_key in acquired
    ]
    mode_ids = {
        mode_id
        for copy, now in pairs
        for mode_id in (copy.ionization_mode_id, now.ionization_mode_id)
        if mode_id is not None
    }
    roots = await root_ids(session, mode_ids) if mode_ids else {}
    names = dict(
        (
            await session.execute(
                select(
                    IonizationMode.ionization_mode_id,
                    IonizationMode.ionization_mode_name,
                ).where(IonizationMode.ionization_mode_id.in_(mode_ids))
            )
        ).all()
    )
    changed = [
        {
            "sample_item_id": copy.sample_item_id,
            "sample_item_name": copy.sample_item_name,
            "origin_key": copy.origin_key,
            "ionization_mode_id": copy.ionization_mode_id,
            "ionization_mode_name": names.get(copy.ionization_mode_id),
            "acquisition_sample_item_id": now.sample_item_id,
            "acquisition_ionization_mode_id": now.ionization_mode_id,
            "acquisition_ionization_mode_name": names.get(now.ionization_mode_id),
        }
        for copy, now in pairs
        if roots.get(copy.ionization_mode_id) != roots.get(now.ionization_mode_id)
    ]
    return sorted(
        changed, key=lambda entry: (entry["sample_item_name"], entry["sample_item_id"])
    )


@api_controller()
async def preview_refresh(sample_batch_id: str, user: User) -> dict:
    """What a refresh of the batch would do now, for *user* (the module's
    docstring).

    :return: ``data`` holds ``new`` (what a refresh appends) and ``excluded``
        (what the recipe selects and the exclusion list keeps out, each with
        its origin key, to re-include), each with its ``count``, the span of
        its starts and its first :data:`MAX_LISTED` samples; ``changed``, the
        copies whose chemistry was corrected since; and ``recipe``.
    """
    async with async_session() as session:
        batch = await _batch(session, sample_batch_id)
        recipe = read_recipe(batch)
        parts = await recipe_parts(session, recipe.filter, user)
        held = await held_keys(session, sample_batch_id)
        changed = await changed_copies(session, sample_batch_id, user)
    excluded = set(recipe.excluded)
    skipped = held | excluded
    offered = excluded - held
    new = [p for p in parts if p.origin_key not in skipped]
    kept_out = [p for p in parts if p.origin_key in offered]
    return {
        "message": (
            f"A refresh of batch '{batch.sample_batch_name}' would append "
            f"{len(new)} samples."
        ),
        "data": {
            "new": _summary(new),
            "excluded": _summary(kept_out),
            "changed": changed,
            "recipe": recipe.stored(),
        },
    }


@api_controller()
async def count_new_samples(dataset_id: str, user: User) -> dict:
    """How many samples a refresh would append to each of the dataset's
    batches that has a recipe, for *user*: the ``new`` count of
    :func:`preview_refresh`, counted and not listed.

    A batch samples are being appended to right now is left out, since what it
    holds is about to change, and so is one whose recipe this server cannot
    read, which has no preview either.

    :return: ``data``, one ``sample_batch_id`` and ``new`` per batch counted.
    """
    counts = []
    async with async_session() as session:
        batches = (
            await session.scalars(
                select(SampleBatch)
                .where(
                    SampleBatch.dataset_id == dataset_id,
                    SampleBatch.source_filter.is_not(None),
                )
                .order_by(SampleBatch.sample_batch_id)
            )
        ).all()
        appending = await appending_batches(
            session, [b.sample_batch_id for b in batches]
        )
        for batch in batches:
            if batch.sample_batch_id in appending:
                continue
            try:
                recipe = read_recipe(batch)
            except ApiException:
                continue
            selected = await recipe_keys(session, recipe.filter, user)
            held = await held_keys(session, batch.sample_batch_id)
            new = selected - held - set(recipe.excluded)
            counts.append({"sample_batch_id": batch.sample_batch_id, "new": len(new)})
    return {
        "message": f"Counted the new samples of {len(counts)} batches.",
        "data": counts,
    }


def _refuse_running(sample_batch_id: str) -> ApiException:
    return ApiException(
        "Samples are already being added to this batch from its filter. "
        "Refresh it again once that has finished.",
        {"code": APPEND_RUNNING_CODE, "sample_batch_id": sample_batch_id},
        409,
    )


def _refuse_not_excluded(keys: Iterable[str], sample_batch_id: str) -> ApiException:
    keys = sorted(keys)
    return ApiException(
        f"{len(keys)} of the keys to re-include are not on the batch's exclusion list.",
        {"sample_batch_id": sample_batch_id, "not_excluded": keys},
        422,
    )


@api_controller()
async def check_refresh(sample_batch_id: str, re_include: list[str]) -> None:
    """Refuse at once a refresh its append would refuse: a batch with no
    recipe or one this server cannot read, keys to re-include that the
    exclusion list does not hold, or an append to the batch running. The
    append checks each again under its claim, which is what holds; this
    only answers the request with what it would meet."""
    async with async_session() as session:
        recipe = read_recipe(await _batch(session, sample_batch_id))
    if unknown := set(re_include) - set(recipe.excluded):
        raise _refuse_not_excluded(unknown, sample_batch_id)
    async with recipe_claim(sample_batch_id) as claimed:
        if not claimed:
            raise _refuse_running(sample_batch_id)


@api_controller_background_task(
    success_notification_rooms=["user_id"],
    error_notification_rooms=["user_id"],
)
async def append_from_recipe(
    sample_batch_id: str,
    user_id: int,
    re_include: list[str] | None = None,
    refresh: bool = True,
    independent_transaction: bool = False,
    process_id: str | None = None,
    parent_id: str | None = None,
) -> dict:
    """Copy into the batch what its recipe selects and it neither holds nor
    has excluded (the module's docstring), as the person *user_id* reads it.

    :param sample_batch_id: The batch.
    :param user_id: The person asking: whose record the recipe is run over,
        and who is notified.
    :param re_include: Origin keys to take off the exclusion list first.
    :param refresh: Whether this is a refresh, which records its time on the
        recipe; False for the first append of a batch just built.
    :param independent_transaction: Whether to emit the batch's reload here.
    :param process_id: The process the copy's progress nests under.
    :param parent_id: The parent process.
    :raises ApiException: 409 while another append to the batch runs; 422
        for a key to re-include the exclusion list does not hold.
    :return: ``data`` holds ``appended``, the number of samples copied, and
        ``re_included``.
    """
    re_include = sorted(set(re_include or []))
    async with recipe_claim(sample_batch_id) as claimed:
        if not claimed:
            raise _refuse_running(sample_batch_id)
        async with async_session() as session:
            user = await session.get(User, user_id)
            if user is None:
                raise NotFoundException(f"User '{user_id}' not found")
            batch = await _batch(session, sample_batch_id)
            recipe = read_recipe(batch)
            if unknown := set(re_include) - set(recipe.excluded):
                raise _refuse_not_excluded(unknown, sample_batch_id)
            parts = await recipe_parts(session, recipe.filter, user)
            held = await held_keys(session, sample_batch_id)
        skipped = held | (set(recipe.excluded) - set(re_include))
        new = [p.sample_item_id for p in parts if p.origin_key not in skipped]
        if new:
            await copy_sample_items(
                sample_item_ids=new,
                sample_batch_id=sample_batch_id,
                independent_transaction=False,
                user_id=user_id,
                process_id=gen_id(8),
                parent_id=process_id,
            )
        # Recorded once the copies are made: a failed copy re-includes
        # nothing, and the same request appends what it did not copy.
        async with async_session() as session:
            batch = await _batch(session, sample_batch_id, for_update=True)
            stored = dict(batch.source_filter or {})
            if re_include:
                stored["excluded"] = sorted(
                    set(stored.get("excluded") or []) - set(re_include)
                )
            if refresh:
                stored["refreshed_utc"] = datetime.now(timezone.utc).isoformat()
            batch.source_filter = stored
            await session.commit()
            await session.refresh(batch)
            batch_data = SampleBatchRead.model_validate(batch).model_dump()
    if independent_transaction:
        await emit_record_updated(
            record_type="batch",
            record_id=sample_batch_id,
            record=batch_data,
            room=batch.dataset_id,
        )
        if new:
            await emit_record_reload(record_type="sample", room=sample_batch_id)
    verb = "Refreshed" if refresh else "Built"
    return {
        "status": "success",
        "message": (
            f"{verb} batch '{batch.sample_batch_name}' from its filter: "
            f"{len(new)} samples added."
        ),
        "data": {"appended": len(new), "re_included": len(re_include)},
    }


@api_controller()
async def create_batch_from_filter(body: BatchFromFilterBody, user: User) -> dict:
    """Make an analysis batch whose recipe is *body*'s filter.

    The samples are counted as *user* would find them, and a count above
    ``confirm_above`` makes nothing. The batch is made with its recipe and
    collections, empty: the route's background task appends the samples
    (:func:`append_from_recipe`).

    :raises ApiException: 409 ``confirmation_required`` with the count; 422
        for an acquisition dataset, which only ingest fills.
    :return: ``data``, the batch, and ``count``, the samples selected now.
    """
    async with async_session() as session:
        dataset = await session.get(Dataset, body.dataset_id)
        if dataset is None:
            raise NotFoundException(f"Dataset with ID '{body.dataset_id}' not found")
        if dataset.dataset_type == "ACQUISITION":
            raise ApiException(
                "A batch built from a filter is an analysis batch. Choose a "
                "dataset of your own rather than an acquisition dataset.",
                {"dataset_id": body.dataset_id},
                422,
            )
        count = len(await recipe_parts(session, body.filter, user))
    if body.confirm_above is not None and count > body.confirm_above:
        raise ApiException(
            f"The filter selects {count} samples, more than {body.confirm_above}. "
            "Confirm to build the batch with all of them, or narrow the filter.",
            {
                "code": CONFIRMATION_REQUIRED_CODE,
                "count": count,
                "confirm_above": body.confirm_above,
            },
            409,
        )
    recipe = BatchRecipe(
        filter=body.filter, built_by=user.id, built_utc=datetime.now(timezone.utc)
    )
    created = await create_sample_batch(
        sample_batch=SampleBatchCreate(
            dataset_id=body.dataset_id,
            sample_batch_name=body.sample_batch_name,
            sample_batch_description=body.sample_batch_description,
            sample_batch_type=ANALYSIS,
            polarity=sample_batch_config.ANALYSIS_POLARITY,
            target_collection_ids=body.target_collection_ids,
        ),
        independent_transaction=True,
        source_filter=recipe.stored(),
    )
    return {
        "message": (
            f"Building batch '{body.sample_batch_name}' from its filter: "
            f"{count} samples."
        ),
        "data": created["data"],
        "count": count,
    }


@api_controller()
async def put_batch_recipe(
    sample_batch_id: str, sample_filter: SampleFilter, user: User
) -> dict:
    """Give the batch *sample_filter* as its recipe's filter.

    An edit changes what the next refresh appends and removes nothing. It
    keeps the recipe's exclusion list and its history, and records who
    edited it; a batch built by hand gets a recipe, built by *user*, whose
    first refresh appends what the batch does not hold yet.

    :raises ApiException: 422 for a batch that is not an analysis batch.
    :return: ``data``, the recipe as stored.
    """
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        batch = await _batch(session, sample_batch_id, for_update=True)
        if batch.sample_batch_type != ANALYSIS:
            raise ApiException(
                "Only an analysis batch can be given a recipe.",
                {"sample_batch_id": sample_batch_id},
                422,
            )
        if batch.source_filter is None:
            recipe = BatchRecipe(filter=sample_filter, built_by=user.id, built_utc=now)
        else:
            # The stored fields with the new filter: a filter this server can
            # no longer read is replaced, not read.
            recipe = BatchRecipe.model_validate(
                {**batch.source_filter, "filter": sample_filter}
            )
            recipe.edited_by = user.id
            recipe.edited_utc = now
        batch.source_filter = recipe.stored()
        await session.commit()
        await session.refresh(batch)
        batch_data = SampleBatchRead.model_validate(batch).model_dump()
    await emit_record_updated(
        record_type="batch",
        record_id=sample_batch_id,
        record=batch_data,
        room=batch.dataset_id,
    )
    return {
        "message": f"The filter of batch '{batch.sample_batch_name}' was saved.",
        "data": batch_data["source_filter"],
    }
