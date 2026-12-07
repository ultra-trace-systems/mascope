"""
Integration tests: a paged list counts its total on an unordered subquery.

Each list controller here counted its total with
``select(func.count()).select_from(stmt)``: a bare ``Select`` in
``select_from``, which SQLAlchemy deprecates (an error from 2.1 on), and one
already ordered, so Postgres sorted every matching row only to count them.
Each now counts ``stmt.subquery()`` after its filters and before its sort, as
``get_sample_files`` and ``get_match_ratings`` do.

Every controller is called with a sort, as its route calls it, the warning
turned into an error, and the statements it sends captured: the count must
carry no ORDER BY, and equal the rows the list's filters keep, so a count
taken above a filter fails. The two target lists that select DISTINCT ON under a batch
filter are called both ways, since that path builds its sort differently.
"""

import warnings
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import delete, event
from sqlalchemy.exc import SADeprecationWarning

from mascope_backend.api.controllers.attribute_templates.attribute_templates_controller import (
    get_attribute_templates,
)
from mascope_backend.api.controllers.ionization_mechanisms.ionization_mechanisms_controller import (
    get_ionization_mechanisms,
)
from mascope_backend.api.controllers.match.isotopes.match_isotopes_controller import (
    get_match_isotopes,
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
from mascope_backend.api.controllers.target.ions.target_ions_controller import (
    get_target_ions,
)
from mascope_backend.api.controllers.target.isotopes.target_isotopes_controller import (
    get_target_isotopes,
)
from mascope_backend.api.new.instrument_configs.service import get_instrument_configs
from mascope_backend.db import (
    AttributeTemplate,
    Dataset,
    InstrumentFunction,
    IonizationMechanism,
    IonizationMode,
    MatchIsotope,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCollection,
    TargetCollectionInSampleBatch,
    TargetCompound,
    TargetCompoundInTargetCollection,
    TargetIon,
    TargetIsotope,
    Workspace,
)
from mascope_backend.db.id import gen_id


_NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


class _Id(str):
    """Names a row of the ``world`` fixture in a case, read when it runs."""


@pytest_asyncio.fixture
async def world(async_session_factory):
    """Rows that each list's filters keep and drop.

    The test database is shared by the whole run, so each list is filtered to
    these rows, and each filter has a row here it drops:

    - batch ``batch`` holds a positive and a negative sample item, both of
      mode ``mode``, which uses mechanism ``mech`` only; batch ``other`` of
      the same dataset is negative;
    - collections ``c1`` and ``c2`` are on ``batch``, ``c3`` on ``other``;
    - compound ``k1`` is in ``c1`` and ``c2``, ``k3`` in ``c1``, ``k2`` in
      ``c3`` only;
    - ions: ``i1`` (``k1``, ``mech``) with two isotopes, ``i2`` (``k1``,
      ``mech2``, a mechanism the batch does not use), ``i3`` (``k2``,
      ``mech``) and ``i4`` (``k3``, ``mech``), one isotope each;
    - match isotopes: two on the positive item, one on the negative;
    - an instrument with two method files, the first configured twice.

    Under the batch filter the target lists reach ``i1`` and ``i4`` only, and
    ``i1`` twice, through ``c1`` and ``c2``: the DISTINCT ON keeps it once.
    """
    ids = SimpleNamespace(
        **{
            name: gen_id()
            for name in (
                "workspace dataset batch other file_pos file_neg item_pos "
                "item_neg mech mech2 mode c1 c2 c3 k1 k2 k3 i1 i2 i3 i4 "
                "iso1a iso1b iso2 iso3 iso4 template"
            ).split()
        }
    )
    ids.instrument = f"Count{gen_id(8)}"
    ids.method = "count-a.meth"
    ids.mechanism_name = f"count {ids.mech}"
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=ids.workspace,
                workspace_name=f"Count WS {ids.workspace}",
                workspace_description="List count test workspace",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        session.add(
            Dataset(
                dataset_id=ids.dataset,
                workspace_id=ids.workspace,
                dataset_name=f"Count DS {ids.dataset}",
                dataset_description="List count test dataset",
                dataset_type="ANALYSIS",
                dataset_utc_created=_NOW,
            )
        )
        for batch, polarity in ((ids.batch, "+"), (ids.other, "-")):
            session.add(
                SampleBatch(
                    sample_batch_id=batch,
                    dataset_id=ids.dataset,
                    sample_batch_name="Count Batch",
                    sample_batch_utc_created=_NOW,
                    polarity=polarity,
                )
            )
        for mechanism, name in ((ids.mech, ids.mechanism_name), (ids.mech2, None)):
            session.add(
                IonizationMechanism(
                    ionization_mechanism_id=mechanism,
                    ionization_mechanism_polarity="+",
                    ionization_mechanism=name or f"count {mechanism}",
                )
            )
        session.add(
            IonizationMode(
                ionization_mode_id=ids.mode,
                ionization_mode_name="Count Mode",
                ionization_mode_polarity="+",
                ionization_mechanism_ids=[ids.mech],
            )
        )
        await session.flush()
        for item, file, polarity in (
            (ids.item_pos, ids.file_pos, "+"),
            (ids.item_neg, ids.file_neg, "-"),
        ):
            session.add(
                SampleFile(
                    sample_file_id=file,
                    filename=f"test-orbion_{file}.raw",
                    instrument="test-orbion",
                    datetime=_NOW.replace(tzinfo=None),
                    datetime_utc=_NOW,
                    length=60.0,
                    range={"min": 0, "max": 500},
                    polarity=polarity,
                )
            )
            await session.flush()
            session.add(
                SampleItem(
                    sample_item_id=item,
                    sample_batch_id=ids.batch,
                    sample_file_id=file,
                    ionization_mode_id=ids.mode,
                    sample_item_name="Count Item",
                    sample_item_type="ANALYSIS",
                    sample_item_attributes={},
                    polarity=polarity,
                    tic=1000.0,
                    t0=0.0,
                    t1=60.0,
                    sample_item_utc_created=_NOW,
                )
            )
        for collection in (ids.c1, ids.c2, ids.c3):
            session.add(
                TargetCollection(
                    target_collection_id=collection,
                    target_collection_name=f"Count Collection {collection}",
                    workspace_id=ids.workspace,
                )
            )
        for compound in (ids.k1, ids.k2, ids.k3):
            session.add(
                TargetCompound(
                    target_compound_id=compound,
                    target_compound_name=f"Count Compound {compound}",
                    target_compound_formula="C6H12O6",
                )
            )
        await session.flush()
        for collection, batch in (
            (ids.c1, ids.batch),
            (ids.c2, ids.batch),
            (ids.c3, ids.other),
        ):
            session.add(
                TargetCollectionInSampleBatch(
                    target_collection_id=collection, sample_batch_id=batch
                )
            )
        for compound, collection in (
            (ids.k1, ids.c1),
            (ids.k1, ids.c2),
            (ids.k3, ids.c1),
            (ids.k2, ids.c3),
        ):
            session.add(
                TargetCompoundInTargetCollection(
                    target_compound_id=compound, target_collection_id=collection
                )
            )
        for ion, compound, mechanism in (
            (ids.i1, ids.k1, ids.mech),
            (ids.i2, ids.k1, ids.mech2),
            (ids.i3, ids.k2, ids.mech),
            (ids.i4, ids.k3, ids.mech),
        ):
            session.add(
                TargetIon(
                    target_ion_id=ion,
                    target_compound_id=compound,
                    ionization_mechanism_id=mechanism,
                    target_ion_formula="C6H13O6+",
                )
            )
        await session.flush()
        for isotope, ion, abundance in (
            (ids.iso1a, ids.i1, 1.0),
            (ids.iso1b, ids.i1, 0.1),
            (ids.iso2, ids.i2, 1.0),
            (ids.iso3, ids.i3, 1.0),
            (ids.iso4, ids.i4, 1.0),
        ):
            session.add(
                TargetIsotope(
                    target_isotope_id=isotope,
                    target_ion_id=ion,
                    target_isotope_formula="C6H13O6+",
                    mz=181.07,
                    relative_abundance=abundance,
                    resolution="HIGH",
                )
            )
        await session.flush()
        for item, isotope in (
            (ids.item_pos, ids.iso1a),
            (ids.item_pos, ids.iso1b),
            (ids.item_neg, ids.iso1a),
        ):
            session.add(
                MatchIsotope(
                    match_isotope_id=gen_id(32),
                    target_isotope_id=isotope,
                    sample_item_id=item,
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
            )
        # The list keeps each method file's latest config: two of these three.
        for method, hour in ((ids.method, 10), (ids.method, 11), ("count-b.meth", 10)):
            session.add(
                InstrumentFunction(
                    instrument_function_id=gen_id(32),
                    instrument=ids.instrument,
                    method_file=method,
                    datetime_utc=_NOW.replace(hour=hour),
                )
            )
        session.add(
            AttributeTemplate(attribute_template_id=ids.template, name="Count Template")
        )
        await session.commit()
    yield ids
    async with async_session_factory() as session:
        # Compounds take their ions, isotopes, links and match isotopes, the
        # workspace its dataset, batches and items.
        for statement in (
            delete(TargetCompound).where(
                TargetCompound.target_compound_id.in_([ids.k1, ids.k2, ids.k3])
            ),
            delete(TargetCollection).where(
                TargetCollection.target_collection_id.in_([ids.c1, ids.c2, ids.c3])
            ),
            delete(Workspace).where(Workspace.workspace_id == ids.workspace),
            delete(SampleFile).where(
                SampleFile.sample_file_id.in_([ids.file_pos, ids.file_neg])
            ),
            delete(IonizationMode).where(IonizationMode.ionization_mode_id == ids.mode),
            delete(IonizationMechanism).where(
                IonizationMechanism.ionization_mechanism_id.in_([ids.mech, ids.mech2])
            ),
            delete(InstrumentFunction).where(
                InstrumentFunction.instrument == ids.instrument
            ),
            delete(AttributeTemplate).where(
                AttributeTemplate.attribute_template_id == ids.template
            ),
        ):
            await session.execute(statement)
        await session.commit()


#: Each case: the controller, its query (``_Id`` names a fixture row), and the
#: total its filters keep. The DISTINCT ON cases list ``i1`` once, though it
#: is reached through two collections.
CASES = [
    pytest.param(
        get_instrument_configs,
        {
            "sort": "instrument",
            "instrument": _Id("instrument"),
            "method_file": _Id("method"),
        },
        1,
        id="instrument_configs",
    ),
    pytest.param(
        get_match_isotopes,
        {"sort": "target_isotope_id", "sample_item_id": _Id("item_pos")},
        2,
        id="match_isotopes",
    ),
    pytest.param(
        get_ionization_mechanisms,
        {
            "sort": "ionization_mechanism_polarity",
            "ionization_mechanism": [_Id("mechanism_name")],
        },
        1,
        id="ionization_mechanisms",
    ),
    pytest.param(
        get_target_isotopes,
        {"sort": "target_ion_id", "target_ion_id": _Id("i1")},
        2,
        id="target_isotopes",
    ),
    pytest.param(
        get_target_isotopes,
        {"sort": "target_ion_id", "sample_batch_id": _Id("batch")},
        3,
        id="target_isotopes_distinct_on",
    ),
    pytest.param(
        get_target_ions,
        {"sort": "target_compound_id", "target_compound_id": _Id("k1")},
        2,
        id="target_ions",
    ),
    pytest.param(
        get_target_ions,
        {"sort": "target_compound_id", "sample_batch_id": _Id("batch")},
        2,
        id="target_ions_distinct_on",
    ),
    # Unfiltered: the list holds other tests' templates too.
    pytest.param(
        get_attribute_templates, {"sort": "name"}, None, id="attribute_templates"
    ),
    pytest.param(
        get_sample_batches,
        {"sort": "dataset_id", "dataset_id": _Id("dataset"), "polarity": ["+"]},
        1,
        id="sample_batches",
    ),
    pytest.param(
        get_target_collections_in_sample_batch,
        {"sort": "sample_batch_id", "sample_batch_id": _Id("batch")},
        2,
        id="target_collections_in_sample_batch",
    ),
    pytest.param(
        get_sample_items,
        {"sort": "sample_batch_id", "sample_batch_id": _Id("batch"), "polarity": ["+"]},
        1,
        id="sample_items",
    ),
    pytest.param(
        get_target_compound_in_target_collection,
        {"sort": "target_collection_id", "target_collection_id": _Id("c1")},
        2,
        id="target_compound_in_target_collection",
    ),
]


def _resolve(value, ids):
    if isinstance(value, _Id):
        return getattr(ids, value)
    if isinstance(value, list):
        return [_resolve(v, ids) for v in value]
    return value


@pytest.mark.asyncio
@pytest.mark.parametrize(("controller", "query", "expected"), CASES)
async def test_the_total_is_counted_unordered_without_a_deprecation(
    async_engine, world, controller, query, expected
):
    query = {key: _resolve(value, world) for key, value in query.items()}
    sent = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        sent.append(statement)

    event.listen(async_engine.sync_engine, "before_cursor_execute", capture)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", SADeprecationWarning)
            body = await controller(order="desc", **query)
    finally:
        event.remove(async_engine.sync_engine, "before_cursor_execute", capture)

    counts = [s for s in sent if s.lstrip().startswith("SELECT count(")]
    assert len(counts) == 1, sent
    assert "ORDER BY" not in counts[0], counts[0]
    # Unpaged, the total is the rows listed, and the rows the filters keep.
    assert body["results"] == len(body["data"])
    if expected is None:
        assert body["results"] > 0
    else:
        assert body["results"] == expected
