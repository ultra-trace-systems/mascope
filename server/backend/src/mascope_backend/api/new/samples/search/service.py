"""
The finder's queries: which acquisition samples a filter selects for a user,
a page of them, and the facet counts that make a filter discoverable
(``docs/dev/sample_filters_and_metadata.md``, sections 4.1 and 4.2).

**The scope.** A sample is in the acquisition record when it is an
``ACQUISITION`` sample of an ``ACQUISITION`` batch in an instrument's system
workspace. A user finds the ones in the instrument workspaces where they are
at least guest; a superuser, and a global admin or owner, find every
instrument's, the bypasses every instrument-workspace check has
(``api.new.workspaces.dependencies``). Nothing in another person's workspace
is returned: an analysis copy of an acquisition sample is not in the
record, and neither is a sample someone cut by hand into a batch of their own.

**Reading a clause.** The filter is resolved against the database before the
query, so that every key is compared as its Python definition gives it
rather than as a SQL imitation of it: a chemistry key becomes the ionization
modes that share it, an instrument key the spellings ``sample_file`` records
it under, a method key the method names it stands for. ``datetime_utc`` is
compared with the column directly. The m/z bounds are ``sample_view``'s: the
scan ranges of the stream a sample reads, else its file's. ``ms2`` reads the
sample's MS2 groups in ``ms2_group`` as the samples listing counts them
(:func:`~mascope_backend.api.new.ms2.inventory.meets_window`).

**Facets** count the samples per value of each clause. A clause's facet is
counted under every other clause of the filter but not its own, so choosing
one instrument still shows how many samples the others hold, and the time
histogram still shows the months outside the range brushed on it. The month
is the UTC month of the sample's start, and an m/z range is each end rounded
to the nearest :data:`MZ_FACET_STEP`, which is how a method's range is picked
without knowing its exact bounds. The ``ms2`` facet counts the samples
with an MS2 group and those without. Every bucket, the null ones included,
is selected back by a clause (``filter_schema``'s module docstring): an m/z
range by ``rounded``, compared through the same :func:`_rounded`, and a null
bucket by the null of its clause.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import ColumnElement, Select, and_, func, or_, outerjoin, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from mascope_backend.api.controllers.sample.files.sample_files_controller import (
    count_items_by_file,
)
from mascope_backend.api.lib.api_features import api_controller
from mascope_backend.api.lib.sorting import order_by_column
from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.api.new.ms2.inventory import meets_window
from mascope_backend.api.new.samples.search.filter_schema import (
    MZ_FACET_STEP,
    SampleFilter,
)
from mascope_backend.api.new.samples.search.schema import SampleSearchSortColumn
from mascope_backend.db import (
    Dataset,
    IonizationMode,
    Ms2Group,
    Sample,
    SampleBatch,
    SampleFile,
    User,
    Workspace,
    WorkspaceMember,
    async_session,
)
from mascope_backend.method_keys import chemistry_key, instrument_key, method_key


#: The batch and sample type of the acquisition record.
ACQUISITION = "ACQUISITION"

#: The facets, one per clause, in the order the response lists them.
FACETS = (
    "datetime_utc",
    "instrument",
    "chemistry",
    "polarity",
    "mz_range",
    "instrument_type",
    "method",
    "ms2",
)

#: A sample's start month, in UTC whatever the session's time zone.
_MONTH = func.to_char(func.timezone("UTC", Sample.datetime_utc), "YYYY-MM")


def _rounded(bound) -> ColumnElement:
    """An m/z bound rounded half up to the nearest :data:`MZ_FACET_STEP`.

    ``floor(x + 0.5)`` rather than ``round()``, whose ties on a double
    Postgres leaves to the platform.
    """
    return func.floor(bound / MZ_FACET_STEP + 0.5) * MZ_FACET_STEP


def _holds_a_group(*where: ColumnElement) -> ColumnElement:
    """Whether the sample holds an MS2 group, of those *where* keeps.

    A sample's groups are its file's that :func:`meets_window` gives it, the
    ones the samples listing counts (``ms2_group_count``).
    """
    return (
        select(Ms2Group.sample_file_id)
        .where(
            Ms2Group.sample_file_id == Sample.sample_file_id,
            meets_window(Sample.polarity, Sample.t0, Sample.t1),
            *where,
        )
        .correlate(Sample)
        .exists()
    )


def _mz_condition(form: str, ends: tuple[float, float] | None) -> ColumnElement:
    """The ``mz_range`` clause's condition, in any of its forms."""
    if form == "none":
        # The facet's null bucket: either end missing.
        return or_(Sample.mz_min.is_(None), Sample.mz_max.is_(None))
    low, high = ends
    if form == "covers":
        return and_(Sample.mz_min <= low, Sample.mz_max >= high)
    if form == "overlaps":
        return and_(Sample.mz_min <= high, Sample.mz_max >= low)
    # rounded: the ends as the facet groups them, through the same rounding.
    return and_(_rounded(Sample.mz_min) == low, _rounded(Sample.mz_max) == high)


