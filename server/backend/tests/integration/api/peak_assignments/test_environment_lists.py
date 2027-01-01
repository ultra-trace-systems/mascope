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
- the preview shows the mix and the lists, and a sample retagged after its
  run makes the batch read stale, with no run started.

The database is shared by the session: the registry rows, the field's
allowed values and the reference lists made here are removed afterwards.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select

from mascope_backend.api.new.metadata.acquisition_service import (
    write_acquisition_metadata,
)
from mascope_backend.api.new.metadata.environment_service import (
    sync_environment_field,
)
from mascope_backend.api.new.peak_assignments import sample_inputs, stage_resolve
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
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
    Dataset,
    Environment,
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
async def world(async_session_factory, test_users):
    """A batch of three samples on one mode, four lists, two environments."""
    suffix = gen_id(6).lower()
    ids = {
        "workspace": gen_id(),
        "dataset": gen_id(),
        "batch": gen_id(),
        "mode": gen_id(),
        "mechanism": gen_id(),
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
            (SampleItem, SampleItem.sample_item_id, items),
            (SampleFile, SampleFile.sample_file_id, files),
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
        (row["context_source"], row["environment_context"], row["samples"])
        for row in body["data"]
    ) == [("environment", "one", 2), ("profile", "untagged", 1)]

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


async def test_a_sample_retagged_after_its_run_makes_the_batch_stale(
    guest_client, async_session_factory, world
):
    # A run of the first sample, under its batch's environments as they were.
    resolved = await _resolved(world.samples[0])
    async with async_session_factory() as session:
        session.add(
            PeakAssignmentRun(
                peak_assignment_run_id=gen_id(),
                sample_item_id=world.samples[0].sample_item_id,
                engine_version="test",
                status="completed",
                config={"resolved_profile": resolved.snapshot()},
                peak_assignment_run_utc_created=_NOW,
            )
        )
        await session.commit()

    async def preview():
        response = await guest_client.get(
            f"/api/peak-assignments/batch/{world.ids['batch']}/profile-preview"
        )
        assert response.status_code == 200
        return response.json()["environments"]

    async def runs():
        async with async_session_factory() as session:
            return await session.scalar(
                select(func.count()).where(
                    PeakAssignmentRun.sample_item_id.in_(
                        [sample.sample_item_id for sample in world.samples]
                    )
                )
            )

    assert (await preview())["stale"] is False

    await _tag(world, [world.keys["coast"]])

    environments = await preview()
    assert environments["stale"] is True
    # Only the sample with a run can be stale; the others have nothing to
    # redo. Nothing re-ran on the change.
    assert environments["stale_samples"] == 1
    assert await runs() == 1
