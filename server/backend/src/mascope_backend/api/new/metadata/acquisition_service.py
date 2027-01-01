"""Acquisition metadata: its effective merge, its reads and its writes.

``docs/dev/sample_filters_and_metadata.md``, section 4.4. What was physically
measured is written on the raw file (``acquisition_metadata``, decision 8),
and every sample of the file, in every batch, reads it through (decision 9):
nothing is copied at copy time, so correcting a site name reaches every batch
at once.

**The effective metadata** of a sample is the merge of three sources, most
specific first, per field: the row of its part, the row of its file (the
empty part key), and the deployment covering the file's instrument and start
time (phase 4, a no-op until that table exists). A JSON null in a more
specific source clears what a less specific one gives the field; a key left
out inherits it. :func:`effective_values` is the merge, one SQL expression,
which every read uses: the batch's sample list, these routes, and the
finder's metadata clause to come.

**Read-through, not materialised.** The merge is computed where it is read,
from two unique-index lookups per sample. A query over the acquisition
record narrows by time and instrument on indexed columns first and reads the
merge only for what is left. Should facet counts on metadata get slow, the
effective object can be kept per file and maintained when a row or a
deployment changes: an implementation choice, not a model change.

**Who writes.** Editors of a file's instrument workspace (decision 3), and
the superusers and global admins every instrument check lets through. A
reader of a batch holding a sample of the file reads it, and writes only
with that right: a batch editor without it reads only.
"""

import json
from collections import defaultdict
from datetime import datetime, timezone
from functools import reduce
from math import isfinite
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import (
    ColumnElement,
    String,
    Text,
    any_,
    bindparam,
    cast,
    column,
    delete,
    func,
    literal,
    select,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from mascope_backend.api.lib.api_features import api_controller
from mascope_backend.api.new.auth.exceptions import ForbiddenAccessException
from mascope_backend.api.new.workspaces.dependencies import (
    access_granted,
    check_batch_access,
    check_instrument_workspace_access,
)
from mascope_backend.db import (
    AcquisitionMetadata,
    Dataset,
    MetadataField,
    SampleBatch,
    SampleFile,
    SampleItem,
    User,
    WorkspaceMember,
    async_session,
)
from mascope_backend.db.id import gen_id
from mascope_backend.socket.records.service import emit_record_reload


#: The part key of the whole file.
WHOLE_FILE = ""

#: The most tags one value of a tags field holds.
MAX_TAGS = 64

#: The longest text value, in characters.
MAX_TEXT = 1024

#: The most rows one insert statement writes. Each row binds 7 parameters,
#: and the driver takes at most 32767 in one statement.
INSERT_CHUNK = 1000

_EMPTY = cast(literal("{}"), JSONB)


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail
    )


def _ids(ids) -> Any:
    """*ids* bound as one text array: ``col == _ids(ids)`` tests membership.

    One parameter, however many ids: an ``IN`` list binds one per id, and the
    driver takes at most 32767 in a statement, which a large batch's files
    pass.
    """
    return any_(bindparam("ids", sorted(set(ids)), type_=ARRAY(String), unique=True))


# ---------------------------------------------------------------------------
# The effective merge
# ---------------------------------------------------------------------------


def _row_values(sample_file_id, part_key) -> ColumnElement:
    """The values of one row, or NULL where there is none.

    Read through an alias of its own, so a query that joins the table itself
    does not correlate the subquery to its row.
    """
    row = aliased(AcquisitionMetadata)
    return (
        select(row.values)
        .where(row.sample_file_id == sample_file_id, row.part_key == part_key)
        .correlate_except(row)
        .scalar_subquery()
    )


def _deployment_values(sample_file_id) -> ColumnElement | None:
    """What the deployment covering the file gives it: none until phase 4.

    Section 4.5: the deployment of the file's instrument whose period holds
    the file's start. The least specific source; until the table exists there
    is nothing to read, and the merge leaves the source out.
    """
    return None