def _ms2_condition(ms2) -> ColumnElement:
    """The ``ms2`` clause's condition, in either of its forms."""
    if ms2.has is not None:
        return _holds_a_group() if ms2.has else ~_holds_a_group()
    precursor = ms2.precursor
    where = [
        Ms2Group.parent_peak_mz.between(
            precursor.mz - precursor.tolerance, precursor.mz + precursor.tolerance
        )
    ]
    if precursor.activation_kind is not None:
        where.append(Ms2Group.activation_kind == precursor.activation_kind)
    if precursor.nce is not None:
        # A group with no NCE compares as NULL, which no range holds.
        where.append(Ms2Group.nce.between(*precursor.nce))
    return _holds_a_group(*where)


def sees_every_instrument(user: User) -> bool:
    """Whether *user* finds every instrument's samples without membership.

    Superusers bypass the workspace layer, and global admins and owners are
    members of every instrument workspace (``docs/authorization.md``).
    """
    return user.is_superuser or (
        user.role_id is not None
        and user.role_id >= auth_settings.ROLE_ACCESS_LEVELS["admin"]
    )


def in_scope(stmt: Select, user: User) -> Select:
    """Restrict a select over :class:`Sample` to the acquisition record *user* reads.

    Joins the sample's batch, dataset and workspace, so a caller may select
    their columns too.
    """
    stmt = (
        stmt.join(SampleBatch, SampleBatch.sample_batch_id == Sample.sample_batch_id)
        .join(Dataset, Dataset.dataset_id == SampleBatch.dataset_id)
        .join(Workspace, Workspace.workspace_id == Dataset.workspace_id)
        .where(
            SampleBatch.sample_batch_type == ACQUISITION,
            Sample.sample_item_type == ACQUISITION,
            Workspace.is_system.is_(True),
        )
    )
    if sees_every_instrument(user):
        return stmt
    # Any membership reads: every workspace role is guest or above.
    return stmt.where(
        Dataset.workspace_id.in_(
            select(WorkspaceMember.workspace_id).where(
                WorkspaceMember.user_id == user.id
            )
        )
    )


@dataclass(frozen=True)
class _Mode:
    """What the chemistry clause and facet read of an ionization mode."""

    chemistry: str
    name: str


async def _modes(session: AsyncSession) -> dict[str, _Mode]:
    """Every ionization mode, with its chemistry key."""
    rows = await session.execute(
        select(
            IonizationMode.ionization_mode_id,
            IonizationMode.ionization_mechanism_ids,
            IonizationMode.ionization_mode_name,
        )
    )
    return {
        mode_id: _Mode(chemistry=chemistry_key(mechanisms), name=name)
        for mode_id, mechanisms, name in rows
    }


async def _spellings(session: AsyncSession, keys: list[str]) -> list[str]:
    """The ``sample_file.instrument`` values whose instrument key is one of *keys*."""
    wanted = set(keys)
    names = await session.scalars(select(SampleFile.instrument).distinct())
    return sorted(name for name in names if instrument_key(name) in wanted)


