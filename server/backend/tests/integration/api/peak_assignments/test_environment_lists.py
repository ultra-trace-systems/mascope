"""Integration: a batch's environments select the lists Stage A reads.

``docs/dev/sample_filters_and_metadata.md``, section 4.6 (MAS-342). A sample
is tagged with environments the way a person tags it, through the acquisition
metadata write; the environment registry joins each key to a chemistry
context and to regimes, and the lists declare theirs. What these pin, on the
stored tags:

- an untagged batch reads every list, as before environments;
- a tagged batch leaves out a list whose regimes its environments do not
  name, and keeps an always-active one and a list that declares none;
- one untagged sample in the batch makes it every list again;
- the run's resolution records the environments, the regimes and the lists
  read, and takes the one context the sample's environments name;
- the preview shows the mix and the lists, and a sample retagged after it was
  assigned makes the batch read stale, with no run started: against its latest
  run, or against the fold of a batch assigned without runs, whose next pass
  then folds it again;
- no list of the other polarity, or outside the deployment's licences, is named
  as read.

The database is shared by the session: the registry rows, the field's
allowed values and the reference lists made here are removed afterwards.
"""

import dataclasses
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select, update

from mascope_backend.api.new.metadata.acquisition_service import (
    write_acquisition_metadata,
)
from mascope_backend.api.new.metadata.environment_service import (
    sync_environment_field,
)
from mascope_backend.api.new.peak_assignments import (
    batch_fold,
    batch_stages,
    environment_records,
    sample_inputs,
    stage_resolve,
)
from mascope_backend.api.new.peak_assignments.batch_peaks_controller import (
    fold_sample_into_batch_peaks,
)
from mascope_backend.api.new.peak_assignments.batch_stages import (
    assign_batch,
    last_pass,
    needs_fold,
)
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.fold_view import (
    fold_run_id,
)
from mascope_backend.api.new.peak_assignments.model_readers import (
    record_sample_model,
)
from mascope_backend.api.new.peak_assignments.profiles import (
    SOURCE_ENVIRONMENT,
    SOURCE_PROFILE,
)
from mascope_backend.api.new.peak_assignments.run_context import RUN, RunContext
from mascope_backend.api.new.peak_assignments.sample_mechanisms import (
    fetch_sample_mechanisms,
)
from mascope_backend.db import (
    AcquisitionMetadata,
    BatchPeak,
    BatchPeakRun,
    Dataset,
    Environment,
    InstrumentFunction,
    IonizationMechanism,
    IonizationMode,
    MetadataField,
    PeakAssignmentRun,
    ReferenceCompound,
    ReferenceSource,
    SampleBatch,
    SampleFile,
    SampleItem,
    Workspace,
    WorkspaceMember,
)
from mascope_backend.db.id import gen_id
from mascope_reference import canonical_formula, monoisotopic_mass


pytestmark = pytest.mark.asyncio

_NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)

#: The mode's one mechanism, looked up before it is made: the notation is
#: unique, and another test may hold the row.
_NOTATION = "[M+Rb]+"

#: The lists: name -> (regimes, always active, formula). The formulas are ones
#: no other test's list holds, so the known set is read for these alone.
_LISTS = {
    "terpenes": (["monoterpene_ox"], None, "C10H16O5"),
    "isoprene": (["isoprene_ox"], None, "C5H10O4"),
    "always": (["isoprene_ox"], True, "C4H10O3"),
    "mirror": (None, None, "C3H8O3"),
}


