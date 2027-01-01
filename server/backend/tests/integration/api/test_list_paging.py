"""
Integration tests: a paged list breaks ties in its sort by the row's key.

The list controllers sorted by the caller's column alone, and a paged request
that named no sort had no ORDER BY at all. Postgres promises no order among
rows that tie on the sort column, so from one query to the next one page
could repeat a row another page listed and leave a third out. Each list now
orders through ``order_by_clauses``: the sort column, then the row's primary
key (both ids of an association), then the collection where
``show_target_collection`` lists a row once per collection, all in the sort's
direction. A paged request with no sort is ordered by that key alone; a
request with neither a sort nor a page keeps sending no ORDER BY.

Each list gets rows that tie on one sortable column, written in an order that
is neither their key order nor its reverse, so a list ordered by the tied
column alone comes back in the order the rows were written and fails. The
lists are called as their routes call them, with the arguments a route would
pass, against a real database, because the order is Postgres'.
"""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import delete, event, inspect, text

from mascope_backend.api.controllers.attribute_templates.attribute_templates_controller import (
    get_attribute_templates,
)
from mascope_backend.api.controllers.dataset.dataset_controller import get_datasets
from mascope_backend.api.controllers.ionization_mechanisms.ionization_mechanisms_controller import (
    get_ionization_mechanisms,
)
from mascope_backend.api.controllers.match.collections.match_collections_controller import (
    get_match_collections,
)
from mascope_backend.api.controllers.match.compounds.match_compounds_controller import (
    get_match_compounds,
)
from mascope_backend.api.controllers.match.ions.match_ions_controller import (
    get_match_ions,
)
from mascope_backend.api.controllers.match.isotopes.match_isotopes_controller import (
    get_match_isotopes,
)
from mascope_backend.api.controllers.match.samples.match_samples_controller import (
    get_match_samples,
)
from mascope_backend.api.controllers.sample.batches.sample_batches_controller import (
    get_sample_batches,
)
from mascope_backend.api.controllers.sample.items.sample_items_controller import (
    get_sample_items,
)
from mascope_backend.api.controllers.target.associations.target_collection_in_sample_batch_controller import (
    get_target_collections_in_sample_batch,
)
from mascope_backend.api.controllers.target.associations.target_compound_in_target_collection_controller import (
    get_target_compound_in_target_collection,
)
from mascope_backend.api.controllers.target.collections.target_collections_controller import (
    get_target_collections,
)
from mascope_backend.api.controllers.target.compounds.target_compounds_controller import (
    get_target_compounds,
)
from mascope_backend.api.controllers.target.ions.target_ions_controller import (
    get_target_ions,
)
from mascope_backend.api.controllers.target.isotopes.target_isotopes_controller import (
    get_target_isotopes,
)
from mascope_backend.api.new.instrument_configs.service import get_instrument_configs
from mascope_backend.api.new.users.service import get_users
from mascope_backend.api.new.workspaces.dependencies import ALL_WORKSPACES
from mascope_backend.db import (
    AttributeTemplate,
    Dataset,
    InstrumentFunction,
    IonizationMechanism,
    IonizationMode,
    MatchCollection,
    MatchCompound,
    MatchIon,
    MatchIsotope,
    MatchSample,
    Sample,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCollection,
    TargetCollectionInSampleBatch,
    TargetCompound,
    TargetCompoundInTargetCollection,
    TargetIon,
    TargetIsotope,
    User,
    Workspace,
)
from mascope_backend.db.id import gen_id


_NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)

#: Rows per list that tie on the sorted column.
_N = 4

#: The order each list's rows are written in: neither their key order nor
#: its reverse, so a sort that falls back on the order rows were written in
#: lists them wrong both ways.
_WRITE_ORDER = (2, 0, 3, 1)


def _keys(model: Any) -> list[str]:
    """``_N`` ids for ``model``'s one-column key, in their sorted order.

    They share a prefix and end in a digit, so their order is the digit's,
    in Python and in any Postgres collation alike."""
    (column,) = inspect(model).primary_key
    prefix = gen_id(column.type.length - 1)
    return [f"{prefix}{n}" for n in range(_N)]


def _written(rows: list) -> list:
    return [rows[n] for n in _WRITE_ORDER]