async def _method_files(session: AsyncSession, keys: list[str]) -> list[str]:
    """The ``sample_file.method_file`` values whose method key is one of *keys*."""
    wanted = set(keys)
    names = await session.scalars(
        select(SampleFile.method_file)
        .distinct()
        .where(SampleFile.method_file.is_not(None))
    )
    return sorted(name for name in names if method_key(name) in wanted)


async def _conditions(
    session: AsyncSession, sample_filter: SampleFilter, modes: dict[str, _Mode]
) -> dict[str, ColumnElement]:
    """One condition per clause the filter gives, keyed by the clause."""
    conditions: dict[str, ColumnElement] = {}

    span = sample_filter.datetime_utc
    if span is not None:
        # Compared with the column itself, an instant: the bounds are UTC
        # already (filter_schema), and the range is half-open.
        ends = []
        if span.from_ is not None:
            ends.append(Sample.datetime_utc >= span.from_)
        if span.to is not None:
            ends.append(Sample.datetime_utc < span.to)
        if ends:
            conditions["datetime_utc"] = and_(*ends)

    if sample_filter.instrument is not None:
        conditions["instrument"] = Sample.instrument.in_(
            await _spellings(session, sample_filter.instrument)
        )

    if sample_filter.chemistry is not None:
        keys = set(sample_filter.chemistry)
        named = Sample.ionization_mode_id.in_(
            sorted(mode_id for mode_id, mode in modes.items() if mode.chemistry in keys)
        )
        # The null is the facet's null bucket: no mode, or an id naming none.
        conditions["chemistry"] = (
            or_(
                named,
                Sample.ionization_mode_id.is_(None),
                Sample.ionization_mode_id.not_in(sorted(modes)),
            )
            if None in keys
            else named
        )

    if sample_filter.polarity is not None:
        named = Sample.polarity.in_(
            [value for value in sample_filter.polarity if value is not None]
        )
        conditions["polarity"] = (
            or_(named, Sample.polarity.is_(None))
            if None in sample_filter.polarity
            else named
        )

    if sample_filter.mz_range is not None:
        conditions["mz_range"] = _mz_condition(*sample_filter.mz_range.form)

    if sample_filter.instrument_type is not None:
        conditions["instrument_type"] = Sample.instrument_type.in_(
            sample_filter.instrument_type
        )

    if sample_filter.method is not None:
        named = Sample.method_file.in_(
            await _method_files(session, sample_filter.method)
        )
        # The empty key is "no method name", which a file recording none has too.
        conditions["method"] = (
            or_(named, Sample.method_file.is_(None))
            if "" in sample_filter.method
            else named
        )

    if sample_filter.ms2 is not None:
        conditions["ms2"] = _ms2_condition(sample_filter.ms2)

    return conditions


@dataclass(frozen=True)
class Selection:
    """A filter resolved for one user, to apply to any select over :class:`Sample`.

    What the finder pages and counts through, and what a batch built from a
    filter copies: one definition of "the samples this filter selects".
    """

    user: User
    conditions: dict[str, ColumnElement]
    modes: dict[str, _Mode]

    def apply(self, stmt: Select) -> Select:
        """Keep a select to the acquisition record the user reads, filtered.

        :param stmt: A select whose FROM starts at :class:`Sample`.
        :return: The select, scoped and filtered.
        """
        return in_scope(stmt, self.user).where(*self.conditions.values())


async def resolve(
    session: AsyncSession, sample_filter: SampleFilter, user: User
) -> Selection:
    """Resolve *sample_filter* for *user* against the database.

    Looks up what the filter's keys stand for (the module's docstring): the
    ionization modes, always, as the chemistry clause and facet read them,
    and the recorded instrument and method names when the filter names any.

    :param session: The session the lookups run in.
    :param sample_filter: The filter.
    :param user: The caller, whose workspaces bound the scope.
    :return: The selection.
    """
    modes = await _modes(session)
    return Selection(
        user=user,
        conditions=await _conditions(session, sample_filter, modes),
        modes=modes,
    )