@pytest_asyncio.fixture
async def world(async_session_factory, test_users, pa_sample_view):
    """A batch of three samples on one mode, four lists, two environments."""
    suffix = gen_id(6).lower()
    ids = {
        "workspace": gen_id(),
        "dataset": gen_id(),
        "batch": gen_id(),
        "mode": gen_id(),
        "mechanism": gen_id(),
        "function": gen_id(),
    }
    files = [gen_id() for _ in range(3)]
    items = [gen_id() for _ in range(3)]
    keys = {"forest": f"forest-{suffix}", "coast": f"coast-{suffix}"}
    environment_ids = [gen_id(16), gen_id(16)]
    source_ids = {}
    async with async_session_factory() as session:
        if (
            await session.scalar(
                select(MetadataField).where(MetadataField.key == "environment")
            )
        ) is None:
            # The shipped field the migration seeds; create_all makes none.
            session.add(
                MetadataField(
                    metadata_field_id="sysfieldenvironm",
                    key="environment",
                    label="Environment",
                    type="tags",
                    allowed_values=[],
                    system=True,
                    created_utc=_NOW,
                    modified_utc=_NOW,
                )
            )
        session.add_all(
            [
                Environment(
                    environment_id=environment_ids[0],
                    key=keys["forest"],
                    label="Forest",
                    chemistry_context="chamber",
                    regimes=["monoterpene_ox", "biogenic_soa"],
                ),
                Environment(
                    environment_id=environment_ids[1],
                    key=keys["coast"],
                    label="Coast",
                    chemistry_context="water",
                    regimes=[],
                ),
                # A sample with none is a blank, which no fold reads.
                InstrumentFunction(
                    instrument_function_id=ids["function"],
                    instrument="test-orbion",
                    method_file="environment-lists.meth",
                    datetime_utc=_NOW,
                ),
                Workspace(
                    workspace_id=ids["workspace"],
                    workspace_name=f"Environment lists {ids['workspace']}",
                    workspace_status="active",
                    workspace_utc_created=_NOW,
                    workspace_utc_modified=_NOW,
                ),
            ]
        )
        existing = await session.scalar(
            select(IonizationMechanism).where(
                IonizationMechanism.ionization_mechanism == _NOTATION
            )
        )
        made_mechanism = existing is None
        if made_mechanism:
            session.add(
                IonizationMechanism(
                    ionization_mechanism_id=ids["mechanism"],
                    ionization_mechanism_polarity="+",
                    ionization_mechanism=_NOTATION,
                )
            )
        else:
            ids["mechanism"] = existing.ionization_mechanism_id
        await session.flush()
        await sync_environment_field(session)
        for role_name, user in test_users.items():
            session.add(
                WorkspaceMember(
                    workspace_member_id=gen_id(),
                    workspace_id=ids["workspace"],
                    user_id=user.id,
                    workspace_role=role_name,
                    granted_at=_NOW,
                    granted_by=user.id,
                )
            )
        session.add_all(
            [
                Dataset(
                    dataset_id=ids["dataset"],
                    workspace_id=ids["workspace"],
                    dataset_name=f"Environment lists {ids['dataset']}",
                    dataset_utc_created=_NOW,
                ),
                IonizationMode(
                    ionization_mode_id=ids["mode"],
                    ionization_mode_name=f"Environment lists {ids['mode']}",
                    ionization_mode_token=f"env{ids['mode']}",
                    ionization_mode_polarity="+",
                    ionization_mechanism_ids=[ids["mechanism"]],
                ),
            ]
        )
        await session.flush()
        session.add(
            SampleBatch(
                sample_batch_id=ids["batch"],
                dataset_id=ids["dataset"],
                sample_batch_name=f"Environment lists {ids['batch']}",
                sample_batch_utc_created=_NOW,
            )
        )
        await session.flush()
        for file_id, item_id in zip(files, items):
            session.add(
                SampleFile(
                    sample_file_id=file_id,
                    filename=f"test-orbion_{file_id}.raw",
                    instrument="test-orbion",
                    datetime=datetime(2027, 1, 1),
                    datetime_utc=_NOW,
                    length=60.0,
                    range=[50.0, 500.0],
                    polarity="+",
                    instrument_function_id=ids["function"],
                )
            )
            await session.flush()
            session.add(
                SampleItem(
                    sample_item_id=item_id,
                    sample_batch_id=ids["batch"],
                    sample_file_id=file_id,
                    sample_item_name=f"Environment lists {item_id}",
                    sample_item_type="SAMPLE",
                    sample_item_attributes={},
                    polarity="+",
                    ionization_mode_id=ids["mode"],
                    sample_item_utc_created=_NOW,
                )
            )
        for name, (regimes, always, formula) in _LISTS.items():
            source = ReferenceSource(
                name=f"env-{name}-{suffix}",
                version=f"v-{name}",
                license="CC-BY-4.0",
                record_count=1,
                is_active=True,
                ingested_at=_NOW,
                known_window={},
                applies_to_contexts=regimes,
                always_active=always,
            )
            session.add(source)
            await session.flush()
            source_ids[name] = source.reference_source_id
            canonical = canonical_formula(formula)
            session.add(
                ReferenceCompound(
                    reference_source_id=source.reference_source_id,
                    formula=canonical,
                    monoisotopic_mass=monoisotopic_mass(canonical),
                    inchikey=None,
                    name=f"env {name}",
                    smiles=None,
                    inchi=None,
                    source_native_id=f"env-{name}",
                    xrefs={},
                    license="CC-BY-4.0",
                )
            )
        await session.commit()
    samples = [
        SimpleNamespace(
            sample_item_id=item_id,
            sample_item_name=f"Environment lists {item_id}",
            sample_batch_id=ids["batch"],
            sample_file_id=file_id,
            filename=f"test-orbion_{file_id}.raw",
            instrument="test-orbion",
            polarity="+",
        )
        for file_id, item_id in zip(files, items)
    ]
    sample_inputs._reference_isotope_cache.clear()
    yield SimpleNamespace(
        ids=ids,
        samples=samples,
        keys=keys,
        source_ids=source_ids,
        suffix=suffix,
        owner=test_users["owner"],
    )
    sample_inputs._reference_isotope_cache.clear()
    async with async_session_factory() as session:
        for table, column, values in [
            (PeakAssignmentRun, PeakAssignmentRun.sample_item_id, items),
            (AcquisitionMetadata, AcquisitionMetadata.sample_file_id, files),
            (BatchPeak, BatchPeak.sample_batch_id, [ids["batch"]]),
            (BatchPeakRun, BatchPeakRun.sample_batch_id, [ids["batch"]]),
            (SampleItem, SampleItem.sample_item_id, items),
            (SampleFile, SampleFile.sample_file_id, files),
            (
                InstrumentFunction,
                InstrumentFunction.instrument_function_id,
                [ids["function"]],
            ),
            (SampleBatch, SampleBatch.sample_batch_id, [ids["batch"]]),
            (Dataset, Dataset.dataset_id, [ids["dataset"]]),
            (WorkspaceMember, WorkspaceMember.workspace_id, [ids["workspace"]]),
            (Workspace, Workspace.workspace_id, [ids["workspace"]]),
            (IonizationMode, IonizationMode.ionization_mode_id, [ids["mode"]]),
            (
                IonizationMechanism,
                IonizationMechanism.ionization_mechanism_id,
                [ids["mechanism"]] if made_mechanism else [],
            ),
            (
                ReferenceCompound,
                ReferenceCompound.reference_source_id,
                list(source_ids.values()),
            ),
            (
                ReferenceSource,
                ReferenceSource.reference_source_id,
                list(source_ids.values()),
            ),
            (Environment, Environment.environment_id, environment_ids),
        ]:
            await session.execute(delete(table).where(column.in_(values)))
        await sync_environment_field(session)
        await session.commit()