def effective_values(sample_file_id, part_key=WHOLE_FILE) -> ColumnElement:
    """The effective acquisition metadata of a file, or of a part of it.

    The sources are merged least specific first, so that the more specific
    wins a field: the deployment, the file's row, the part's row. Then every
    field whose winning value is JSON null is dropped: the null cleared what
    was inherited. An object, never NULL: ``{}`` for a file with nothing.

    :param sample_file_id: The file: a column (correlated to the query it is
        read in) or a value.
    :param part_key: The part: a column or a value; the empty key, the whole
        file, reads the file's row alone.
    :return: A JSONB expression.
    """
    sources = [
        _deployment_values(sample_file_id),
        _row_values(sample_file_id, WHOLE_FILE),
    ]
    if not (isinstance(part_key, str) and part_key == WHOLE_FILE):
        # A part key column may hold the empty key too: the file's row is then
        # merged twice, which changes nothing.
        sources.append(_row_values(sample_file_id, part_key))
    merged = reduce(
        lambda less, more: less.op("||", return_type=JSONB)(more),
        [func.coalesce(source, _EMPTY) for source in sources if source is not None],
    )
    return func.jsonb_strip_nulls(merged, type_=JSONB)


# ---------------------------------------------------------------------------
# Values against the registry
# ---------------------------------------------------------------------------


def _check_value(field: MetadataField, value: Any) -> Any:
    """A value as it is stored under *field*, or a 422 saying why not.

    Null is kept as it is: it clears what a less specific source gives the
    field. A datetime is stored as an ISO 8601 instant in UTC, one without an
    offset read as UTC; a tags value keeps its order, each tag once.
    """
    if value is None:
        return None
    key, kind = field.key, field.type
    allowed = field.allowed_values or []
    if kind == "text":
        if not isinstance(value, str):
            raise _unprocessable(f"'{key}' takes text.")
        value = value.strip()
        if not value:
            raise _unprocessable(
                f"'{key}' takes no blank text: send null to clear it, or unset it."
            )
        if len(value) > MAX_TEXT:
            raise _unprocessable(f"'{key}' takes at most {MAX_TEXT} characters.")
        return value
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise _unprocessable(f"'{key}' takes a number.")
        try:
            finite = isfinite(value)
        except OverflowError:
            # An integer too large for a double.
            finite = False
        if not finite:
            raise _unprocessable(
                f"'{key}' takes a finite number within a double's range."
            )
        return value
    if kind == "datetime":
        if not isinstance(value, str):
            raise _unprocessable(f"'{key}' takes an ISO 8601 date and time.")
        try:
            instant = datetime.fromisoformat(value.strip())
        except ValueError:
            raise _unprocessable(
                f"'{key}' takes an ISO 8601 date and time, not '{value}'."
            ) from None
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=timezone.utc)
        try:
            return instant.astimezone(timezone.utc).isoformat()
        except OverflowError:
            # An offset that moves the instant out of years 1 to 9999.
            raise _unprocessable(
                f"'{key}' takes a date and time within years 1 to 9999 in UTC."
            ) from None
    if kind == "enum":
        if not isinstance(value, str) or value not in allowed:
            raise _unprocessable(f"'{key}' takes one of: {', '.join(allowed)}.")
        return value
    if kind == "tags":
        if not isinstance(value, list) or not all(isinstance(t, str) for t in value):
            raise _unprocessable(f"'{key}' takes a list of tags.")
        tags = [tag.strip() for tag in value]
        if any(not tag for tag in tags):
            raise _unprocessable(f"'{key}' takes no blank tag.")
        if len(set(tags)) != len(tags):
            raise _unprocessable(f"'{key}' takes each tag once.")
        if len(tags) > MAX_TAGS:
            raise _unprocessable(f"'{key}' takes at most {MAX_TAGS} tags.")
        unknown = [tag for tag in tags if allowed and tag not in allowed]
        if unknown:
            raise _unprocessable(
                f"'{key}' does not allow the tag: {', '.join(unknown)}."
            )
        return tags
    raise _unprocessable(f"'{key}' has a type no value is written as: {kind}.")