@pytest_asyncio.fixture(scope="module", autouse=True)
async def paging_sample_view(async_engine):
    """``sample_view``, which ``Base.metadata.create_all`` does not create:
    the match ion and match compound lists join it."""
    async with async_engine.begin() as conn:
        await conn.execute(text(Sample.drop_view()))
        await conn.execute(text(Sample.create_view()))


@pytest_asyncio.fixture(scope="module")
async def world(async_session_factory, test_users, roles):
    """Four rows per list that tie on one sortable column.

    One workspace holds four ANALYSIS datasets; the first holds four batches,
    and the first batch four sample items, one file each, all of one mode
    that uses four mechanisms. Four collections share a name and are all on
    that batch. Four compounds share a name and formula, and each is in the
    first two collections. The first compound has four ions, the first ion
    four isotopes. The first item has a match isotope per isotope, a match
    ion per ion, a match compound per compound and a match collection per
    collection; each item has its match sample. One instrument has four
    method files, four templates share a name, and four users were
    registered at the same moment.

    The rows of each kind are written one INSERT at a time in
    ``_WRITE_ORDER``.
    """
    ids = SimpleNamespace(workspace=gen_id(), token=gen_id(12))
    ids.datasets = _keys(Dataset)
    ids.batches = _keys(SampleBatch)
    ids.files = _keys(SampleFile)
    ids.items = _keys(SampleItem)
    ids.mechanisms = _keys(IonizationMechanism)
    ids.mechanism_names = [f"paging {ids.token} {n}" for n in range(_N)]
    ids.mode = gen_id()
    ids.collections = _keys(TargetCollection)
    ids.compounds = _keys(TargetCompound)
    ids.ions = _keys(TargetIon)
    ids.isotopes = _keys(TargetIsotope)
    ids.match_isotopes = _keys(MatchIsotope)
    ids.match_ions = _keys(MatchIon)
    ids.match_compounds = _keys(MatchCompound)
    ids.match_samples = _keys(MatchSample)
    ids.match_collections = _keys(MatchCollection)
    ids.configs = _keys(InstrumentFunction)
    ids.templates = _keys(AttributeTemplate)
    ids.instrument = f"Paging{gen_id(8)}"
    # Ids far above the sequence, so they cannot meet a user it numbers.
    base = 2_000_000_000 + 10 * secrets.randbelow(10**7)
    ids.users = [base + n for n in range(_N)]
    ids.collection_name = f"Paging Collection {ids.token}"
    ids.compound_name = f"Paging Compound {ids.token}"
    ids.owner = test_users["owner"]
    # The first two collections: each compound is in both.
    shown = ids.collections[:2]

    async with async_session_factory() as session:

        async def write(rows):
            for row in _written(rows):
                session.add(row)
                await session.flush()

        session.add(
            Workspace(
                workspace_id=ids.workspace,
                workspace_name=f"Paging WS {ids.workspace}",
                workspace_description="List paging test workspace",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        await session.flush()
        await write(
            [
                Dataset(
                    dataset_id=dataset,
                    workspace_id=ids.workspace,
                    dataset_name=f"Paging DS {dataset}",
                    dataset_description="List paging test dataset",
                    dataset_type="ANALYSIS",
                    dataset_utc_created=_NOW,
                )
                for dataset in ids.datasets
            ]
        )
        await write(
            [
                SampleBatch(
                    sample_batch_id=batch,
                    dataset_id=ids.datasets[0],
                    sample_batch_name=f"Paging Batch {batch}",
                    sample_batch_utc_created=_NOW,
                    polarity="+",
                )
                for batch in ids.batches
            ]
        )
        await write(
            [
                IonizationMechanism(
                    ionization_mechanism_id=mechanism,
                    ionization_mechanism_polarity="+",
                    ionization_mechanism=name,
                )
                for mechanism, name in zip(
                    ids.mechanisms, ids.mechanism_names, strict=True
                )
            ]
        )
        session.add(
            IonizationMode(
                ionization_mode_id=ids.mode,
                ionization_mode_name="Paging Mode",
                ionization_mode_polarity="+",
                ionization_mechanism_ids=list(ids.mechanisms),
            )
        )
        for file in ids.files:
            session.add(
                SampleFile(
                    sample_file_id=file,
                    filename=f"test-orbion_{file}.raw",
                    instrument="test-orbion",
                    datetime=_NOW.replace(tzinfo=None),
                    datetime_utc=_NOW,
                    length=60.0,
                    range={"min": 0, "max": 500},
                    polarity="+",
                )
            )
        await session.flush()
        await write(
            [
                SampleItem(
                    sample_item_id=item,
                    sample_batch_id=ids.batches[0],
                    sample_file_id=file,
                    ionization_mode_id=ids.mode,
                    sample_item_name="Paging Item",
                    sample_item_type="ANALYSIS",
                    sample_item_attributes={},
                    polarity="+",
                    tic=1000.0,
                    t0=0.0,
                    t1=60.0,
                    sample_item_utc_created=_NOW,
                )
                for item, file in zip(ids.items, ids.files, strict=True)
            ]
        )
        await write(
            [
                TargetCollection(
                    target_collection_id=collection,
                    target_collection_name=ids.collection_name,
                    workspace_id=ids.workspace,
                )
                for collection in ids.collections
            ]
        )
        await write(
            [
                TargetCompound(
                    target_compound_id=compound,
                    target_compound_name=ids.compound_name,
                    target_compound_formula="C6H12O6",
                )
                for compound in ids.compounds
            ]
        )
        await write(
            [
                TargetCollectionInSampleBatch(
                    target_collection_id=collection, sample_batch_id=ids.batches[0]
                )
                for collection in ids.collections
            ]
        )
        for collection in shown:
            await write(
                [
                    TargetCompoundInTargetCollection(
                        target_compound_id=compound, target_collection_id=collection
                    )
                    for compound in ids.compounds
                ]
            )
        await write(
            [
                TargetIon(
                    target_ion_id=ion,
                    target_compound_id=ids.compounds[0],
                    ionization_mechanism_id=mechanism,
                    target_ion_formula="C6H13O6+",
                )
                for ion, mechanism in zip(ids.ions, ids.mechanisms, strict=True)
            ]
        )
        await write(
            [
                TargetIsotope(
                    target_isotope_id=isotope,
                    target_ion_id=ids.ions[0],
                    target_isotope_formula="C6H13O6+",
                    mz=181.07,
                    relative_abundance=1.0,
                    resolution="HIGH",
                )
                for isotope in ids.isotopes
            ]
        )
        await write(
            [
                MatchIsotope(
                    match_isotope_id=match,
                    target_isotope_id=isotope,
                    sample_item_id=ids.items[0],
                    sample_peak_id=gen_id(20),
                    sample_peak_mz=181.07,
                    sample_peak_intensity=1.0,
                    sample_peak_intensity_relative=1.0,
                    sample_peak_tof=0.0,
                    match_abundance_error=0.0,
                    match_mz_error=0.0,
                    match_score=0.9,
                    match_isotope_utc_created=_NOW,
                )
                for match, isotope in zip(ids.match_isotopes, ids.isotopes, strict=True)
            ]
        )
        scores = {
            "match_score": 0.9,
            "match_category": 1,
            "sample_peak_intensity_sum": 1.0,
        }
        await write(
            [
                MatchIon(
                    match_ion_id=match,
                    sample_item_id=ids.items[0],
                    target_ion_id=ion,
                    **scores,
                )
                for match, ion in zip(ids.match_ions, ids.ions, strict=True)
            ]
        )
        await write(
            [
                MatchCompound(
                    match_compound_id=match,
                    sample_item_id=ids.items[0],
                    target_compound_id=compound,
                    **scores,
                )
                for match, compound in zip(
                    ids.match_compounds, ids.compounds, strict=True
                )
            ]
        )
        await write(
            [
                MatchSample(match_sample_id=match, sample_item_id=item, **scores)
                for match, item in zip(ids.match_samples, ids.items, strict=True)
            ]
        )
        await write(
            [
                MatchCollection(
                    match_collection_id=match,
                    sample_item_id=ids.items[0],
                    target_collection_id=collection,
                    **scores,
                )
                for match, collection in zip(
                    ids.match_collections, ids.collections, strict=True
                )
            ]
        )
        await write(
            [
                InstrumentFunction(
                    instrument_function_id=config,
                    instrument=ids.instrument,
                    method_file=f"paging-{config}.meth",
                    datetime_utc=_NOW,
                )
                for config in ids.configs
            ]
        )
        await write(
            [
                AttributeTemplate(
                    attribute_template_id=template, name=f"Paging {ids.token}"
                )
                for template in ids.templates
            ]
        )
        await write(
            [
                User(
                    id=user,
                    email=f"paging-{ids.token}-{n}@test.com",
                    username=f"paging_{ids.token}_{n}",
                    hashed_password="123456",
                    role_id=roles["guest"].role_id,
                    registered_at=_NOW.replace(tzinfo=None),
                )
                for n, user in enumerate(ids.users)
            ]
        )
        await session.commit()

    # What each list holds, in the order of its key: one-column keys as
    # one-tuples, a row listed once per collection as (its id, collection).
    def one(values):
        return [(value,) for value in values]

    def per_collection(values):
        return [(value, collection) for value in values for collection in shown]

    ids.rows = {
        "configs": one(ids.configs),
        "match_isotopes": one(ids.match_isotopes),
        "mechanisms": one(ids.mechanisms),
        "isotopes": one(ids.isotopes),
        "isotopes_per_collection": per_collection(ids.isotopes),
        "ions": one(ids.ions),
        "ions_per_collection": per_collection(ids.ions),
        "templates": one(ids.templates),
        "batches": one(ids.batches),
        "items": one(ids.items),
        "collections_in_batch": [(c, ids.batches[0]) for c in ids.collections],
        "compounds_in_collection": [(k, ids.collections[0]) for k in ids.compounds],
        "compounds": one(ids.compounds),
        "compounds_per_collection": per_collection(ids.compounds),
        "collections": one(ids.collections),
        "datasets": one(ids.datasets),
        "match_ions": one(ids.match_ions),
        "match_compounds": one(ids.match_compounds),
        "match_compounds_per_collection": per_collection(ids.match_compounds),
        "match_samples": one(ids.match_samples),
        "match_collections": one(ids.match_collections),
        "users": one(ids.users),
    }
    yield ids

    async with async_session_factory() as session:
        # Compounds take their ions, isotopes, links and matches on them, the
        # workspace its datasets, batches, items and the rest of the matches.
        for statement in (
            delete(TargetCompound).where(
                TargetCompound.target_compound_id.in_(ids.compounds)
            ),
            delete(TargetCollection).where(
                TargetCollection.target_collection_id.in_(ids.collections)
            ),
            delete(Workspace).where(Workspace.workspace_id == ids.workspace),
            delete(SampleFile).where(SampleFile.sample_file_id.in_(ids.files)),
            delete(IonizationMode).where(IonizationMode.ionization_mode_id == ids.mode),
            delete(IonizationMechanism).where(
                IonizationMechanism.ionization_mechanism_id.in_(ids.mechanisms)
            ),
            delete(InstrumentFunction).where(
                InstrumentFunction.instrument == ids.instrument
            ),
            delete(AttributeTemplate).where(
                AttributeTemplate.attribute_template_id.in_(ids.templates)
            ),
            delete(User).where(User.id.in_(ids.users)),
        ):
            await session.execute(statement)
        await session.commit()


@dataclass
class Case:
    """One list: how its route calls it, the column its rows tie on, and
    which of ``world.rows`` it lists, keyed by ``key``."""

    controller: Callable
    query: Callable[[SimpleNamespace], dict]
    sort: str
    rows: str
    key: tuple[str, ...]
    #: The list cannot be filtered to the fixture's rows (other tests' rows
    #: are in it too): its pages are read whole and the fixture's picked out.
    whole: bool = False
    #: The list always sorts (``get_users`` fills in a default sort).
    always_sorted: bool = False
    #: The test id, set from ``_IDS``.
    name: str = ""


CASES = [
    Case(
        get_instrument_configs,
        lambda w: {"instrument": w.instrument},
        "instrument",
        "configs",
        ("instrument_function_id",),
    ),
    Case(
        get_match_isotopes,
        lambda w: {"sample_item_id": w.items[0]},
        "sample_item_id",
        "match_isotopes",
        ("match_isotope_id",),
    ),
    Case(
        get_ionization_mechanisms,
        lambda w: {"ionization_mechanism": list(w.mechanism_names)},
        "ionization_mechanism_polarity",
        "mechanisms",
        ("ionization_mechanism_id",),
    ),
    Case(
        get_target_isotopes,
        lambda w: {"target_ion_id": w.ions[0]},
        "target_ion_id",
        "isotopes",
        ("target_isotope_id",),
    ),
    # The batch filter selects DISTINCT ON the isotope id: each isotope is
    # reached through two collections and listed once.
    Case(
        get_target_isotopes,
        lambda w: {"sample_batch_id": w.batches[0]},
        "target_ion_id",
        "isotopes",
        ("target_isotope_id",),
    ),
    Case(
        get_target_isotopes,
        lambda w: {
            "target_ion_id": w.ions[0],
            "show_target_collection": True,
            "accessible_workspace_ids": ALL_WORKSPACES,
        },
        "target_ion_id",
        "isotopes_per_collection",
        ("target_isotope_id", "target_collection_id"),
    ),
    Case(
        get_target_ions,
        lambda w: {"target_compound_id": w.compounds[0]},
        "target_compound_id",
        "ions",
        ("target_ion_id",),
    ),
    Case(
        get_target_ions,
        lambda w: {"sample_batch_id": w.batches[0]},
        "target_compound_id",
        "ions",
        ("target_ion_id",),
    ),
    Case(
        get_target_ions,
        lambda w: {
            "target_compound_id": w.compounds[0],
            "show_target_collection": True,
            "accessible_workspace_ids": ALL_WORKSPACES,
        },
        "target_compound_id",
        "ions_per_collection",
        ("target_ion_id", "target_collection_id"),
    ),
    Case(
        get_attribute_templates,
        lambda w: {},
        "name",
        "templates",
        ("attribute_template_id",),
        whole=True,
    ),
    Case(
        get_sample_batches,
        lambda w: {"dataset_id": w.datasets[0]},
        "dataset_id",
        "batches",
        ("sample_batch_id",),
    ),
    Case(
        get_sample_items,
        lambda w: {"sample_batch_id": w.batches[0]},
        "sample_batch_id",
        "items",
        ("sample_item_id",),
    ),
    Case(
        get_target_collections_in_sample_batch,
        lambda w: {"sample_batch_id": w.batches[0], "batch_scope": ALL_WORKSPACES},
        "sample_batch_id",
        "collections_in_batch",
        ("target_collection_id", "sample_batch_id"),
    ),
    Case(
        get_target_compound_in_target_collection,
        lambda w: {"target_collection_id": w.collections[0]},
        "target_collection_id",
        "compounds_in_collection",
        ("target_compound_id", "target_collection_id"),
    ),
    Case(
        get_target_compounds,
        lambda w: {"target_compound_name": w.compound_name},
        "target_compound_formula",
        "compounds",
        ("target_compound_id",),
    ),
    # Each compound is in two collections, and listed once in each.
    Case(
        get_target_compounds,
        lambda w: {
            "target_compound_name": w.compound_name,
            "show_target_collection": True,
            "accessible_workspace_ids": ALL_WORKSPACES,
        },
        "target_compound_formula",
        "compounds_per_collection",
        ("target_compound_id", "target_collection_id"),
    ),
    Case(
        get_target_collections,
        lambda w: {
            "target_collection_name": w.collection_name,
            "accessible_workspace_ids": ALL_WORKSPACES,
        },
        "target_collection_name",
        "collections",
        ("target_collection_id",),
    ),
    Case(
        get_datasets,
        lambda w: {"workspace_id": w.workspace},
        "dataset_type",
        "datasets",
        ("dataset_id",),
    ),
    Case(
        get_match_ions,
        lambda w: {"sample_item_id": w.items[0]},
        "sample_item_id",
        "match_ions",
        ("match_ion_id",),
    ),
    # The collection join selects DISTINCT ON the match ion id: each match is
    # reached through two collections and listed once.
    Case(
        get_match_ions,
        lambda w: {"sample_batch_id": w.batches[0], "show_target_collection": True},
        "sample_item_id",
        "match_ions",
        ("match_ion_id",),
    ),
    Case(
        get_match_compounds,
        lambda w: {"sample_item_id": w.items[0]},
        "sample_item_id",
        "match_compounds",
        ("match_compound_id",),
    ),
    # SELECT DISTINCT: each match is listed once per collection.
    Case(
        get_match_compounds,
        lambda w: {"sample_batch_id": w.batches[0], "show_target_collection": True},
        "sample_item_id",
        "match_compounds_per_collection",
        ("match_compound_id", "target_collection_id"),
    ),
    Case(
        get_match_samples,
        lambda w: {"sample_batch_id": w.batches[0]},
        "match_score",
        "match_samples",
        ("match_sample_id",),
    ),
    Case(
        get_match_collections,
        lambda w: {"sample_item_id": w.items[0]},
        "sample_item_id",
        "match_collections",
        ("match_collection_id",),
    ),
    Case(
        get_users,
        lambda w: {"caller": w.owner},
        "registered_at",
        "users",
        ("id",),
        whole=True,
        always_sorted=True,
    ),
]

_IDS = [
    "instrument_configs",
    "match_isotopes",
    "ionization_mechanisms",
    "target_isotopes",
    "target_isotopes_distinct_on",
    "target_isotopes_per_collection",
    "target_ions",
    "target_ions_distinct_on",
    "target_ions_per_collection",
    "attribute_templates",
    "sample_batches",
    "sample_items",
    "target_collections_in_sample_batch",
    "target_compound_in_target_collection",
    "target_compounds",
    "target_compounds_per_collection",
    "target_collections",
    "datasets",
    "match_ions",
    "match_ions_distinct_on",
    "match_compounds",
    "match_compounds_distinct",
    "match_samples",
    "match_collections",
    "users",
]


for _case, _name in zip(CASES, _IDS, strict=True):
    _case.name = _name


def _key(row: Any, key: tuple[str, ...]) -> tuple:
    if isinstance(row, dict):
        return tuple(row[name] for name in key)
    return tuple(getattr(row, name) for name in key)


async def _listed(case: Case, world, **params) -> tuple[list[tuple], int]:
    """The keys one call lists, and the total it reports."""
    body = await case.controller(**case.query(world), **params)
    return [_key(row, case.key) for row in body["data"]], body["results"]


async def _paged(case: Case, world, limit: int, **params) -> list[tuple]:
    """Every page of ``limit`` rows joined, each page checked against the
    total."""
    listed, page = [], 0
    while True:
        keys, total = await _listed(case, world, page=page, limit=limit, **params)
        assert len(keys) == min(limit, max(total - page * limit, 0)), (page, keys)
        listed += keys
        page += 1
        if page * limit >= total:
            return listed


def _mine(case: Case, world, keys: list[tuple]) -> list[tuple]:
    """The fixture's rows in ``keys``, in their order."""
    mine = set(world.rows[case.rows])
    return [key for key in keys if key in mine]


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [1, 2])
@pytest.mark.parametrize("order", ["asc", "desc"])
@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
async def test_pages_of_tied_rows_list_each_once_in_the_sorted_order(
    world, case, order, limit
):
    expected = world.rows[case.rows]
    expected = expected[::-1] if order == "desc" else expected

    unpaged, total = await _listed(case, world, sort=case.sort, order=order)
    paged = await _paged(case, world, limit, sort=case.sort, order=order)

    assert len(set(paged)) == len(paged) == total, paged
    assert paged == unpaged
    assert _mine(case, world, unpaged) == expected
    if not case.whole:
        assert unpaged == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("order", [None, "desc"])
@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
async def test_unsorted_pages_list_each_once(world, case, order):
    """Ordered by the key alone, in the direction asked for: descending
    tells it from the ascending order a DISTINCT select can leave its rows
    in by itself."""
    _unpaged, total = await _listed(case, world, sort=None, order=order)
    paged = await _paged(case, world, 2, sort=None, order=order)

    expected = world.rows[case.rows]
    expected = expected[::-1] if order == "desc" else expected
    assert len(set(paged)) == len(paged) == total, paged
    if case.whole:
        # get_users sorts by its default column, on which the users tie too:
        # the key breaks the tie all the same.
        assert _mine(case, world, paged) == expected
    else:
        assert paged == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [case for case in CASES if not case.always_sorted],
    ids=lambda case: case.name,
)
async def test_an_unsorted_unpaged_list_sends_no_order_by(async_engine, world, case):
    """The order such a request had before is left alone: ids are random,
    and ordering by them would reshuffle a list the app reads unpaged."""
    sent = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        sent.append(statement)

    event.listen(async_engine.sync_engine, "before_cursor_execute", capture)
    try:
        listed, total = await _listed(case, world, sort=None, order=None)
    finally:
        event.remove(async_engine.sync_engine, "before_cursor_execute", capture)

    assert len(listed) == total
    counts = [n for n, s in enumerate(sent) if s.lstrip().startswith("SELECT count(")]
    assert len(counts) == 1, sent
    # The list's own select follows its count.
    statement = sent[counts[0] + 1]
    assert "ORDER BY" not in statement, statement