async def _tag(world, *tags_per_sample):
    """Tag each sample's file, in order, as a person does: None unsets."""
    changes = [
        {
            "sample_file_id": sample.sample_file_id,
            "part_key": "",
            "values": {} if tags is None else {"environment": tags},
            "unset": ["environment"] if tags is None else [],
        }
        for sample, tags in zip(world.samples, tags_per_sample)
    ]
    await write_acquisition_metadata(changes, world.owner)


async def _resolved(sample, config=None):
    """The run's resolution of the sample, as the resolve stage makes it."""
    ctx = RunContext(
        path=RUN, sample=sample, config=config or PeakAssignmentConfig(), run_id="r"
    )
    ctx.mechanism_ids, ctx.mechanisms = await fetch_sample_mechanisms(sample)
    ctx.instrument_type = "orbi"
    return await stage_resolve._resolved_chemistry(ctx)


async def _listed(world, sample, resolved) -> set[str]:
    """Which of the lists the sample's known set holds a formula of, under the
    regimes the run resolved."""
    mechanism_ids, mechanisms = await fetch_sample_mechanisms(sample)
    known = await sample_inputs._fetch_known_isotopes(
        sample,
        0.01,
        mechanism_ids,
        mechanisms,
        known_window=None,
        resolution=None,
        regimes=resolved.regimes,
    )
    formulas = set(known["target_compound_formula"]) if not known.empty else set()
    return {
        name
        for name, (_, _, formula) in _LISTS.items()
        if canonical_formula(formula) in formulas
    }


