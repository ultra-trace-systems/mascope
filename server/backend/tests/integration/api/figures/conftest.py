"""
Fixtures of the figure route's tests: one day of the visual digests'
synthetic campaign, loaded into a test batch.

The campaign (``libraries/viz/tests/fixtures/campaign.py``, MAS-221) is a
month of one instrument with known species, cycles and episodes; one day of
it, at a sample every five minutes, becomes a batch here: its files and
samples, a target collection with its ions and their match records, and a
live ledger (a current run, its batch peaks and their occurrences), the
rows the two compact series routes read. Beside the campaign's own, one
formula is also read under a second mechanism, so a species named by its
neutral formula is two series, one per adduct (decision 3 of
``docs/dev/time_scopes.md``); and one batch peak has an isotopologue,
whose formula is its parent's and whose series the store leaves out.

Fixtures:
- ``campaign_batch``: the loaded day, a ``SimpleNamespace`` of its ids and
  the campaign tables it was loaded from.
- ``other_batch``: a batch of a workspace only the owner is a member of.
- ``sdk_token``: a real ``mascope_sdk`` token of the guest user.
"""

import importlib.util
import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest_asyncio
from sqlalchemy import delete, insert, select

from mascope_backend.api.new.peak_assignments.batch_peak_terms import tier_code
from mascope_backend.db import (
    AccessToken,
    BatchPeak,
    BatchPeakOccurrence,
    BatchPeakRun,
    Dataset,
    Instrument,
    IonizationMechanism,
    IonizationMode,
    MatchIon,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCollection,
    TargetCollectionInSampleBatch,
    TargetCompound,
    TargetCompoundInTargetCollection,
    TargetIon,
    Workspace,
    WorkspaceMember,
    hash_access_token,
)
from mascope_backend.db.id import gen_id


#: The synthetic campaign's generator, from the visual digests' tests.
CAMPAIGN = (
    Path(__file__).resolve().parents[6] / "libraries/viz/tests/fixtures/campaign.py"
)

#: The day loaded: the campaign's third, a day of no episode and no gap.
DAY = "batch-03"

#: The formula read under a second mechanism too, and that mechanism.
TWIN_FORMULA_OF = "ion:ti0001"
TWIN_MECHANISM = "[M+Br]-"

_NOW = datetime(2026, 7, 1, tzinfo=timezone.utc)


def _campaign():
    """The halide-negative campaign at a sample every five minutes."""
    spec = importlib.util.spec_from_file_location("figure_campaign", CAMPAIGN)
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve the module's annotations through sys.modules
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.generate(replace(module.HALIDE_NEGATIVE, sample_minutes=5), seed=0)


async def _mechanism(session, name: str, created: list[str]) -> str:
    """The id of the mechanism of *name*, made (and noted in *created*)
    when the database has none: the name is unique."""
    found = (
        await session.execute(
            select(IonizationMechanism.ionization_mechanism_id).where(
                IonizationMechanism.ionization_mechanism == name
            )
        )
    ).scalar_one_or_none()
    if found is not None:
        return found
    mechanism_id = gen_id()
    session.add(
        IonizationMechanism(
            ionization_mechanism_id=mechanism_id,
            ionization_mechanism_polarity="-",
            ionization_mechanism=name,
        )
    )
    await session.flush()
    created.append(mechanism_id)
    return mechanism_id


async def _workspace(session, test_users, roles: tuple[str, ...]) -> str:
    workspace_id = gen_id()
    session.add(
        Workspace(
            workspace_id=workspace_id,
            workspace_name=f"Figures {workspace_id}",
            workspace_status="active",
            workspace_utc_created=_NOW,
            workspace_utc_modified=_NOW,
        )
    )
    for role in roles:
        session.add(
            WorkspaceMember(
                workspace_member_id=gen_id(),
                workspace_id=workspace_id,
                user_id=test_users[role].id,
                workspace_role=role,
                granted_at=_NOW,
                granted_by=test_users[role].id,
            )
        )
    await session.flush()
    return workspace_id