async def _checked_values(
    session: AsyncSession, changes: list[dict]
) -> dict[int, dict[str, Any]]:
    """Every change's values as they are stored, checked against the registry.

    :return: The stored values per change, by its index in *changes*.
    :raises HTTPException: 422 for a key the registry does not have, a value
        its field does not take, or a value on a retired field. A retired
        field may still be cleared with null, or unset.
    """
    keys = {key for change in changes for key in change["values"]}
    fields = {
        field.key: field
        for field in (
            await session.scalars(
                select(MetadataField).where(MetadataField.key.in_(keys))
            )
        )
    }
    unknown = sorted(keys - fields.keys())
    if unknown:
        raise _unprocessable(f"No metadata field has the key: {', '.join(unknown)}.")
    checked = {}
    for index, change in enumerate(changes):
        stored = {}
        for key, value in change["values"].items():
            field = fields[key]
            if field.retired_utc is not None and value is not None:
                raise _unprocessable(
                    f"'{key}' is retired: it takes no new value, only null or unset."
                )
            stored[key] = _check_value(field, value)
        checked[index] = stored
    return checked


# ---------------------------------------------------------------------------
# Who reads and who writes
# ---------------------------------------------------------------------------


async def _instruments(session: AsyncSession, file_ids) -> dict[str, str]:
    """The instrument of each file that exists, by file id."""
    rows = await session.execute(
        select(SampleFile.sample_file_id, SampleFile.instrument).where(
            SampleFile.sample_file_id == _ids(file_ids)
        )
    )
    return dict(rows.all())


async def _instrument_grants(
    instruments: set[str], user: User, min_role: str
) -> set[str]:
    """The instruments whose workspace gives *user* at least *min_role*."""
    granted = set()
    for instrument in instruments:
        if await access_granted(
            check_instrument_workspace_access(instrument, user, min_role)
        ):
            granted.add(instrument)
    return granted


async def writable_files(session: AsyncSession, user: User, file_ids) -> set[str]:
    """The files among *file_ids* whose acquisition metadata *user* may write.

    An editor of the file's instrument workspace writes (decision 3); the
    batches holding a sample of the file give no right to. A file that does
    not exist is in no one's set.
    """
    instrument_of = await _instruments(session, file_ids)
    granted = await _instrument_grants(set(instrument_of.values()), user, "editor")
    return {file_id for file_id, inst in instrument_of.items() if inst in granted}


async def _readable_files(session: AsyncSession, user: User, file_ids) -> set[str]:
    """The files among *file_ids* whose acquisition metadata *user* may read.

    A reader of the file's instrument workspace, and a reader of any
    workspace holding a sample of the file: the two paths of
    ``check_sample_file_instrument_access``.
    """
    instrument_of = await _instruments(session, file_ids)
    granted = await _instrument_grants(set(instrument_of.values()), user, "guest")
    readable = {file_id for file_id, inst in instrument_of.items() if inst in granted}
    # Superusers and global admins clear every instrument check above.
    rest = set(instrument_of) - readable
    if rest:
        readable |= set(
            await session.scalars(
                select(SampleItem.sample_file_id)
                .distinct()
                .join(
                    SampleBatch,
                    SampleBatch.sample_batch_id == SampleItem.sample_batch_id,
                )
                .join(Dataset, Dataset.dataset_id == SampleBatch.dataset_id)
                .join(
                    WorkspaceMember,
                    WorkspaceMember.workspace_id == Dataset.workspace_id,
                )
                .where(
                    SampleItem.sample_file_id == _ids(rest),
                    WorkspaceMember.user_id == user.id,
                )
            )
        )
    return readable


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