def _ours(world, lists) -> dict[str, dict]:
    """The lists of this test among those named, by their short name."""
    by_id = {source_id: name for name, source_id in world.source_ids.items()}
    return {
        by_id[entry["reference_source_id"]]: entry
        for entry in lists
        if entry["reference_source_id"] in by_id
    }


async def test_an_untagged_batch_reads_every_list(world):
    resolved = await _resolved(world.samples[0])
    assert resolved.regimes is None
    assert await _listed(world, world.samples[0], resolved) == set(_LISTS)
    assert set(_ours(world, resolved.lists_read)) == set(_LISTS)


async def test_a_tagged_batch_leaves_out_a_list_its_environments_do_not_select(
    world,
):
    forest = [world.keys["forest"]]
    await _tag(world, forest, forest, forest)

    resolved = await _resolved(world.samples[0])

    assert resolved.regimes == frozenset({"biogenic_soa", "monoterpene_ox"})
    # The isoprene list declares a regime no environment names: left out. The
    # always-active list and the one that declares nothing are kept.
    assert await _listed(world, world.samples[0], resolved) == {
        "terpenes",
        "always",
        "mirror",
    }
    # The run records the id and version of every list it read.
    read = _ours(world, resolved.snapshot()["lists_read"])
    assert set(read) == {"terpenes", "always", "mirror"}
    assert read["terpenes"]["version"] == "v-terpenes"
    snapshot = resolved.snapshot()
    assert snapshot["regimes"] == ["biogenic_soa", "monoterpene_ox"]
    assert snapshot["environments"]["sample"] == forest
    assert snapshot["environments"]["batch"] == {world.keys["forest"]: 3}
    # On auto the sample takes the one context its environments name.
    assert (resolved.context.name, resolved.context_source) == (
        "chamber",
        SOURCE_ENVIRONMENT,
    )


async def test_one_untagged_sample_makes_the_batch_read_every_list(world):
    forest = [world.keys["forest"]]
    await _tag(world, forest, forest, None)

    resolved = await _resolved(world.samples[0])

    assert resolved.regimes is None
    assert await _listed(world, world.samples[0], resolved) == set(_LISTS)
    # The tagged sample still takes its environments' context.
    assert resolved.context_source == SOURCE_ENVIRONMENT


async def test_environments_that_disagree_take_the_profile_s_context(world):
    both = [world.keys["forest"], world.keys["coast"]]
    await _tag(world, both, both, both)

    resolved = await _resolved(world.samples[0])

    assert resolved.context_source == SOURCE_PROFILE
    assert resolved.environments.context_reading == "disagree"
    # The coast names no regimes, so the union is the forest's.
    assert resolved.regimes == frozenset({"biogenic_soa", "monoterpene_ox"})