async def _batch(session, workspace_id: str, name: str) -> tuple[str, str]:
    dataset_id, batch_id = gen_id(), gen_id()
    session.add(
        Dataset(
            dataset_id=dataset_id,
            workspace_id=workspace_id,
            dataset_name=f"{name} dataset",
            dataset_type="ANALYSIS",
            dataset_utc_created=_NOW,
        )
    )
    await session.flush()
    session.add(
        SampleBatch(
            sample_batch_id=batch_id,
            dataset_id=dataset_id,
            sample_batch_name=name,
            polarity="-",
            sample_batch_utc_created=_NOW,
            sample_batch_utc_modified=_NOW,
        )
    )
    await session.flush()
    return dataset_id, batch_id


def _number(value) -> float | None:
    return None if value is None or pd.isna(value) else float(value)


@pytest_asyncio.fixture(scope="module")
async def campaign_batch(async_session_factory, test_users):
    """One day of the synthetic campaign as a batch of its own workspace,
    which every test user is a member of."""
    campaign = _campaign()
    tables = campaign.tables
    samples = tables["samples"][tables["samples"]["sample_batch_id"] == DAY]
    samples = samples.reset_index(drop=True)
    sample_ids = set(samples["sample_item_id"])
    files = tables["files"][
        tables["files"]["sample_file_id"].isin(set(samples["sample_file_id"]))
    ]
    species = tables["species"].set_index("series_key")
    ions = tables["ion_series"][tables["ion_series"]["sample_item_id"].isin(sample_ids)]
    peaks = tables["peak_series"][
        tables["peak_series"]["sample_item_id"].isin(sample_ids)
        & tables["peak_series"]["intensity"].notna()
    ]
    tag = gen_id(6)
    ids = SimpleNamespace(
        tag=tag,
        campaign=campaign,
        samples=samples,
        instrument=gen_id(),
        mode=gen_id(),
        collection=gen_id(),
        run=gen_id(),
        mechanisms=[],
        compounds=[],
        file_ids=[],
    )
    item_id = {s: f"{s}{tag}" for s in samples["sample_item_id"]}
    file_id = {f: f"{f}{tag}" for f in files["sample_file_id"]}
    ids.item_id = item_id

    async with async_session_factory() as session:
        ids.workspace = await _workspace(
            session, test_users, ("guest", "editor", "admin", "owner")
        )
        ids.dataset, ids.batch = await _batch(session, ids.workspace, f"Day {tag}")
        mechanism_of = {
            name: await _mechanism(session, name, ids.mechanisms)
            for name in sorted(
                set(species["mechanism"].dropna())
                | {campaign.params.mechanism, TWIN_MECHANISM}
            )
        }
        ids.mechanism_of = mechanism_of
        session.add(
            Instrument(
                instrument_id=ids.instrument,
                name=f"figtest-{tag}",
                instrument_type="tof",
            )
        )
        session.add(
            IonizationMode(
                ionization_mode_id=ids.mode,
                ionization_mode_name=f"Iodide {tag}",
                ionization_mode_polarity="-",
                ionization_mechanism_ids=[mechanism_of[campaign.params.mechanism]],
            )
        )
        await session.flush()

        # Files and samples
        for row in files.itertuples():
            moment = row.datetime_utc.to_pydatetime()
            session.add(
                SampleFile(
                    sample_file_id=file_id[row.sample_file_id],
                    filename=f"figtest-{tag}_{row.sample_file_id}.h5",
                    instrument=f"figtest-{tag}",
                    instrument_id=ids.instrument,
                    datetime=moment.replace(tzinfo=None),
                    datetime_utc=moment,
                    length=float(row.length),
                    range=[50.0, 500.0],
                    polarity="-",
                    acquisition_timezone=row.acquisition_timezone,
                    instrument_type="tof",
                )
            )
        ids.file_ids = list(file_id.values())
        await session.flush()
        await session.execute(
            insert(SampleItem),
            [
                {
                    "sample_item_id": item_id[row.sample_item_id],
                    "sample_batch_id": ids.batch,
                    "sample_file_id": file_id[row.sample_file_id],
                    "sample_item_name": row.sample_item_id,
                    "sample_item_type": "ANALYSIS",
                    "sample_item_attributes": {},
                    "polarity": "-",
                    "tic": float(row.tic),
                    "t0": float(row.t0),
                    "t1": float(row.t1),
                    "ionization_mode_id": ids.mode,
                    "sample_item_utc_created": _NOW,
                }
                for row in samples.itertuples()
            ],
        )

        # The target collection, its ions and their match records
        session.add(
            TargetCollection(
                target_collection_id=ids.collection,
                target_collection_name=f"Targets {tag}",
                workspace_id=ids.workspace,
            )
        )
        await session.flush()
        ion_id, compound_of = {}, {}
        for key in sorted(set(ions["series_key"])):
            compound = gen_id()
            ids.compounds.append(compound)
            compound_of[key] = compound
            ion_id[key] = gen_id()
            session.add(
                TargetCompound(
                    target_compound_id=compound,
                    target_compound_name=species.loc[key, "name"],
                    target_compound_formula=species.loc[key, "formula"],
                )
            )
            await session.flush()
            session.add(
                TargetCompoundInTargetCollection(
                    target_compound_id=compound,
                    target_collection_id=ids.collection,
                )
            )
            session.add(
                TargetIon(
                    target_ion_id=ion_id[key],
                    target_compound_id=compound,
                    ionization_mechanism_id=mechanism_of[species.loc[key, "mechanism"]],
                    target_ion_formula=species.loc[key, "ion_formula"],
                )
            )
        session.add(
            TargetCollectionInSampleBatch(
                target_collection_id=ids.collection, sample_batch_id=ids.batch
            )
        )
        await session.flush()
        ids.ion_id = ion_id
        ids.compound_of = compound_of
        await session.execute(
            insert(MatchIon),
            [
                {
                    "match_ion_id": gen_id(32),
                    "sample_item_id": item_id[row.sample_item_id],
                    "target_ion_id": ion_id[row.series_key],
                    "match_score": 0.9 if row.match_category > 0 else 0.0,
                    "match_category": int(row.match_category),
                    # The server's no-match record reads 0, not NaN
                    "sample_peak_intensity_sum": _number(row.intensity) or 0.0,
                }
                for row in ions.itertuples()
            ],
        )

        # The live ledger: its current run, batch peaks and occurrences
        session.add(
            BatchPeakRun(
                batch_peak_run_id=ids.run,
                sample_batch_id=ids.batch,
                action="fold",
                engine="mascope",
                engine_version="0.5.0",
                status="completed",
                is_current=1,
                batch_peak_run_utc_created=_NOW,
            )
        )
        peak_id = {}
        anchors = peaks.drop_duplicates("batch_peak_id")
        twin_formula = species.loc[TWIN_FORMULA_OF, "formula"]
        twin = None
        for row in anchors.itertuples():
            key = row.series_key
            peak_id[row.batch_peak_id] = gen_id()
            formula, mechanism = key.removeprefix("formula:").rsplit("|", 1)
            if formula == twin_formula:
                twin = row.batch_peak_id
            session.add(
                BatchPeak(
                    batch_peak_id=peak_id[row.batch_peak_id],
                    sample_batch_id=ids.batch,
                    mz=float(species.loc[key, "mz"]),
                    mz_tol_ppm=5.0,
                    consensus_formula=formula,
                    consensus_ion_formula=species.loc[key, "ion_formula"],
                    ionization_mechanism_id=mechanism_of[mechanism],
                    consensus_tier="assigned",
                    ionization_mode_id=ids.mode,
                    n_present=int((peaks["batch_peak_id"] == row.batch_peak_id).sum()),
                )
            )
        # The twin formula under a second mechanism, a tenth as bright
        assert twin is not None
        ids.twin_peak = gen_id()
        twin_rows = peaks[peaks["batch_peak_id"] == twin]
        session.add(
            BatchPeak(
                batch_peak_id=ids.twin_peak,
                sample_batch_id=ids.batch,
                mz=float(species.loc[f"formula:{twin_formula}|[M+I]-", "mz"]) - 47.0,
                mz_tol_ppm=5.0,
                consensus_formula=twin_formula,
                consensus_ion_formula=f"{twin_formula}Br-",
                ionization_mechanism_id=mechanism_of[TWIN_MECHANISM],
                consensus_tier="assigned",
                ionization_mode_id=ids.mode,
                n_present=len(twin_rows),
            )
        )
        # An isotopologue of a formula no target ion reads: its formula is
        # its parent's, and only the parent carries the formula's series
        ion_formulas = set(species.loc[species.index.str.startswith("ion:"), "formula"])
        parent = next(
            row
            for row in anchors.itertuples()
            if row.series_key.removeprefix("formula:").rsplit("|", 1)[0]
            not in ion_formulas
        )
        ids.iso_parent_key = parent.series_key
        ids.iso_peak = gen_id()
        iso_rows = peaks[peaks["batch_peak_id"] == parent.batch_peak_id]
        session.add(
            BatchPeak(
                batch_peak_id=ids.iso_peak,
                sample_batch_id=ids.batch,
                mz=float(species.loc[parent.series_key, "mz"]) + 1.00336,
                mz_tol_ppm=5.0,
                consensus_formula=parent.series_key.removeprefix("formula:").rsplit(
                    "|", 1
                )[0],
                consensus_ion_formula=species.loc[parent.series_key, "ion_formula"],
                ionization_mechanism_id=mechanism_of[campaign.params.mechanism],
                consensus_tier="assigned",
                ionization_mode_id=ids.mode,
                isotopologue_of=peak_id[parent.batch_peak_id],
                n_present=len(iso_rows),
            )
        )
        await session.flush()
        ids.peak_id = peak_id
        occurrences = (
            [
                {
                    "batch_peak_id": peak_id[row.batch_peak_id],
                    "sample_item_id": item_id[row.sample_item_id],
                    "sample_peak_id": gen_id(20),
                    "intensity": float(row.intensity),
                    "tier": tier_code(row.tier),
                }
                for row in peaks.itertuples()
            ]
            + [
                {
                    "batch_peak_id": ids.twin_peak,
                    "sample_item_id": item_id[row.sample_item_id],
                    "sample_peak_id": gen_id(20),
                    "intensity": float(row.intensity) / 10.0,
                    "tier": tier_code(row.tier),
                }
                for row in twin_rows.itertuples()
            ]
            + [
                {
                    "batch_peak_id": ids.iso_peak,
                    "sample_item_id": item_id[row.sample_item_id],
                    "sample_peak_id": gen_id(20),
                    "intensity": float(row.intensity) * 0.05,
                    "tier": tier_code(row.tier),
                }
                for row in iso_rows.itertuples()
            ]
        )
        await session.execute(insert(BatchPeakOccurrence), occurrences)
        await session.commit()

    yield ids

    async with async_session_factory() as session:
        await session.execute(
            delete(SampleBatch).where(SampleBatch.sample_batch_id == ids.batch)
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.sample_file_id.in_(ids.file_ids))
        )
        await session.execute(
            delete(TargetCollection).where(
                TargetCollection.target_collection_id == ids.collection
            )
        )
        await session.execute(
            delete(TargetCompound).where(
                TargetCompound.target_compound_id.in_(ids.compounds)
            )
        )
        await session.execute(
            delete(IonizationMode).where(IonizationMode.ionization_mode_id == ids.mode)
        )
        await session.execute(
            delete(Instrument).where(Instrument.instrument_id == ids.instrument)
        )
        await session.execute(delete(Dataset).where(Dataset.dataset_id == ids.dataset))
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == ids.workspace)
        )
        if ids.mechanisms:
            await session.execute(
                delete(IonizationMechanism).where(
                    IonizationMechanism.ionization_mechanism_id.in_(ids.mechanisms)
                )
            )
        await session.commit()