def _row(row, item_counts: dict[str, int]) -> dict:
    """One found sample, as the search answers it.

    :param row: The sample's columns.
    :param item_counts: How many samples the caller can open of each file on
        the page; a file with none is absent.
    """
    return {
        "sample_item_id": row.sample_item_id,
        "sample_item_name": row.sample_item_name,
        "sample_batch_id": row.sample_batch_id,
        "sample_batch_name": row.sample_batch_name,
        "dataset_id": row.dataset_id,
        "workspace_id": row.workspace_id,
        "sample_file_id": row.sample_file_id,
        "filename": row.filename,
        "instrument": row.instrument,
        "instrument_type": row.instrument_type,
        "datetime_utc": row.datetime_utc,
        "polarity": row.polarity,
        "ionization_mode_id": row.ionization_mode_id,
        "ionization_mode_name": row.ionization_mode_name,
        "chemistry": (
            None
            if row.ionization_mode_id is None
            else chemistry_key(row.ionization_mechanism_ids)
        ),
        "method_file": row.method_file,
        "method": method_key(row.method_file),
        "mz_min": row.mz_min,
        "mz_max": row.mz_max,
        "t0": row.t0,
        "t1": row.t1,
        "length": row.length,
        "tic": row.tic,
        "sample_item_count": item_counts.get(row.sample_file_id, 0),
    }


@api_controller()
async def search_samples(
    user: User,
    sample_filter: SampleFilter,
    sort: SampleSearchSortColumn = "datetime_utc",
    order: str = "asc",
    page: int = 0,
    limit: int = 100,
) -> dict:
    """A page of the acquisition samples *sample_filter* finds for *user*.

    :param user: The caller.
    :param sample_filter: The filter.
    :param sort: The column the page is ordered by.
    :param order: ``"asc"`` or ``"desc"``.
    :param page: The page, from 0.
    :param limit: Samples per page.
    :return: ``{"data": [...], "total": N, "filter": {...}}``: the page, how
        many samples the filter finds in all, and the filter as the server
        read it (normalised, :meth:`SampleFilter.canonical`). Each row's
        ``sample_item_count`` is its file's in Raw files: the samples cut from
        the file, in any workspace the caller is a member of
        (:func:`count_items_by_file`).
    """
    columns = select(
        Sample.sample_item_id,
        Sample.sample_item_name,
        Sample.sample_batch_id,
        Sample.sample_file_id,
        Sample.filename,
        Sample.instrument,
        Sample.instrument_type,
        Sample.datetime_utc,
        Sample.polarity,
        Sample.ionization_mode_id,
        Sample.method_file,
        Sample.mz_min,
        Sample.mz_max,
        Sample.t0,
        Sample.t1,
        Sample.length,
        Sample.tic,
        SampleBatch.sample_batch_name,
        Dataset.dataset_id,
        Dataset.workspace_id,
        IonizationMode.ionization_mode_name,
        IonizationMode.ionization_mechanism_ids,
    ).select_from(
        outerjoin(
            Sample,
            IonizationMode,
            IonizationMode.ionization_mode_id == Sample.ionization_mode_id,
        )
    )
    tiebreak = Sample.sample_item_id
    async with async_session() as session:
        selection = await resolve(session, sample_filter, user)
        total = await session.scalar(
            selection.apply(select(func.count()).select_from(Sample))
        )
        stmt = (
            selection.apply(columns)
            .order_by(
                order_by_column(
                    Sample, sort, order, SampleSearchSortColumn
                ).nulls_last(),
                tiebreak.desc() if order == "desc" else tiebreak,
            )
            .offset(page * limit)
            .limit(limit)
        )
        rows = (await session.execute(stmt)).all()
        item_counts = await count_items_by_file(
            session,
            sorted({row.sample_file_id for row in rows}),
            user.id,
            user.is_superuser,
        )
    return {
        "message": "Samples found.",
        "data": [_row(row, item_counts) for row in rows],
        "total": total,
        "filter": sample_filter.canonical(),
    }


