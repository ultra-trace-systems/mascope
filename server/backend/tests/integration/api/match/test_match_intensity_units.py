"""
Tests: a match's intensity is served in its sample's unit.

``get_match_compounds`` and ``get_match_ions`` give each row the ``unit`` of
its ``sample_peak_intensity_sum``, by the instrument type of the sample the
match belongs to (``mascope_backend.api.lib.intensity_units``): a height in
counts on an Orbitrap, an area on a TOF. One batch can hold both, so each row
reads its own. They read the instrument type through ``sample_view``, which
the test schema does not create, so it is created here.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import delete, text

from mascope_backend.api.controllers.match.compounds.match_compounds_controller import (
    get_match_compounds,
)
from mascope_backend.api.controllers.match.ions.match_ions_controller import (
    get_match_ions,
)
from mascope_backend.db import (
    Dataset,
    IonizationMechanism,
    MatchCompound,
    MatchIon,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCompound,
    TargetIon,
    Workspace,
)
from mascope_backend.db.id import gen_id
from mascope_backend.db.views import Sample


_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
#: The unit of a match's intensity on each instrument
UNITS = {"orbi": "counts", "tof": "ions/s·ns"}


@pytest_asyncio.fixture(scope="module", autouse=True)
async def units_sample_view(async_engine):
    """``sample_view``, which ``Base.metadata.create_all`` does not create."""
    async with async_engine.begin() as conn:
        await conn.execute(text(Sample.drop_view()))
        await conn.execute(text(Sample.create_view()))


@pytest_asyncio.fixture
async def batch(async_session_factory):
    """A batch of an Orbitrap sample and a TOF sample, each matched to the
    same compound through the same ion."""
    ids = SimpleNamespace(
        workspace=gen_id(),
        dataset=gen_id(),
        batch=gen_id(),
        mechanism=gen_id(),
        compound=gen_id(),
        ion=gen_id(),
        items={kind: gen_id() for kind in UNITS},
        files={kind: gen_id() for kind in UNITS},
    )
    async with async_session_factory() as session:
        session.add(
            Workspace(
                workspace_id=ids.workspace,
                workspace_name=f"Units WS {ids.workspace}",
                workspace_status="active",
                workspace_utc_created=_NOW,
                workspace_utc_modified=_NOW,
            )
        )
        session.add(
            Dataset(
                dataset_id=ids.dataset,
                workspace_id=ids.workspace,
                dataset_name=f"Units DS {ids.dataset}",
                dataset_type="ANALYSIS",
                dataset_utc_created=_NOW,
            )
        )
        session.add(
            SampleBatch(
                sample_batch_id=ids.batch,
                dataset_id=ids.dataset,
                sample_batch_name="Units batch",
                sample_batch_utc_created=_NOW,
            )
        )
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=ids.mechanism,
                ionization_mechanism_polarity="-",
                ionization_mechanism=f"[M+Br]- {ids.mechanism}",
            )
        )
        session.add(
            TargetCompound(
                target_compound_id=ids.compound,
                target_compound_name="Glucose",
                target_compound_formula="C6H12O6",
            )
        )
        await session.flush()
        session.add(
            TargetIon(
                target_ion_id=ids.ion,
                target_compound_id=ids.compound,
                ionization_mechanism_id=ids.mechanism,
                target_ion_formula="C6H12O6Br-",
            )
        )
        for kind in UNITS:
            session.add(
                SampleFile(
                    sample_file_id=ids.files[kind],
                    filename=f"instrument-{kind}_{ids.files[kind]}",
                    instrument=f"instrument-{kind}",
                    instrument_type=kind,
                    datetime=datetime(2026, 1, 1, 12, 0, 0),
                    datetime_utc=_NOW,
                    length=60.0,
                    range=[],
                    polarity="neg",
                )
            )
        await session.flush()
        for kind in UNITS:
            session.add(
                SampleItem(
                    sample_item_id=ids.items[kind],
                    sample_batch_id=ids.batch,
                    sample_file_id=ids.files[kind],
                    sample_item_name=f"{kind} sample",
                    sample_item_type="ANALYSIS",
                    sample_item_attributes={},
                    polarity="-",
                    tic=1000.0,
                    t0=0.0,
                    t1=60.0,
                    sample_item_utc_created=_NOW,
                )
            )
        await session.flush()
        for kind in UNITS:
            session.add(
                MatchCompound(
                    match_compound_id=gen_id(32),
                    sample_item_id=ids.items[kind],
                    target_compound_id=ids.compound,
                    match_score=0.9,
                    match_category=2,
                    sample_peak_intensity_sum=1000.0,
                )
            )
            session.add(
                MatchIon(
                    match_ion_id=gen_id(32),
                    sample_item_id=ids.items[kind],
                    target_ion_id=ids.ion,
                    match_score=0.9,
                    match_category=2,
                    sample_peak_intensity_sum=1000.0,
                )
            )
        await session.commit()
    yield ids
    async with async_session_factory() as session:
        # The workspace takes its dataset, batch, items and matches with it.
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == ids.workspace)
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id.in_(ids.files.values()))
        )
        await session.execute(
            delete(TargetCompound).where(
                TargetCompound.target_compound_id == ids.compound
            )
        )
        await session.execute(
            delete(IonizationMechanism).where(
                IonizationMechanism.ionization_mechanism_id == ids.mechanism
            )
        )
        await session.commit()


def _units(rows: list[dict], ids) -> dict[str, str | None]:
    """Each row's unit, by the instrument type of its sample."""
    kind_of = {item: kind for kind, item in ids.items.items()}
    return {kind_of[row["sample_item_id"]]: row["unit"] for row in rows}


@pytest.mark.asyncio
@pytest.mark.parametrize("controller", [get_match_compounds, get_match_ions])
async def test_a_batchs_matches_each_read_their_samples_unit(batch, controller):
    result = await controller(sample_batch_id=batch.batch)

    assert _units(result["data"], batch) == UNITS


@pytest.mark.asyncio
@pytest.mark.parametrize("controller", [get_match_compounds, get_match_ions])
@pytest.mark.parametrize("kind", list(UNITS))
async def test_a_samples_matches_read_its_unit(batch, controller, kind):
    result = await controller(sample_item_id=batch.items[kind])

    assert _units(result["data"], batch) == {kind: UNITS[kind]}