@pytest_asyncio.fixture(scope="module")
async def other_batch(async_session_factory, test_users):
    """A batch of a workspace only the owner is a member of."""
    async with async_session_factory() as session:
        workspace_id = await _workspace(session, test_users, ("owner",))
        dataset_id, batch_id = await _batch(session, workspace_id, "Elsewhere")
        await session.commit()
    yield batch_id
    async with async_session_factory() as session:
        await session.execute(
            delete(SampleBatch).where(SampleBatch.sample_batch_id == batch_id)
        )
        await session.execute(delete(Dataset).where(Dataset.dataset_id == dataset_id))
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == workspace_id)
        )
        await session.commit()


@pytest_asyncio.fixture
async def sdk_token(async_session_factory, test_users):
    """A real ``mascope_sdk`` API token of the guest user."""
    token = f"figures-{gen_id()}".ljust(43, "x")
    async with async_session_factory() as session:
        session.add(
            AccessToken(
                token_hash=hash_access_token(token),
                user_id=test_users["guest"].id,
                service_name="mascope_sdk",
            )
        )
        await session.commit()
    yield token
    async with async_session_factory() as session:
        await session.execute(
            delete(AccessToken).where(
                AccessToken.token_hash == hash_access_token(token)
            )
        )
        await session.commit()