async def test_the_preview_shows_the_mix_and_the_lists(guest_client, world):
    await _tag(world, [world.keys["forest"]], [world.keys["forest"]], None)

    response = await guest_client.get(
        f"/api/peak-assignments/batch/{world.ids['batch']}/profile-preview"
    )

    assert response.status_code == 200
    body = response.json()
    environments = body["environments"]
    assert environments["environments"] == [
        {"key": world.keys["forest"], "label": "Forest", "samples": 2}
    ]
    assert environments["untagged"] == 1
    # One untagged sample: every list.
    assert environments["regimes"] is None
    assert all(entry["read"] for entry in _ours(world, environments["lists"]).values())
    # A mixed batch is shown, not refused: each part with its own context.
    assert sorted(
        (
            (row["context_sources"], row["environment_contexts"], row["samples"])
            for row in body["data"]
        ),
        key=lambda part: -part[2],
    ) == [({"environment": 2}, {"one": 2}, 2), ({"profile": 1}, {"untagged": 1}, 1)]

    forest = [world.keys["forest"]]
    await _tag(world, forest, forest, forest)
    response = await guest_client.get(
        f"/api/peak-assignments/sample/{world.samples[0].sample_item_id}"
        "/profile-preview"
    )
    lists = _ours(world, response.json()["environments"]["lists"])
    assert {name: entry["read"] for name, entry in lists.items()} == {
        "terpenes": True,
        "isoprene": False,
        "always": True,
        "mirror": True,
    }


async def _preview(client, world) -> dict:
    """The environments of the batch's preview."""
    response = await client.get(
        f"/api/peak-assignments/batch/{world.ids['batch']}/profile-preview"
    )
    assert response.status_code == 200, response.text
    return response.json()["environments"]


async def _add_run(async_session_factory, sample, *, minutes=0, config=None, **values):
    """A completed run of the sample, under the environments it resolves now."""
    if config is None:
        config = {"resolved_profile": (await _resolved(sample)).snapshot()}
    async with async_session_factory() as session:
        session.add(
            PeakAssignmentRun(
                peak_assignment_run_id=gen_id(),
                sample_item_id=sample.sample_item_id,
                engine_version="test",
                status="completed",
                config=config,
                peak_assignment_run_utc_created=_NOW + timedelta(minutes=minutes),
                **values,
            )
        )
        await session.commit()


async def _runs(async_session_factory, world) -> int:
    async with async_session_factory() as session:
        return await session.scalar(
            select(func.count()).where(
                PeakAssignmentRun.sample_item_id.in_(
                    [sample.sample_item_id for sample in world.samples]
                )
            )
        )


#: The one species the folds of these tests give: the isoprene list's.
_FOLDED = "C5H10O4"


async def _fold(world, sample, *, kept=True, touched=None):
    """Fold the sample with no run, as ingest and a pass of the batch do: its
    members, and the environments it is read under now beside them."""
    row = SimpleNamespace(
        peak_assignment_id=gen_id(32),
        peak_assignment_run_id=fold_run_id(sample.sample_item_id),
        sample_item_id=sample.sample_item_id,
        sample_peak_id="p1",
        sample_peak_mz=221.0,
        sample_peak_tof=None,
        sample_peak_intensity=9000.0,
        role="M0",
        assigned_formula=_FOLDED,
        ion_formula="C5H10O4Rb+",
        ionization_mechanism_id=world.ids["mechanism"],
        target_compound_id=None,
        target_ion_id=None,
        source="database",
        tier="assigned",
        fit_score=0.9,
        mz_error_ppm=0.4,
        owner_peak_assignment_id=None,
        provenance=None,
        evidence=None,
        p_correct=None,
    )
    batch = await fold_sample_into_batch_peaks(
        sample.sample_item_id, rows=[row], persisted=False, defer_consensus_to=touched
    )
    if kept:
        resolved = await _resolved(sample)
        await record_sample_model(
            sample.sample_item_id,
            {environment_records.ENVIRONMENTS_KEY: resolved.environments.record()},
        )
    return batch