def _same(value):
    """A facet value that is the column's value as it is."""
    return value


def _counted(rows: Iterable, key=_same, label=None) -> dict:
    """Fold grouped ``(value, count)`` rows into facet buckets, by a key.

    :param rows: The grouped rows, each its column value and its count.
    :param key: The facet value of a column value; rows of one facet value
        add up.
    :param label: The label of a facet value, from the counts of the column
        values folded into it; no label when not given.
    :return: Facet value -> its bucket, without the value.
    """
    counts: Counter = Counter()
    folded: dict = defaultdict(Counter)
    for value, count in rows:
        counts[key(value)] += count
        folded[key(value)][value] += count
    return {
        value: (
            {"count": count}
            if label is None
            else {"count": count, "label": label(folded[value])}
        )
        for value, count in counts.items()
    }


def _ordered(buckets: dict, *, by_value: bool = False) -> list[dict]:
    """Facet buckets as a list: by value, or by count and then value.

    The bucket of no value (no chemistry, no m/z range) is last; an m/z
    range, a pair, is a list.
    """

    def value_key(value) -> tuple:
        return (value is None, value if value is not None else 0)

    entries = sorted(
        buckets.items(),
        key=(
            (lambda item: value_key(item[0]))
            if by_value
            else (lambda item: (-item[1]["count"], value_key(item[0])))
        ),
    )
    return [
        {"value": list(value) if isinstance(value, tuple) else value, **bucket}
        for value, bucket in entries
    ]


def _with_and_without(buckets: dict) -> list[dict]:
    """A yes-or-no facet's buckets: true first, then false."""
    return [
        {"value": value, **buckets[value]}
        for value in (True, False)
        if value in buckets
    ]


def _most_counted(spellings: Counter) -> str:
    """The spelling most of an instrument's samples are recorded under."""
    return min(spellings.items(), key=lambda item: (-item[1], item[0]))[0]


def _mode_names(mode_ids: Counter, modes: dict[str, _Mode]) -> str | None:
    """The names of a chemistry's ionization modes, for its label."""
    return " / ".join(sorted({modes[m].name for m in mode_ids if m in modes})) or None


#: What each facet groups the samples on: the columns of its value.
_GROUPED_ON = {
    "datetime_utc": (_MONTH,),
    "instrument": (Sample.instrument,),
    "chemistry": (Sample.ionization_mode_id,),
    "polarity": (Sample.polarity,),
    "mz_range": (_rounded(Sample.mz_min), _rounded(Sample.mz_max)),
    "instrument_type": (Sample.instrument_type,),
    "method": (Sample.method_file,),
    "ms2": (_holds_a_group(),),
}