async def _read(
    session: AsyncSession, targets: list[tuple[str, str]], writable: set[str]
) -> list[dict]:
    """The records of *targets*, in their order, each with its effective merge."""
    if not targets:
        return []
    # Two arrays unnested side by side, numbered: two parameters for any
    # number of targets.
    wanted = (
        func.unnest(
            bindparam("file_ids", [f for f, _ in targets], type_=ARRAY(String)),
            bindparam("part_keys", [p for _, p in targets], type_=ARRAY(String)),
        )
        .table_valued(
            column("sample_file_id", String),
            column("part_key", String),
            with_ordinality="position",
        )
        .render_derived(name="wanted")
    )
    rows = await session.execute(
        select(
            wanted.c.sample_file_id,
            wanted.c.part_key,
            AcquisitionMetadata.values,
            AcquisitionMetadata.modified_utc,
            AcquisitionMetadata.modified_by_user_id,
            effective_values(wanted.c.sample_file_id, wanted.c.part_key).label(
                "effective"
            ),
        )
        .select_from(wanted)
        .outerjoin(
            AcquisitionMetadata,
            (AcquisitionMetadata.sample_file_id == wanted.c.sample_file_id)
            & (AcquisitionMetadata.part_key == wanted.c.part_key),
        )
        .order_by(wanted.c.position)
    )
    return [
        {
            "sample_file_id": row.sample_file_id,
            "part_key": row.part_key,
            "values": row.values or {},
            "effective": row.effective,
            "modified_utc": row.modified_utc,
            "modified_by_user_id": row.modified_by_user_id,
            "writable": row.sample_file_id in writable,
        }
        for row in rows
    ]


@api_controller()
async def get_acquisition_metadata(
    targets: list[tuple[str, str]] | None,
    user: User,
    sample_batch_id: str | None = None,
) -> dict:
    """The acquisition metadata of files and parts, or of a batch's files.

    Each record holds the row's own ``values`` (``{}`` where none was
    written), the ``effective`` merge a sample of it reads, who wrote the row
    last and when, and whether *user* may write it (``writable``).

    :param targets: (file, part) pairs, in the order the records come back;
        None for a batch's files.
    :param user: Who reads.
    :param sample_batch_id: The batch whose files are read, each as a whole
        and once, when *targets* is None.
    :raises ForbiddenAccessException: If *user* may not read the batch, or
        one of the files (a file that does not exist is not readable).
    """
    async with async_session() as session:
        if targets is None:
            await check_batch_access(sample_batch_id, user, "guest")
            file_ids = list(
                await session.scalars(
                    select(SampleItem.sample_file_id)
                    .distinct()
                    .where(SampleItem.sample_batch_id == sample_batch_id)
                    .order_by(SampleItem.sample_file_id)
                )
            )
            targets = [(file_id, WHOLE_FILE) for file_id in file_ids]
        else:
            file_ids = {file_id for file_id, _ in targets}
            if await _readable_files(session, user, file_ids) != file_ids:
                raise ForbiddenAccessException()
        writable = await writable_files(session, user, file_ids)
        records = await _read(session, targets, writable)
    return {
        "message": f"Acquisition metadata of {len(records)} files or parts retrieved.",
        "results": len(records),
        "data": records,
    }


async def effective_by_file(session: AsyncSession, file_ids) -> dict[str, dict]:
    """The effective acquisition metadata of each whole file, by file id.

    For a listing that carries every sample's: a sample reads its file's
    merge, as a sample names no part yet. A file with nothing reads ``{}``.
    """
    file_ids = sorted(set(file_ids))
    if not file_ids:
        return {}
    rows = await session.execute(
        select(
            SampleFile.sample_file_id, effective_values(SampleFile.sample_file_id)
        ).where(SampleFile.sample_file_id == _ids(file_ids))
    )
    return dict(rows.all())


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


async def _batches_of(session: AsyncSession, file_ids) -> list[str]:
    """The batches holding a sample of any of *file_ids*."""
    return sorted(
        await session.scalars(
            select(SampleItem.sample_batch_id)
            .distinct()
            .where(SampleItem.sample_file_id == _ids(file_ids))
        )
    )