@pytest.fixture
def passes(monkeypatch, world):
    """A pass of the batch whose stages do nothing and whose fold of a sample
    with no run is :func:`_fold`; the samples it folded, by id."""
    folded = []
    by_id = {sample.sample_item_id: sample for sample in world.samples}

    async def fold(sample_item_id, *, defer_consensus_to=None):
        folded.append(sample_item_id)
        return await _fold(world, by_id[sample_item_id], touched=defer_consensus_to)

    async def nothing(call):
        return [{"status": "success", "message": "Ran."}]

    monkeypatch.setattr(batch_fold, "fold_sample_peaks_without_run", fold)
    monkeypatch.setattr(
        batch_stages,
        "STAGE_BY_NAME",
        {
            spec.stage: dataclasses.replace(spec, run=nothing)
            for spec in batch_stages.STAGES
        },
    )
    return folded


async def test_a_sample_retagged_after_its_run_makes_the_batch_stale(
    guest_client, async_session_factory, world
):
    # A run of the first sample, under its batch's environments as they were.
    first = world.samples[0]
    await _add_run(async_session_factory, first)
    environments = await _preview(guest_client, world)
    assert environments["stale"] is False

    await _tag(world, [world.keys["coast"]])

    environments = await _preview(guest_client, world)
    assert environments["stale"] is True
    # Only the sample that was assigned can be stale; the others have nothing
    # to redo. Nothing re-ran on the change.
    assert (environments["stale_samples"], environments["stale_runs"]) == (1, 1)
    assert await _runs(async_session_factory, world) == 1

    # Run again under the new tags: its latest run is the one compared.
    await _add_run(async_session_factory, first, minutes=1)
    assert (await _preview(guest_client, world))["stale"] is False


async def test_a_decoy_run_does_not_answer_for_the_sample(
    guest_client, async_session_factory, world
):
    first = world.samples[0]
    await _add_run(async_session_factory, first)
    await _tag(world, [world.keys["coast"]])
    # Its decoys are read under the new tags; what the sample shows is not.
    await _add_run(async_session_factory, first, minutes=1, decoy="swap")
    assert (await _preview(guest_client, world))["stale_samples"] == 1


async def test_an_import_is_never_stale(guest_client, async_session_factory, world):
    """No environment selected what another engine read, and a fold would take
    the sample from the import again."""
    first = world.samples[0]
    await _fold(world, first)
    await _add_run(async_session_factory, first, config={}, engine="other-engine")
    await _tag(world, [world.keys["coast"]])
    assert (await _preview(guest_client, world))["stale"] is False
    assert await needs_fold(world.ids["batch"]) == []


async def test_a_batch_folded_without_runs_goes_stale_and_its_pass_folds_it(
    guest_client, async_session_factory, world, passes
):
    """What ingest and a batch pass leave: members and no run. Each sample's
    fold keeps the environments it was read under, so a retag shows on a batch
    no pass ever ran on too, and the next pass reads the lists again."""
    batch_id = world.ids["batch"]
    for sample in world.samples:
        await _fold(world, sample)
    assert (await _preview(guest_client, world))["stale"] is False
    assert await needs_fold(batch_id) == []

    forest = [world.keys["forest"]]
    await _tag(world, forest, forest, forest)

    environments = await _preview(guest_client, world)
    assert environments["stale"] is True
    assert (environments["stale_samples"], environments["stale_runs"]) == (3, 0)
    assert await needs_fold(batch_id) == ["environments_changed"]

    await assign_batch(sample_batch_id=batch_id, user_id=None, process_id="pass-1")

    assert sorted(passes) == sorted(sample.sample_item_id for sample in world.samples)
    assert (await _preview(guest_client, world))["stale"] is False
    assert await needs_fold(batch_id) == []
    # The pass records what it read of the batch as a whole.
    async with async_session_factory() as session:
        done = await last_pass(session, batch_id)
        run = await session.get(BatchPeakRun, done["batch_peak_run_id"])
    assert run.summary["fold"] == {"ran": True, "reasons": ["environments_changed"]}
    read = run.summary["environments"]
    assert read["batch"] == {world.keys["forest"]: 3}
    assert read["untagged"] == 0
    assert read["regimes"] == ["biogenic_soa", "monoterpene_ox"]
    assert set(_ours(world, read["lists_read"])) == {"terpenes", "always", "mirror"}