async def _grouped(
    session: AsyncSession, selection: Selection
) -> tuple[int, dict[str, list[tuple]]]:
    """Every facet's counts per grouped value, and the total, in one query.

    One pass over the scope: each sample's grouped values, and whether each
    clause holds for it, are read once, and every facet is a grouping set
    counted under the clauses but its own (``count(*) FILTER``). Counted
    facet by facet instead, each count would read every sample again, and a
    sample's m/z bounds are read from its stream's census per row.

    :return: The samples the whole filter finds, and per facet its
        ``(grouped value, count)`` pairs, the grouped value a tuple of the
        facet's columns. A value no sample holds under the other clauses is
        left out.
    """
    labels = {
        name: [f"{name}_{i}" for i in range(len(columns))]
        for name, columns in _GROUPED_ON.items()
    }
    holds = {clause: f"holds_{clause}" for clause in selection.conditions}
    scoped = in_scope(
        select(
            *(
                column.label(label)
                for name, columns in _GROUPED_ON.items()
                for column, label in zip(columns, labels[name], strict=True)
            ),
            *(
                condition.label(holds[clause])
                for clause, condition in selection.conditions.items()
            ),
        ).select_from(Sample),
        selection.user,
    ).subquery("scoped")

    def counted(leaving_out: str | None = None):
        kept = [
            scoped.c[label] for clause, label in holds.items() if clause != leaving_out
        ]
        return func.count().filter(and_(*kept)) if kept else func.count()

    keys = [label for name in FACETS for label in labels[name]]
    # GROUPING() marks each key a grouping set leaves out with a bit, the
    # first key the highest: a facet's set leaves out every key but its own.
    every = (1 << len(keys)) - 1
    facet_of = {
        every
        & ~sum(1 << (len(keys) - 1 - keys.index(label)) for label in labels[name]): name
        for name in FACETS
    }
    stmt = select(
        func.grouping(*(scoped.c[key] for key in keys)).label("grouping"),
        *(scoped.c[key] for key in keys),
        counted().label("total"),
        *(counted(name).label(f"n_{name}") for name in FACETS),
    ).group_by(
        func.grouping_sets(
            *(tuple_(*(scoped.c[label] for label in labels[name])) for name in FACETS),
            tuple_(),
        )
    )
    total = 0
    grouped: dict[str, list[tuple]] = {name: [] for name in FACETS}
    for row in (await session.execute(stmt)).mappings():
        if row["grouping"] == every:
            total = row["total"]
            continue
        name = facet_of[row["grouping"]]
        if row[f"n_{name}"]:
            grouped[name].append(
                (tuple(row[label] for label in labels[name]), row[f"n_{name}"])
            )
    return total, grouped


def _facets(grouped: dict[str, list[tuple]], modes: dict[str, _Mode]) -> dict:
    """The facets' buckets, from their grouped counts."""

    def chemistry(mode_id):
        return modes[mode_id].chemistry if mode_id in modes else None

    def one(name: str) -> list[tuple]:
        return [(value, count) for (value,), count in grouped[name]]

    return {
        "datetime_utc": _ordered(_counted(one("datetime_utc")), by_value=True),
        "instrument": _ordered(
            _counted(one("instrument"), key=instrument_key, label=_most_counted)
        ),
        "chemistry": _ordered(
            _counted(
                one("chemistry"),
                key=chemistry,
                label=lambda mode_ids: _mode_names(mode_ids, modes),
            )
        ),
        "polarity": _ordered(_counted(one("polarity"))),
        "mz_range": _ordered(
            _counted(
                (None if low is None or high is None else (low, high), count)
                for (low, high), count in grouped["mz_range"]
            ),
            by_value=True,
        ),
        "instrument_type": _ordered(_counted(one("instrument_type"))),
        "method": _ordered(_counted(one("method"), key=method_key)),
        "ms2": _with_and_without(_counted(one("ms2"))),
    }


@api_controller()
async def sample_facets(user: User, sample_filter: SampleFilter) -> dict:
    """The counts per value of each clause, under *sample_filter*, for *user*.

    Each clause's facet is counted under the filter's other clauses and not
    its own (the module's docstring). Every bucket is ``{"value", "count"}``,
    and the instrument's and chemistry's also carry a ``label``: the spelling
    most of the instrument's samples are recorded under, and the names of
    the ionization modes of the chemistry. A bucket whose value is null
    counts the samples with none (no chemistry, no m/z range), so each
    facet's counts add up to the samples it was counted over. The ``ms2``
    facet's values are true, the samples with an MS2 group, and false.

    :param user: The caller.
    :param sample_filter: The filter.
    :return: ``{"total": N, "facets": {clause: [bucket, ...]}, "filter": {...}}``,
        ``total`` the samples the whole filter finds.
    """
    async with async_session() as session:
        selection = await resolve(session, sample_filter, user)
        total, grouped = await _grouped(session, selection)
    return {
        "message": "Sample facets counted.",
        "total": total,
        "facets": _facets(grouped, selection.modes),
        "filter": sample_filter.canonical(),
    }
