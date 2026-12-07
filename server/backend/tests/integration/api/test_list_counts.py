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
carry no ORDER BY. The two target lists that select DISTINCT ON under a batch
filter are called both ways, since that path builds its sort differently.
"""

import warnings
from datetime import datetime, timezone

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
from mascope_backend.db import Dataset, SampleBatch, Workspace
from mascope_backend.db.id import gen_id


_NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)

#: Stand for the ids of the ``owned`` fixture's empty batch and its dataset.
#: A batch filter is enough to take the DISTINCT ON path.
_BATCH = object()
_DATASET = object()

#: An id no row has. The test database is shared by the whole run, so an
#: unfiltered list would read other tests' rows, some of them incomplete; each
#: list is filtered to the fixture's rows or to none where it can be.
_NONE = gen_id()


@pytest_asyncio.fixture
async def owned(async_session_factory):
    """An empty sample batch in a dataset of its own workspace."""
    workspace, dataset, batch = gen_id(), gen_id(), gen_id()
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=workspace,
                workspace_name=f"Count WS {workspace}",
                workspace_description="List count test workspace",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        session.add(
            Dataset(
                dataset_id=dataset,
                workspace_id=workspace,
                dataset_name=f"Count DS {dataset}",
                dataset_description="List count test dataset",
                dataset_type="ANALYSIS",
                dataset_utc_created=_NOW,
            )
        )
        session.add(
            SampleBatch(
                sample_batch_id=batch,
                dataset_id=dataset,
                sample_batch_name="Count Batch",
                sample_batch_utc_created=_NOW,
            )
        )
        await session.commit()
    yield {_BATCH: batch, _DATASET: dataset}
    async with async_session_factory() as session:
        # The workspace takes its dataset and batch with it.
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == workspace)
        )
        await session.commit()


CASES = [
    pytest.param(
        get_instrument_configs,
        {"sort": "instrument", "instrument": _NONE},
        id="instrument_configs",
    ),
    pytest.param(
        get_match_isotopes,
        {"sort": "target_isotope_id", "sample_item_id": _NONE},
        id="match_isotopes",
    ),
    pytest.param(
        get_ionization_mechanisms,
        {"sort": "ionization_mechanism_polarity"},
        id="ionization_mechanisms",
    ),
    pytest.param(
        get_target_isotopes,
        {"sort": "target_ion_id", "target_ion_id": _NONE},
        id="target_isotopes",
    ),
    pytest.param(
        get_target_isotopes,
        {"sort": "target_ion_id", "sample_batch_id": _BATCH},
        id="target_isotopes_distinct_on",
    ),
    pytest.param(
        get_target_ions,
        {"sort": "target_compound_id", "target_compound_id": _NONE},
        id="target_ions",
    ),
    pytest.param(
        get_target_ions,
        {"sort": "target_compound_id", "sample_batch_id": _BATCH},
        id="target_ions_distinct_on",
    ),
    pytest.param(get_attribute_templates, {"sort": "name"}, id="attribute_templates"),
    pytest.param(
        get_sample_batches,
        {"sort": "dataset_id", "dataset_id": _DATASET},
        id="sample_batches",
    ),
    pytest.param(
        get_target_collections_in_sample_batch,
        {"sort": "sample_batch_id", "sample_batch_id": _BATCH},
        id="target_collections_in_sample_batch",
    ),
    pytest.param(
        get_sample_items,
        {"sort": "sample_batch_id", "sample_batch_id": _BATCH},
        id="sample_items",
    ),
    pytest.param(
        get_target_compound_in_target_collection,
        {"sort": "target_collection_id", "target_collection_id": _NONE},
        id="target_compound_in_target_collection",
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("controller", "query"), CASES)
async def test_the_total_is_counted_unordered_without_a_deprecation(
    async_engine, owned, controller, query
):
    query = {key: owned.get(value, value) for key, value in query.items()}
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
    # Unpaged, the total is the rows listed.
    assert body["results"] == len(body["data"])