async def _upsert(
    session: AsyncSession,
    targets: list[tuple[str, str]],
    stored: dict[str, Any],
    unset: tuple[str, ...],
    user: User,
    now: datetime,
) -> None:
    """One statement: set *stored* and unset *unset* on each (file, part) row.

    The row is made where there is none; the merge into one that exists
    happens in the database, so two writes of other fields keep each other's.
    """
    stmt = pg_insert(AcquisitionMetadata).values(
        [
            {
                "acquisition_metadata_id": gen_id(16),
                "sample_file_id": sample_file_id,
                "part_key": part_key,
                "values": stored,
                "created_utc": now,
                "modified_utc": now,
                "modified_by_user_id": user.id,
            }
            for sample_file_id, part_key in targets
        ]
    )
    merged = AcquisitionMetadata.values.op("||", return_type=JSONB)(
        stmt.excluded["values"]
    )
    if unset:
        merged = merged.op("-", return_type=JSONB)(cast(list(unset), ARRAY(Text)))
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=["sample_file_id", "part_key"],
            set_={
                "values": merged,
                "modified_utc": now,
                "modified_by_user_id": user.id,
            },
        )
    )


@api_controller()
async def write_acquisition_metadata(changes: list[dict], user: User) -> dict:
    """Set and unset fields on rows, all of them or none.

    Each change names ``sample_file_id``, ``part_key``, ``values`` (set, a
    null clearing an inherited value) and ``unset`` (removed, inherited
    again). The row is made where there is none, and deleted where no field
    is left. The merge into a row happens in the database, so two writes of
    other fields of one row keep each other's.

    :param changes: The changes, one per (file, part).
    :param user: Who writes; recorded on each row written.
    :raises ForbiddenAccessException: If *user* may not write one of the
        files, or one does not exist.
    :raises HTTPException: 422 for a value the registry refuses.
    :return: The records written, in the order of *changes*.
    """
    file_ids = {change["sample_file_id"] for change in changes}
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        writable = await writable_files(session, user, file_ids)
        if writable != file_ids:
            raise ForbiddenAccessException()
        checked = await _checked_values(session, changes)

        # One statement per distinct change: a bulk edit sets one value on
        # many files.
        groups: dict[tuple[str, tuple[str, ...]], list[int]] = defaultdict(list)
        for index, change in enumerate(changes):
            signature = json.dumps(checked[index], sort_keys=True)
            groups[signature, tuple(change["unset"])].append(index)
        for (_, unset), group in groups.items():
            stored = checked[group[0]]
            for start in range(0, len(group), INSERT_CHUNK):
                await _upsert(
                    session,
                    [
                        (changes[i]["sample_file_id"], changes[i]["part_key"])
                        for i in group[start : start + INSERT_CHUNK]
                    ],
                    stored,
                    unset,
                    user,
                    now,
                )
        await session.execute(
            delete(AcquisitionMetadata).where(
                AcquisitionMetadata.sample_file_id == _ids(file_ids),
                AcquisitionMetadata.values == _EMPTY,
            )
        )
        await session.commit()

        targets = [(c["sample_file_id"], c["part_key"]) for c in changes]
        records = await _read(session, targets, writable)
        batches = await _batches_of(session, file_ids)
    # Every batch holding a sample of a file reads the change: its open
    # sample lists reload.
    for sample_batch_id in batches:
        await emit_record_reload(record_type="sample", room=sample_batch_id)
    return {
        "message": f"Acquisition metadata of {len(records)} files or parts written.",
        "results": len(records),
        "data": records,
    }


async def acquisition_usage(session: AsyncSession, field_ids=None) -> dict[str, int]:
    """How many acquisition metadata rows write each field, a null included.

    :param session: An open session.
    :param field_ids: The fields to count, or ``None`` for every field.
    :return: The count per field id, leaving out a field no row writes.
    """
    stmt = (
        select(MetadataField.metadata_field_id, func.count())
        .select_from(MetadataField)
        .join(
            AcquisitionMetadata,
            AcquisitionMetadata.values.has_key(MetadataField.key),
        )
        .group_by(MetadataField.metadata_field_id)
    )
    if field_ids is not None:
        stmt = stmt.where(MetadataField.metadata_field_id.in_(field_ids))
    return dict((await session.execute(stmt)).all())