async def test_a_sample_with_a_run_of_its_own_is_no_reason_to_fold(
    guest_client, async_session_factory, world
):
    """A pass takes it from that run, so folding would change nothing: only a
    new run of the sample reads the lists again."""
    for sample in world.samples:
        await _fold(world, sample)
        await _add_run(async_session_factory, sample)
    await _tag(world, *[[world.keys["forest"]]] * 3)
    environments = await _preview(guest_client, world)
    assert (environments["stale_samples"], environments["stale_runs"]) == (3, 3)
    assert await needs_fold(world.ids["batch"]) == []


async def test_a_fold_that_kept_no_environments_read_every_list(guest_client, world):
    """One from before folds kept them: as an untagged sample was read."""
    await _fold(world, world.samples[0], kept=False)
    assert (await _preview(guest_client, world))["stale"] is False
    await _tag(world, *[[world.keys["forest"]]] * 3)
    # The two samples nothing was assigned of are not counted.
    environments = await _preview(guest_client, world)
    assert (environments["stale_samples"], environments["stale_runs"]) == (1, 0)


async def test_a_sample_no_fold_reads_does_not_ask_for_one(
    async_session_factory, world
):
    """Its calibration is unverified since: a fold skips it, so a pass would
    fold the whole batch again each time and leave it as it was."""
    for sample in world.samples:
        await _fold(world, sample)
    async with async_session_factory() as session:
        await session.execute(
            update(SampleFile)
            .where(
                SampleFile.sample_file_id.in_(
                    [sample.sample_file_id for sample in world.samples]
                )
            )
            .values(mz_calibration={"verified": False})
        )
        await session.commit()
    await _tag(world, *[[world.keys["forest"]]] * 3)
    assert await needs_fold(world.ids["batch"]) == []


async def test_lists_of_the_other_polarity_or_licence_are_not_named_as_read(
    guest_client, async_session_factory, world, monkeypatch
):
    async with async_session_factory() as session:
        for name, values in {
            "terpenes": {"polarity": "negative"},
            "always": {"license": "restricted"},
        }.items():
            await session.execute(
                update(ReferenceSource)
                .where(ReferenceSource.reference_source_id == world.source_ids[name])
                .values(**values)
            )
        await session.commit()

    async def named() -> tuple[set[str], set[str]]:
        resolved = await _resolved(world.samples[0])
        preview = await _preview(guest_client, world)
        return (
            set(_ours(world, resolved.lists_read)),
            set(_ours(world, preview["lists"])),
        )

    # The samples are positive: the run and the preview leave the list out.
    ungated = {"isoprene", "always", "mirror"}
    assert await named() == (ungated, ungated)
    monkeypatch.setattr(
        environment_records, "reference_license_gate", lambda: ["CC-BY-4.0"]
    )
    gated = {"isoprene", "mirror"}
    assert await named() == (gated, gated)


async def test_a_row_of_the_ledger_names_only_what_its_fold_s_lists_hold(
    guest_client, world
):
    """Opened from the batch ledger, where no run records the regimes: the
    row's fold kept them."""
    first = world.samples[0]

    async def named() -> set[str]:
        response = await guest_client.get(
            f"/api/peak-assignments/sample/{first.sample_item_id}"
        )
        assert response.status_code == 200, response.text
        row = response.json()["data"][0]
        assert row["assigned_formula"] == _FOLDED
        response = await guest_client.get(
            f"/api/peak-assignments/sample/{first.sample_item_id}"
            f"/assignment/{row['peak_assignment_id']}"
        )
        assert response.status_code == 200, response.text
        detail = response.json()["data"][0]
        return {known["name"] for known in detail["known_compounds"]}

    await _fold(world, first)
    assert "env isoprene" in await named()
    # The forest's regimes leave the isoprene list out.
    await _tag(world, *[[world.keys["forest"]]] * 3)
    assert "env isoprene" in await named()
    await _fold(world, first)
    assert "env isoprene" not in await named()
