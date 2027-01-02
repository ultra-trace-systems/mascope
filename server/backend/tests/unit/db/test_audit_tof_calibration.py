"""
The TOF calibration audit script: what it reads, how it reproduces the node's
stored fit, and what it reports.

The refit itself is the node's handler and is tested beside it
(``tests/unit/api/calibration/test_tof_calibration_audit.py``). Here: the
configuration an operator types, which files a run reads, the mode's sets
from the database, one file's audit end to end on a sample file on disk, and
how files add up to a report. The database is the unit tests' own.
"""

import asyncio
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from test_utils import gen_test_id

import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration.lib import calibration_mz_fit
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibration_audit as audit,
)
from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    TOF_CALIBRATION_NODE_VERSION,
    TofCalibrationHandler,
)
from mascope_backend.api.controllers.target.lib.compute.target_ions_compute import (
    generate_target_ions_from_composition,
)
from mascope_backend.api.models.target.compounds.target_compound_pydantic_model import (
    TargetCompoundBase,
)
from mascope_backend.db import (
    Dataset,
    Instrument,
    InstrumentFunction,
    IonizationMechanism,
    IonizationMode,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCollection,
    TargetCompound,
    TargetCompoundInTargetCollection,
    TargetIon,
    TargetIsotope,
    Workspace,
)
from mascope_backend.db.scripts import audit_tof_calibration as script
from mascope_signal.peak import write_empty_peak_timeseries


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api" / "calibration"))
import tof_audit_support as support  # noqa: E402


@pytest.fixture
def filestore(tmp_path, monkeypatch):
    monkeypatch.setattr(m_name.runtime.meta, "filestore", str(tmp_path))
    monkeypatch.setattr(m_name, "_INSTRUMENT_TYPE", {})
    return tmp_path


@pytest.fixture
def no_env(monkeypatch):
    """No audit variable set but the instrument."""
    for name in script.os.environ.copy():
        if name.startswith("TOF_AUDIT_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("TOF_AUDIT_INSTRUMENT", "TOF H")
    return monkeypatch


def test_the_script_can_be_run():
    """``mascope db script run`` finds a script by its callable main()."""
    assert callable(script.main)


def test_it_declares_that_it_writes_nothing():
    """So the runner takes no backup before it, which it would on a site
    before every reading."""
    from mascope_cli.pg import script_writes_nothing

    assert script_writes_nothing(Path(script.__file__).read_text(encoding="utf-8"))


# --- Configuration ---


def test_the_instrument_is_required(no_env):
    no_env.delenv("TOF_AUDIT_INSTRUMENT")
    with pytest.raises(ValueError, match="TOF_AUDIT_INSTRUMENT"):
        script.read_config()


def test_the_defaults_are_the_last_seven_days_of_every_file(no_env):
    config = script.read_config(today=date(2026, 10, 20))
    assert (config.first_day, config.last_day) == (
        date(2026, 10, 14),
        date(2026, 10, 20),
    )
    assert config.per_day == 0
    assert config.models == (0,)
    assert config.band_edges == audit.DEFAULT_BAND_EDGES
    assert config.series == audit.DEFAULT_CLUSTER_SERIES
    assert config.families is None
    assert config.sets == {}
    assert (config.family_window_spacing, config.family_peaked_iqr) == (0.5, 0.5)
    assert config.family_min_peaks == 10
    assert not config.as_json


def test_everything_can_be_set(no_env):
    no_env.setenv("TOF_AUDIT_FROM", "2026-10-12")
    no_env.setenv("TOF_AUDIT_TO", "2026-10-18")
    no_env.setenv("TOF_AUDIT_PER_DAY", "40")
    no_env.setenv("TOF_AUDIT_MODE", "Propylamine")
    no_env.setenv(
        "TOF_AUDIT_SETS", '{"proposed": ["C13H25NO2"], "old": {"collection": "c1"}}'
    )
    no_env.setenv("TOF_AUDIT_BANDS", "40,100,200")
    no_env.setenv("TOF_AUDIT_FAMILIES", "[M+NO3]-, [M-H]-")
    no_env.setenv("TOF_AUDIT_SERIES", "none")
    no_env.setenv("TOF_AUDIT_FAMILY_SNR", "30")
    no_env.setenv("TOF_AUDIT_FAMILY_WINDOW_PPM", "20")
    no_env.setenv("TOF_AUDIT_FAMILY_WINDOW_SPACING", "0.25")
    no_env.setenv("TOF_AUDIT_FAMILY_PEAKED_IQR", "0.3")
    no_env.setenv("TOF_AUDIT_FAMILY_MIN_PEAKS", "4")
    no_env.setenv("TOF_AUDIT_FAMILY_DBE_MAX", "2")
    no_env.setenv("TOF_AUDIT_JSON", "1")

    config = script.read_config()

    assert (config.first_day, config.last_day) == (
        date(2026, 10, 12),
        date(2026, 10, 18),
    )
    assert config.per_day == 40
    assert config.mode == "Propylamine"
    assert config.sets == {"proposed": ["C13H25NO2"], "old": {"collection": "c1"}}
    assert config.band_edges == (40.0, 100.0, 200.0)
    assert config.families == ("[M+NO3]-", "[M-H]-")
    assert config.series == {}
    assert (config.family_snr, config.family_window_ppm, config.family_dbe_max) == (
        30.0,
        20.0,
        2,
    )
    assert (config.family_window_spacing, config.family_peaked_iqr) == (0.25, 0.3)
    assert config.family_min_peaks == 4
    assert config.as_json


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("TOF_AUDIT_TO", "2026-10-01", "after"),
        ("TOF_AUDIT_FROM", "12.10.2026", "not a date"),
        ("TOF_AUDIT_PER_DAY", "ten", "not a number"),
        ("TOF_AUDIT_PER_DAY", "-1", "below"),
        ("TOF_AUDIT_FAMILY_MIN_PEAKS", "0", "below"),
        ("TOF_AUDIT_SETS", "{proposed", "not valid JSON"),
        ("TOF_AUDIT_SETS", '{"stored": ["C3H9N"]}', "reserved"),
        ("TOF_AUDIT_SETS", '{"collection": ["C3H9N"]}', "reserved"),
        ("TOF_AUDIT_SETS", '{"proposed": []}', "list of formulas"),
        ("TOF_AUDIT_SETS", '{"proposed": "C3H9N"}', "list of formulas"),
        ("TOF_AUDIT_SETS", '["C3H9N"]', "map set names"),
        ("TOF_AUDIT_MODELS", "5", "cannot be fitted"),
        ("TOF_AUDIT_MODELS", "0,nodes", "not a list"),
        ("TOF_AUDIT_MODELS", "zero", "not a list"),
        ("TOF_AUDIT_BANDS", "100,40", "rise"),
        ("TOF_AUDIT_BANDS", "40,a", "not a list"),
        ("TOF_AUDIT_SERIES", '{"x": {"core": "Br"}}', "series 'x'"),
        ("TOF_AUDIT_FAMILIES", "[M+NO3]-,[M-H]", "'\\[M-H\\]' must end"),
    ],
)
def test_what_cannot_be_read_stops_the_run(no_env, name, value, message):
    """A setting is part of what the report says about itself: one that
    cannot be read stops it rather than falling back to the default."""
    no_env.setenv("TOF_AUDIT_FROM", "2026-10-12")
    no_env.setenv(name, value)
    with pytest.raises(ValueError, match=message):
        script.read_config(today=date(2026, 10, 20))


def test_the_models_are_modes_and_the_node_own_fit(no_env):
    no_env.setenv("TOF_AUDIT_MODELS", "0,2, node")

    config = script.read_config()

    assert config.models == (0, 2, None)
    assert script.fit_names(_mode_audit(), config.models) == [
        "collection/mode0",
        "collection/mode2",
        "collection/node",
    ]


def test_an_empty_setting_is_unset(no_env):
    """What an unset variable looks like once a shell has expanded it."""
    no_env.setenv("TOF_AUDIT_PER_DAY", "")
    no_env.setenv("TOF_AUDIT_SETS", " ")
    config = script.read_config()
    assert config.per_day == 0
    assert config.sets == {}


# --- Which files ---


#: The database record of the site's second file, which a run carries along.
SECOND_RECORD = {"mode": 0, "par": [10850.0, -18500.0], "status": "unfitted"}


def _row(day: int, hour: int, mode: str | None = "m1") -> script.FileRow:
    acquired = datetime(2026, 10, day, hour, tzinfo=UTC)
    return script.FileRow(f"sf{day}-{hour}", f"f{day}-{hour}", acquired, mode)


def test_a_sample_per_day_is_spread_over_the_day():
    rows = [_row(12, hour) for hour in range(10)] + [_row(13, 5)]
    sampled = script.sample_per_day(rows, 3)
    assert [(row.acquired.day, row.acquired.hour) for row in sampled] == [
        (12, 0),
        (12, 4),
        (12, 9),
        (13, 5),
    ]


def test_no_sample_is_every_file():
    rows = [_row(12, hour) for hour in range(10)]
    assert script.sample_per_day(rows, 0) == rows


@pytest_asyncio.fixture
async def site(async_session_factory):
    """An instrument's TOF files around a week, in a mode with a collection
    of three nitrate calibrants. The last file's instrument functions are
    stored in a shape that cannot be read; the other files have none."""
    instrument = f"AuditTof{gen_test_id()[:6]}"
    workspace_id, dataset_id, batch_id = gen_test_id(), gen_test_id(), gen_test_id()
    function_id = gen_test_id()
    collection_id, mode_id, other_mode_id = gen_test_id(), gen_test_id(), gen_test_id()
    added = []

    async with async_session_factory() as session:
        mechanism = (
            await session.execute(
                select(IonizationMechanism).where(
                    IonizationMechanism.ionization_mechanism == "[M]-."
                )
            )
        ).scalar_one_or_none()
        if mechanism is None:
            mechanism = IonizationMechanism(
                ionization_mechanism_id=gen_test_id(),
                ionization_mechanism="[M]-.",
                ionization_mechanism_polarity="-",
            )
            session.add(mechanism)
            added.append(mechanism)
        rows = [
            Workspace(
                workspace_id=workspace_id,
                workspace_name=f"audit {workspace_id}",
                workspace_status="active",
            ),
            Dataset(
                dataset_id=dataset_id,
                workspace_id=workspace_id,
                dataset_name="audit",
                dataset_type="ACQUISITION",
                instrument=instrument,
            ),
            TargetCollection(
                target_collection_id=collection_id,
                target_collection_name=f"audit calibrants {collection_id}",
                target_collection_type="CALIBRATION",
            ),
            IonizationMode(
                ionization_mode_id=mode_id,
                ionization_mode_name=f"Nitrate {mode_id}",
                ionization_mode_polarity="-",
                ionization_mechanism_ids=[mechanism.ionization_mechanism_id],
                calibration_collection_id=collection_id,
            ),
            IonizationMode(
                ionization_mode_id=other_mode_id,
                ionization_mode_name=f"Other {other_mode_id}",
                ionization_mode_polarity="-",
                ionization_mechanism_ids=[mechanism.ionization_mechanism_id],
            ),
        ]
        for formula in ["NO3", "HN2O6", "H2N3O9"]:
            compound = TargetCompound(
                target_compound_id=gen_test_id(), target_compound_formula=formula
            )
            rows.append(compound)
            rows.append(
                TargetCompoundInTargetCollection(
                    target_compound_id=compound.target_compound_id,
                    target_collection_id=collection_id,
                )
            )
            ions, isotopes = generate_target_ions_from_composition(
                TargetCompoundBase(
                    target_compound_id=compound.target_compound_id,
                    target_compound_formula=formula,
                ),
                [mechanism],
            )
            rows.extend(ions)
            rows.extend(isotopes)
        session.add_all(rows)
        await session.flush()
        batch = SampleBatch(
            sample_batch_id=batch_id,
            dataset_id=dataset_id,
            sample_batch_name="audit",
            sample_batch_type="ACQUISITION",
            status="ready",
            polarity="-",
        )
        session.add(batch)
        session.add(
            InstrumentFunction(
                instrument_function_id=function_id,
                instrument=instrument,
                method_file="audit",
                datetime_utc=datetime(2026, 10, 18, 12, tzinfo=UTC),
                peakshape=None,
                resolution_function=None,
            )
        )
        await session.flush()

        files = {}
        for key, (day, instrument_type, mode, name) in {
            "before": (11, "tof", mode_id, instrument),
            "first": (12, "tof", mode_id, instrument),
            "no mode": (13, "tof", None, instrument),
            "second": (14, "tof", mode_id, instrument),
            "last": (18, "tof", mode_id, instrument),
            "after": (19, "tof", mode_id, instrument),
            "orbi": (14, "orbi", mode_id, instrument),
            "other mode": (15, "tof", other_mode_id, instrument),
            "other instrument": (15, "tof", mode_id, f"{instrument}B"),
        }.items():
            sample_file = SampleFile(
                sample_file_id=gen_test_id(),
                filename=f"{name}_2026.10.{day:02d}_12h00m00s_{key.replace(' ', '')}",
                instrument=name,
                instrument_type=instrument_type,
                datetime=datetime(2026, 10, day, 12),
                datetime_utc=datetime(2026, 10, day, 12, tzinfo=UTC),
                length=1.0,
                range=[10.0, 500.0],
                polarity="-",
                mz_calibration=SECOND_RECORD if key == "second" else None,
                instrument_function_id=function_id if key == "last" else None,
            )
            session.add(sample_file)
            await session.flush()
            # Two items of one file, as a file in two batches has
            session.add_all(
                [
                    SampleItem(
                        sample_item_id=gen_test_id(),
                        sample_batch_id=batch_id,
                        sample_file_id=sample_file.sample_file_id,
                        sample_item_name=f"{key} a",
                        sample_item_type="ACQUISITION",
                        ionization_mode_id=None,
                    ),
                    SampleItem(
                        sample_item_id=gen_test_id(),
                        sample_batch_id=batch_id,
                        sample_file_id=sample_file.sample_file_id,
                        sample_item_name=f"{key} b",
                        sample_item_type="ACQUISITION",
                        ionization_mode_id=mode,
                    ),
                ]
            )
            files[key] = sample_file.sample_file_id
        await session.commit()

    yield {
        "instrument": instrument,
        "files": files,
        "mode_id": mode_id,
        "other_mode_id": other_mode_id,
        "collection_id": collection_id,
        "mechanism": mechanism,
        "function_id": function_id,
    }

    async with async_session_factory() as session:
        await session.execute(
            delete(SampleItem).where(SampleItem.sample_batch_id == batch_id)
        )
        await session.execute(
            delete(SampleFile).where(
                SampleFile.instrument.in_([instrument, f"{instrument}B"])
            )
        )
        await session.execute(
            delete(InstrumentFunction).where(
                InstrumentFunction.instrument_function_id == function_id
            )
        )
        await session.execute(
            delete(SampleBatch).where(SampleBatch.sample_batch_id == batch_id)
        )
        compound_ids = select(
            TargetCompoundInTargetCollection.target_compound_id
        ).where(TargetCompoundInTargetCollection.target_collection_id == collection_id)
        ion_ids = select(TargetIon.target_ion_id).where(
            TargetIon.target_compound_id.in_(compound_ids)
        )
        await session.execute(
            delete(TargetIsotope).where(TargetIsotope.target_ion_id.in_(ion_ids))
        )
        await session.execute(
            delete(TargetIon).where(TargetIon.target_ion_id.in_(ion_ids))
        )
        ids = (await session.execute(compound_ids)).scalars().all()
        await session.execute(
            delete(TargetCompoundInTargetCollection).where(
                TargetCompoundInTargetCollection.target_collection_id == collection_id
            )
        )
        await session.execute(
            delete(TargetCompound).where(TargetCompound.target_compound_id.in_(ids))
        )
        await session.execute(
            delete(IonizationMode).where(
                IonizationMode.ionization_mode_id.in_([mode_id, other_mode_id])
            )
        )
        await session.execute(
            delete(TargetCollection).where(
                TargetCollection.target_collection_id == collection_id
            )
        )
        await session.execute(delete(Dataset).where(Dataset.dataset_id == dataset_id))
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == workspace_id)
        )
        for row in added:
            await session.delete(row)
        await session.commit()


def _config(instrument: str, **update) -> script.Config:
    values = {
        "instrument": instrument,
        "first_day": date(2026, 10, 12),
        "last_day": date(2026, 10, 18),
        "per_day": 0,
        "mode": None,
        "sets": {},
        "models": (0,),
        "band_edges": audit.DEFAULT_BAND_EDGES,
        "families": None,
        "series": audit.DEFAULT_CLUSTER_SERIES,
        "family_snr": audit.DEFAULT_FAMILY_SNR,
        "family_window_ppm": audit.DEFAULT_FAMILY_WINDOW_PPM,
        "family_window_spacing": audit.DEFAULT_FAMILY_WINDOW_SPACING,
        "family_peaked_iqr": audit.DEFAULT_FAMILY_PEAKED_IQR,
        "family_min_peaks": audit.DEFAULT_FAMILY_MIN_PEAKS,
        "family_dbe_max": audit.DEFAULT_FAMILY_DBE_MAX,
        "as_json": False,
    }
    values.update(update)
    return script.Config(**values)


@pytest.mark.asyncio
async def test_a_run_reads_the_instrument_tof_files_in_the_range(site):
    """Both ends of the range included, one row per file, with the mode its
    items name: not the files before or after, nor an Orbitrap file of the
    same instrument name, nor another instrument's."""
    rows = await script.select_files(_config(site["instrument"]))

    files = site["files"]
    assert [row.sample_file_id for row in rows] == [
        files["first"],
        files["no mode"],
        files["second"],
        files["other mode"],
        files["last"],
    ]
    assert [row.ionization_mode_id for row in rows] == [
        site["mode_id"],
        None,
        site["mode_id"],
        site["other_mode_id"],
        site["mode_id"],
    ]
    assert [row.mz_calibration for row in rows] == [
        None,
        None,
        SECOND_RECORD,
        None,
        None,
    ]
    assert [row.instrument_function_id for row in rows] == [
        None,
        None,
        None,
        None,
        site["function_id"],
    ]


@pytest.mark.asyncio
async def test_a_mode_is_audited_with_its_collection_and_the_named_sets(
    site, filestore
):
    from mascope_backend.db import async_session

    async with async_session() as session:
        mode = await session.get(IonizationMode, site["mode_id"])
        other = await session.get(IonizationMode, site["other_mode_id"])
    filename = support.write_file(filestore, support.calibrant_peaks())
    config = _config(
        site["instrument"],
        sets={
            "bromide": ["Br"],
            "by name": {"collection": f"audit calibrants {site['collection_id']}"},
            "missing": {"collection": "no such collection"},
            "unionised": ["C3H9N+"],
        },
    )

    prepared = await script.prepare_mode(mode, config, filename)

    assert set(prepared.sets) == {"collection", "bromide", "by name"}
    main = prepared.sets["collection"]
    main = main[main.relative_abundance >= 0.15]
    assert sorted(label.split()[0] for label in main.ion_label) == [
        "H2N3O9-",
        "HN2O6-",
        "NO3-",
    ]
    # As the node resolves a collection, with the ion of each line, which a
    # TOF fit's record names; and a named set's lines name theirs as well
    assert sorted(main.target_ion_formula) == ["H2N3O9-", "HN2O6-", "NO3-"]
    assert set(prepared.sets["bromide"].target_ion_formula) == {"Br-"}
    assert (
        prepared.sets["by name"].mz.tolist() == prepared.sets["collection"].mz.tolist()
    )
    assert any("missing" in note for note in prepared.notes)
    assert any("unionised" in note for note in prepared.notes)
    # [M]-. adds no adduct, so it has a family: the bare CHO radical anions
    assert [family.mechanism for family in prepared.families] == ["[M]-."]
    assert not prepared.series.empty

    without = await script.prepare_mode(other, _config(site["instrument"]), filename)
    assert without.sets == {}
    assert "no calibration collection" in without.notes[0]


@pytest.mark.asyncio
async def test_a_mode_is_audited_with_the_exponent_of_the_files_instrument(
    site, filestore, async_session_factory
):
    """The node's own fits hold it, as the calibration of a sample does, and
    the report says so. On an instrument without one neither is there."""
    from mascope_backend.db import async_session

    filename = support.write_file(filestore, support.calibrant_peaks())
    row = Instrument(
        instrument_id=gen_test_id(),
        name=filename.split("_")[0],
        instrument_type="tof",
        tof_fixed_p3=0.50003,
    )
    async with async_session() as session:
        mode = await session.get(IonizationMode, site["mode_id"])
    config = _config(site["instrument"])

    without = await script.prepare_mode(mode, config, filename)
    async with async_session_factory() as session:
        session.add(row)
        await session.commit()
    try:
        fixed = await script.prepare_mode(mode, config, filename)
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(Instrument).where(Instrument.instrument_id == row.instrument_id)
            )
            await session.commit()

    assert fixed.params.fixed_p3 == 0.50003
    assert without.params.fixed_p3 is None
    (note,) = set(fixed.notes) - set(without.notes)
    assert not any("exponent" in said for said in without.notes)
    assert note.startswith("The instrument's exponent is fixed at p3 = 0.50003")


@pytest.mark.asyncio
async def test_named_families_replace_the_mode_mechanisms(site, filestore):
    from mascope_backend.db import async_session

    async with async_session() as session:
        mode = await session.get(IonizationMode, site["mode_id"])
    filename = support.write_file(filestore, support.calibrant_peaks())
    config = _config(
        site["instrument"], families=("[M+NO3]-", "[M+H]+", "[2M-H]-", "[M-Cl]-")
    )

    prepared = await script.prepare_mode(mode, config, filename)

    # The positive one is of the other polarity; the dimer's ions are a family
    # of their own; a CHO neutral has no chlorine to lose, so no family.
    assert [family.mechanism for family in prepared.families] == [
        "[M+NO3]-",
        "[2M-H]-",
    ]
    assert any("[M-Cl]-" in note for note in prepared.notes)


# --- One file ---


#: The database record of a fit applied to the file before fits carried
#: their ``quality``: the stored axis, 6 ppm low, which ``.props`` holds bare
#: (``support.STORED_FIT``), in the shape of the converter's own record.
FITTED = {**support.STORED_FIT, "verified": True}
#: The database record of a file the node has not fitted: the converter's.
CONVERTER = {**support.STORED_FIT, "status": "unfitted"}


def _mode_audit(sets=None, families=None, series=None) -> script.ModeAudit:
    mode = IonizationMode(
        ionization_mode_id="m1",
        ionization_mode_name="Nitrate",
        ionization_mode_polarity="-",
        ionization_mechanism_ids=["radical-"],
        calibration_collection_id="collection",
    )
    return script.ModeAudit(
        mode=mode,
        params=support.params(),
        sets=sets if sets is not None else {"collection": support.isotopes()},
        families=families or [],
        series=series if series is not None else audit.series_isotopes({}, "-"),
    )


async def _node_record(filestore, peaks, tolerance=15.0) -> dict:
    """The record the node stores for these peaks: its fit, and the quality
    block that says what it was fitted with."""
    support.write_file(filestore, peaks)
    refit = await audit.refit(
        audit.read_stored_peaks(support.FILENAME),
        support.params(mz_error_tolerance=tolerance),
        support.isotopes(),
        support.resolution,
    )
    return {
        **refit.fit,
        "quality": {
            "n_points": len(refit.retained),
            "mz_error_tolerance": tolerance,
            "refine_window": 100.0,
        },
        "status": "ok",
    }


async def _audit(
    filestore, peaks, record, mode_audit=None, config=None, database=FITTED
):
    """Audit a file whose ``.props`` holds ``record`` and whose database
    record is ``database``."""
    filename = support.write_file(filestore, peaks, record=record)
    row = script.FileRow(
        "sf1",
        filename,
        datetime(2026, 10, 20, 12, tzinfo=UTC),
        "m1",
        database,
        instrument_function_id="if1",
    )
    with patch.object(
        script,
        "read_instrument_functions",
        AsyncMock(return_value=({}, support.resolution)),
    ):
        return await script.audit_file(
            row, mode_audit or _mode_audit(), config or _config("AuditTof")
        )


@pytest.mark.asyncio
async def test_a_node_fit_is_reproduced_with_the_record_own_tolerance(filestore):
    """The node retries a fit at twice the tolerance; reproducing such a fit
    needs that tolerance, which the record keeps."""
    peaks = support.calibrant_peaks(off={125: 20.0})
    record = await _node_record(filestore, peaks, tolerance=30.0)
    assert record["quality"]["n_points"] == 5

    file = await _audit(filestore, peaks, record)

    assert file.reproduction["reproduced"]
    assert file.reproduction["difference_ppm"] <= script.REPRODUCED_PPM
    # The audit's own refit is at the node's first tolerance, which drops it
    assert len(file.retained["collection/mode0"]) == 4


@pytest.mark.asyncio
async def test_a_node_fit_is_reproduced_with_the_record_own_refine_window(filestore):
    """A stronger peak 50 ppm from a calibrant takes the match in a 100 ppm
    window, and the fit then drops it; in a 30 ppm window the calibrant's own
    peak is matched and kept."""
    # The calibrant's own peak 3 ppm off, so a fit with it and one without
    # it are told apart
    peaks = support.calibrant_peaks(off={125: 3.0})
    peaks.append({"mz": 124.984 * (1 + 50e-6), "area": 1000.0})
    support.write_file(filestore, peaks)
    narrow = await audit.refit(
        audit.read_stored_peaks(support.FILENAME),
        support.params(refine_window=30),
        support.isotopes(),
        support.resolution,
    )
    record = {
        **narrow.fit,
        "quality": {
            "n_points": len(narrow.retained),
            "mz_error_tolerance": 15.0,
            "refine_window": 30.0,
        },
    }
    assert record["quality"]["n_points"] == 5

    file = await _audit(filestore, peaks, record)

    assert file.reproduction["reproduced"]
    # The audit's own refit searches for the axis the calibrants agree on,
    # where the stronger peak is no candidate, and keeps the calibrant's own
    assert len(file.retained["collection/mode0"]) == 5


@pytest.mark.parametrize("held", [0.49997, None])
@pytest.mark.parametrize("now", [0.49997, 0.50003, None])
@pytest.mark.asyncio
async def test_a_record_is_reproduced_with_the_exponent_its_own_fit_held(
    filestore, held, now
):
    """Not with the one the instrument has now: a value set, changed or
    cleared since the fit leaves the record as its node made it."""
    peaks = support.bent_peaks(SEVEN, support.bent_axis(0.49997))
    support.write_file(filestore, peaks)
    made = await audit.refit(
        audit.read_stored_peaks(support.FILENAME),
        support.params(fixed_p3=held),
        support.isotopes(SEVEN),
        support.resolution,
        model=None,
    )
    assert made.fit["mode"] == (0 if held is None else 2)
    model = {"mode": made.fit["mode"]}
    if held is not None:
        model["fixed_p3"] = held
    record = {
        **made.fit,
        "quality": {
            "n_points": len(made.retained),
            "node_version": TOF_CALIBRATION_NODE_VERSION,
            "model": model,
        },
        "status": "ok",
    }
    mode_audit = _mode_audit(sets={"collection": support.isotopes(SEVEN)})
    mode_audit.params = support.params(fixed_p3=now)

    file = await _audit(filestore, peaks, record, mode_audit)

    assert file.reproduction["reproduced"]
    assert file.reproduction["difference_ppm"] <= script.REPRODUCED_PPM


@pytest.mark.asyncio
async def test_a_record_is_reproduced_by_the_matching_its_node_did(filestore):
    """A stronger peak 50 ppm from a calibrant read 3 ppm off. Matched within
    the 100 ppm refine window, as up to node version 2, it takes the match
    and the fit drops it; the search of version 3 keeps the calibrant's own.
    The two fits differ, and each record is reproduced by its own node's
    matching, not by the other's."""
    peaks = support.calibrant_peaks(off={125: 3.0})
    peaks.append({"mz": 124.984 * (1 + 50e-6), "area": 1000.0})
    support.write_file(filestore, peaks)
    stored = audit.read_stored_peaks(support.FILENAME)
    records = {}
    for version, windowed in ((2, True), (3, False)):
        made = await audit.refit(
            stored,
            support.params(),
            support.isotopes(),
            support.resolution,
            model=None,
            windowed=windowed,
        )
        records[version] = {
            **made.fit,
            "quality": {
                "n_points": len(made.retained),
                "mz_error_tolerance": 15.0,
                "refine_window": 100.0,
                "node_version": version,
            },
        }
    assert [records[v]["quality"]["n_points"] for v in (2, 3)] == [4, 5]

    for version in (2, 3):
        file = await _audit(filestore, peaks, records[version])
        assert file.reproduction["reproduced"], version
        # Said to be the other node's, it is not
        other = {
            **records[version],
            "quality": {**records[version]["quality"], "node_version": 5 - version},
        }
        file = await _audit(filestore, peaks, other)
        assert not file.reproduction["reproduced"], version


@pytest.mark.asyncio
async def test_a_version_3_record_is_reproduced_by_version_3_s_search(filestore):
    """MAS-1810's bromide file: node version 3 took Br- and faint peaks of
    Br2- and Br3-; version 4, weighing each candidate against its ion's other
    lines, takes Br- and BrH2O-. The two fits differ, and each record is
    reproduced by its own node's search, not by the other's."""
    peaks = support.bromide_peaks(support.FADED_BROMIDE)
    support.write_file(filestore, peaks)
    stored = audit.read_stored_peaks(support.FILENAME)
    isotopes = support.isotopes(support.BROMIDE)
    records = {}
    for version in (3, 4):
        made = await audit.refit(
            stored,
            support.params(),
            isotopes,
            support.resolution,
            model=None,
            mark_contradicted=version == 4,
            gain_rule=version == 3,
        )
        records[version] = {
            **made.fit,
            "quality": {
                "n_points": len(made.retained),
                "mz_error_tolerance": 15.0,
                "refine_window": 100.0,
                "node_version": version,
            },
        }
    assert records[3]["par"] != records[4]["par"]
    mode_audit = _mode_audit(sets={"collection": isotopes})
    config = _config("AuditTof", models=(None,))

    for version in (3, 4):
        file = await _audit(filestore, peaks, records[version], mode_audit, config)
        assert file.reproduction["reproduced"], version
        # Said to be the other node's, it is not
        other = {
            **records[version],
            "quality": {**records[version]["quality"], "node_version": 7 - version},
        }
        file = await _audit(filestore, peaks, other, mode_audit, config)
        assert not file.reproduction["reproduced"], version


@pytest.mark.asyncio
async def test_a_record_the_node_writes_now_is_reproduced(filestore):
    """The node's own fit of MAS-1810's bromide file, recorded with the
    version it stamps: the audit reproduces it by that version's search."""
    peaks = support.bromide_peaks(support.FADED_BROMIDE)
    filename = support.write_file(filestore, peaks)
    isotopes = support.isotopes(support.BROMIDE)
    handler = TofCalibrationHandler(filename, support.params())
    with (
        patch.object(
            TofCalibrationHandler,
            "_resolve_calibration_isotopes",
            AsyncMock(return_value=isotopes.drop(columns="ion_label")),
        ),
        patch.object(
            calibration_mz_fit,
            "read_instrument_functions",
            AsyncMock(return_value=({}, support.resolution)),
        ),
    ):
        await handler.fit()
    record = {
        **handler.fit_result,
        "quality": {
            "n_points": len(handler.fitted_on["points"]),
            "mz_error_tolerance": 15.0,
            "refine_window": 100.0,
            "node_version": handler.fitted_on["node_version"],
        },
    }

    file = await _audit(
        filestore,
        peaks,
        record,
        _mode_audit(sets={"collection": isotopes}),
        _config("AuditTof", models=(None,)),
    )

    assert file.reproduction["reproduced"]


@pytest.mark.asyncio
async def test_a_record_the_set_cannot_have_made_is_said_so(filestore):
    """A record kept more points than the collection now offers: it was
    edited after the file was fitted."""
    peaks = support.calibrant_peaks(support.CALIBRANTS + support.MORE_CALIBRANTS)
    record = {
        **support.TRUE_FIT,
        "quality": {"n_points": 7, "mz_error_tolerance": 15.0},
    }
    record["par"] = [record["par"][0] * (1 + 1e-6), record["par"][1]]

    file = await _audit(filestore, peaks, record)

    assert not file.reproduction["reproduced"]
    assert "edited after the file was fitted" in file.reproduction["reason"]


@pytest.mark.asyncio
async def test_a_record_with_no_settings_is_reproduced_at_the_defaults(filestore):
    """``fit_quality`` writes None for a setting it was not given: the
    record is then fitted with the mode's own."""
    peaks = support.calibrant_peaks()
    record = await _node_record(filestore, peaks)
    record["quality"].update(mz_error_tolerance=None, refine_window=None)

    file = await _audit(filestore, peaks, record)

    assert file.reproduction["reproduced"]


async def _counted_refits(filestore, peaks, record, mode_audit=None, config=None):
    calls = []
    real = audit.refit

    async def counted(*args, **kwargs):
        calls.append(
            (
                args[1],
                kwargs.get("windowed", False),
                kwargs.get("mark_contradicted", True),
                kwargs.get("gain_rule", False),
            )
        )
        return await real(*args, **kwargs)

    with patch.object(audit, "refit", counted):
        file = await _audit(filestore, peaks, record, mode_audit, config)
    return file, calls


@pytest.mark.asyncio
async def test_a_record_fitted_with_the_mode_settings_is_not_refitted_twice(
    filestore,
):
    """A record of the current node fitted with the mode's settings is
    reproduced by the audit's own refit. One of a node that matched within
    the refine window, searched without weighing a candidate against its
    ion's other lines, or chose its model by the gain rule, is refitted that
    way, whatever its settings."""
    peaks = support.calibrant_peaks()
    record = await _node_record(filestore, peaks)
    record["quality"]["node_version"] = TOF_CALIBRATION_NODE_VERSION
    # The node's own fit, which a record since version 2 is reproduced in
    config = _config("AuditTof", models=(None,))

    file, calls = await _counted_refits(filestore, peaks, record, config=config)

    assert file.reproduction["reproduced"]
    assert len(calls) == 1

    record["quality"]["refine_window"] = 30.0
    file, calls = await _counted_refits(filestore, peaks, record, config=config)
    assert [(call.refine_window, *how) for call, *how in calls] == [
        (100, False, True, False),
        (30, False, True, False),
    ]

    for version, windowed in ((3, False), (2, True)):
        record["quality"].update(refine_window=100.0, node_version=version)
        file, calls = await _counted_refits(filestore, peaks, record, config=config)
        assert file.reproduction["reproduced"], version
        assert [(call.refine_window, *how) for call, *how in calls] == [
            (100, False, True, False),
            (100, windowed, False, True),
        ], version


#: Seven lines of six ions on a bent axis, which node versions 2 and 3
#: fitted in mode 2 and version 4 fits in mode 0.
SEVEN = support.CALIBRANTS + support.MORE_CALIBRANTS


async def _bent_record(
    filestore, model, node_version, gain_rule=False
) -> tuple[list, dict]:
    """Peaks on a bent axis, and the record a node fitting ``model`` stores,
    choosing it by the gain rule where asked."""
    peaks = support.bent_peaks(SEVEN, support.bent_axis(0.49997))
    support.write_file(filestore, peaks)
    refit = await audit.refit(
        audit.read_stored_peaks(support.FILENAME),
        support.params(),
        support.isotopes(SEVEN),
        support.resolution,
        model=model,
        gain_rule=gain_rule,
    )
    quality = {"n_points": len(refit.retained), "refine_window": 100.0}
    if node_version is not None:
        quality["node_version"] = node_version
    return peaks, {**refit.fit, "quality": quality, "status": "ok"}


@pytest.mark.parametrize(
    "model, node_version, gain_rule",
    [
        pytest.param(None, 2, True, id="version 2's choice, mode 2"),
        pytest.param(0, 1, False, id="mode 0 alone, version 1"),
        pytest.param(0, None, False, id="mode 0 alone, before the version"),
    ],
)
@pytest.mark.asyncio
async def test_a_record_is_reproduced_in_the_model_its_node_fitted(
    filestore, model, node_version, gain_rule
):
    """Node version 2 chose between mode 0 and mode 2, one before fitted
    mode 0 alone: the same bent file was fitted in mode 2 by the one and in
    mode 0 by the other, and each record is reproduced as made, and matched
    as made: within the refine window, as every node up to version 2
    matched."""
    peaks, record = await _bent_record(filestore, model, node_version, gain_rule)
    assert record["mode"] == (2 if model is None else 0)
    mode_audit = _mode_audit(sets={"collection": support.isotopes(SEVEN)})
    models = []
    real = audit.refit

    async def counted(*args, **kwargs):
        models.append(
            (
                kwargs.get("model", 0),
                kwargs.get("windowed", False),
                kwargs.get("gain_rule", False),
            )
        )
        return await real(*args, **kwargs)

    with patch.object(audit, "refit", counted):
        file = await _audit(filestore, peaks, record, mode_audit)

    assert file.reproduction["reproduced"]
    assert file.reproduction["difference_ppm"] <= script.REPRODUCED_PPM
    # The collection's refit in mode 0, then the reproduction's own, in the
    # record's model, chosen and matched within the window as its node did
    assert models == [(0, False, False), (model, True, gain_rule)]


@pytest.mark.asyncio
async def test_a_mode_0_record_of_a_choosing_node_is_not_mode_2s(filestore):
    """A mode-0 fit of the bent file, said to be version 2's: that node's
    choice there was mode 2, which lands elsewhere."""
    peaks, record = await _bent_record(filestore, 0, 2)
    mode_audit = _mode_audit(sets={"collection": support.isotopes(SEVEN)})

    file = await _audit(filestore, peaks, record, mode_audit)

    assert not file.reproduction["reproduced"]


async def _counted_models(filestore, peaks, record):
    """Audit the bent file under the models ``0`` and ``node``, each refit's
    model and gain rule counted."""
    mode_audit = _mode_audit(sets={"collection": support.isotopes(SEVEN)})
    calls = []
    real = audit.refit

    async def counted(*args, **kwargs):
        calls.append((kwargs.get("model", 0), kwargs.get("gain_rule", False)))
        return await real(*args, **kwargs)

    with patch.object(audit, "refit", counted):
        file = await _audit(
            filestore, peaks, record, mode_audit, _config("AuditTof", models=(0, None))
        )
    return file, calls


@pytest.mark.asyncio
async def test_a_node_record_is_reproduced_by_the_refit_already_made(filestore):
    """Asked for the node's own fit, the audit reproduces a record of this
    node by that refit instead of fitting the file again: mode 0, on the
    bent file too."""
    peaks, record = await _bent_record(filestore, None, TOF_CALIBRATION_NODE_VERSION)
    assert record["mode"] == 0

    file, calls = await _counted_models(filestore, peaks, record)

    assert file.reproduction["reproduced"]
    assert calls == [(0, False), (None, False)]
    assert file.fits["collection/node"] == file.fits["collection/mode0"]
    assert file.fits["collection/node"]["mode"] == 0


@pytest.mark.asyncio
async def test_a_version_3_curve_is_reproduced_as_it_was_made(filestore):
    """A version-3 node fitted the bent file in mode 2, by the gain rule:
    the audit reproduces that record by the same rule, though the node's own
    fit in its report is mode 0. Said to be this node's, the same record is
    not reproduced."""
    peaks, record = await _bent_record(filestore, None, 3, gain_rule=True)
    assert record["mode"] == 2

    file, calls = await _counted_models(filestore, peaks, record)

    assert file.reproduction["reproduced"]
    assert file.reproduction["difference_ppm"] <= script.REPRODUCED_PPM
    assert calls == [(0, False), (None, False), (None, True)]
    assert file.fits["collection/node"]["mode"] == 0

    record["quality"]["node_version"] = TOF_CALIBRATION_NODE_VERSION
    file, calls = await _counted_models(filestore, peaks, record)
    assert not file.reproduction["reproduced"]
    assert calls == [(0, False), (None, False)]


@pytest.mark.asyncio
async def test_a_refit_that_raises_fails_alone(filestore):
    """A least-squares failure under one set costs that fit, not the file's
    other fits or its reproduction."""
    peaks = support.calibrant_peaks()
    record = await _node_record(filestore, peaks)
    nitrate = support.isotopes(["NO3", "HN2O6", "H2N3O9"])
    mode_audit = _mode_audit(
        sets={"collection": support.isotopes(), "nitrate": nitrate}
    )
    real = audit.refit

    async def failing(stored, params, isotopes, *args, **kwargs):
        if isotopes is nitrate:
            raise ValueError("least_squares did not converge")
        return await real(stored, params, isotopes, *args, **kwargs)

    with patch.object(audit, "refit", failing):
        file = await _audit(filestore, peaks, record, mode_audit)

    assert file.fits["nitrate/mode0"] is None
    assert file.warnings["nitrate/mode0"] == "the refit raised ValueError"
    assert file.fits["collection/mode0"] is not None
    assert file.reproduction["reproduced"]

    summary = _summary(mode_audit, ["stored", "collection/mode0", "nitrate/mode0"])
    script.summarise_file(summary, file, mode_audit, _config("AuditTof"))
    fits = script.summary_dict(summary)["fits"]
    assert fits["nitrate/mode0"]["failed"] == {"the refit raised ValueError": 1}
    assert fits["collection/mode0"]["fitted"] == 1


@pytest.mark.asyncio
async def test_a_reproduction_that_raises_says_so(filestore):
    peaks = support.calibrant_peaks()
    record = await _node_record(filestore, peaks)
    record["quality"]["refine_window"] = 30.0
    real = audit.refit

    async def failing(stored, params, *args, **kwargs):
        if params.refine_window == 30:
            raise ValueError("least_squares did not converge")
        return await real(stored, params, *args, **kwargs)

    with patch.object(audit, "refit", failing):
        file = await _audit(filestore, peaks, record)

    assert file.fits["collection/mode0"] is not None
    assert not file.reproduction["reproduced"]
    assert file.reproduction["reason"] == "no refit: the refit raised ValueError"


@pytest.mark.parametrize(
    "record",
    [
        support.STORED_FIT,
        {**support.STORED_FIT, "verified": True},
        {**support.STORED_FIT, "quality": {"n_points": 5}, "status": "unfitted"},
        {"mode": 5, "par": [1.0, 2.0, 0.5], "quality": {"n_points": 5}},
    ],
    ids=["converter", "legacy fit", "unfitted", "a model the node does not fit"],
)
@pytest.mark.asyncio
async def test_only_a_node_fit_is_reproduced(filestore, record):
    file = await _audit(filestore, support.calibrant_peaks(), record)
    assert file.reproduction is None


@pytest.mark.asyncio
async def test_a_file_is_measured_under_every_fit(filestore):
    peaks = support.calibrant_peaks()
    peaks.append({"mz": 96.9601, "area": 50.0})
    # Strong, but of the other polarity; and of the polarity, but weak
    peaks.append({"mz": 150.0, "snr": 100.0, "polarity": "+"})
    peaks.append({"mz": 151.0, "snr": 5.0})
    mode_audit = _mode_audit(
        sets={
            "collection": support.isotopes(),
            "nitrate": support.isotopes(["NO3", "HN2O6", "H2N3O9"]),
        },
        series=audit.series_isotopes(
            {"sulfate": {"core": "HSO4", "unit": "H2SO4", "n": 0, "charge": "-"}}, "-"
        ),
    )

    file = await _audit(filestore, peaks, support.STORED_FIT, mode_audit)

    assert set(file.fits) == {"stored", "collection/mode0", "nitrate/mode0"}
    assert file.fits["stored"] == support.STORED_FIT
    assert not file.unfitted
    assert len(file.retained["collection/mode0"]) == 5
    assert len(file.retained["nitrate/mode0"]) == 3
    assert len(file.matched["nitrate"]) == 3
    assert set(file.set_readings) == {"collection", "nitrate"}
    assert set(file.set_readings["nitrate"]) == file.matched["nitrate"]
    assert any(label.startswith("HO4S-") for label in file.readings)
    # The calibrants and the series member, not the two others
    assert file.strong_tofs.size == len(peaks) - 2


@pytest.mark.parametrize(
    "database",
    [
        support.STORED_FIT,
        CONVERTER,
        {
            **support.STORED_FIT,
            "status": "failed",
            "verified": False,
            "error": "too few calibrants",
        },
    ],
    ids=["bare", "stamped", "failed fit"],
)
@pytest.mark.asyncio
async def test_a_converter_record_is_no_stored_fit(filestore, database):
    """The converter's record counts samples from the start of the raw
    file's axis, not the stored TOF index: read there it puts every peak far
    off, so it is counted as unfitted and not scored as the stored fit. The
    database record says which it is: registered as the converter's, bare
    from before that stamp, or a failed fit's marker over it."""
    mechanism = IonizationMechanism(
        ionization_mechanism_id="nitrate",
        ionization_mechanism="[M+NO3]-",
        ionization_mechanism_polarity="-",
    )
    family = audit.family_of(mechanism, audit.cho_neutral_masses(3))
    (shift,) = audit.mechanism_shifts(mechanism)
    member = audit.composition_mass(audit.parse_composition("C10H16O6")) + shift
    mode_audit = _mode_audit(families=[family])
    file = await _audit(
        filestore,
        support.calibrant_peaks() + [{"mz": member}],
        support.STORED_FIT,
        mode_audit,
        database=database,
    )

    assert file.unfitted
    assert "stored" not in file.fits
    assert file.fits["collection/mode0"] is not None
    assert file.strong_tofs.size

    summary = _summary(mode_audit, ["stored", "collection/mode0"])
    script.summarise_file(summary, file, mode_audit, _config("AuditTof"))
    report = script.summary_dict(summary)

    assert report["unfitted"] == 1
    stored = report["fits"]["stored"]
    assert (stored["fitted"], stored["failed"]) == (0, {})
    assert (stored["ions"], stored["bands"]) == ([], [])
    assert report["fits"]["collection/mode0"]["fitted"] == 1


@pytest.mark.parametrize(
    "database",
    [
        FITTED,
        {**support.STORED_FIT, "status": "ok", "verified": True, "quality": {}},
        {**support.STORED_FIT, "status": "poor", "verified": False, "quality": {}},
        None,
    ],
    ids=["legacy fit", "fit", "fit below the bar", "no database record"],
)
@pytest.mark.asyncio
async def test_an_applied_fit_bare_in_props_is_the_stored_fit(filestore, database):
    """``.props`` holds an applied fit without the stamps the database record
    has, an older one in the converter's very shape: it is still the stored
    fit, not the converter's."""
    file = await _audit(
        filestore, support.calibrant_peaks(), support.STORED_FIT, database=database
    )

    assert not file.unfitted
    assert file.fits["stored"] == support.STORED_FIT


def test_the_report_says_how_many_records_were_the_converter(no_env):
    summary = _summary(_mode_audit(), ["stored"])
    lines = []
    with patch.object(script.runtime.logger, "info", lines.append):
        script.log_summary(script.summary_dict(summary), _config("AuditTof"))
        assert not any("unfitted" in line for line in lines)
        summary.unfitted = 2
        script.log_summary(script.summary_dict(summary), _config("AuditTof"))

    assert any(
        "2 file(s) carry the converter's own calibration (unfitted)" in line
        for line in lines
    )


# --- Adding up ---


def _summary(
    mode_audit,
    names,
    edges=audit.DEFAULT_BAND_EDGES,
    peaked_iqr=audit.DEFAULT_FAMILY_PEAKED_IQR,
    min_peaks=audit.DEFAULT_FAMILY_MIN_PEAKS,
):
    return script.ModeSummary(
        mode_name="Nitrate",
        polarity="-",
        fit_names=names,
        band_labels=audit.band_labels(edges),
        notes=[],
        family_peaked_iqr=peaked_iqr,
        family_min_peaks=min_peaks,
    )


@pytest.mark.asyncio
async def test_an_ion_a_fit_did_not_use_is_held_out(filestore):
    """The bromide lines are in the collection, not in the nitrate set: under
    the nitrate fit their errors are held out, under the collection's used."""
    mode_audit = _mode_audit(
        sets={
            "collection": support.isotopes(),
            "nitrate": support.isotopes(["NO3", "HN2O6", "H2N3O9"]),
        }
    )
    names = ["stored", "collection/mode0", "nitrate/mode0"]
    config = _config("AuditTof")
    file = await _audit(
        filestore, support.calibrant_peaks(), support.STORED_FIT, mode_audit
    )
    summary = _summary(mode_audit, names)

    script.summarise_file(summary, file, mode_audit, config)
    report = script.summary_dict(summary)

    def ion(fit, prefix):
        return next(
            i for i in report["fits"][fit]["ions"] if i["ion"].startswith(prefix)
        )

    bromide = ion("nitrate/mode0", "Br- 78")
    assert bromide["used"] is None
    assert bromide["held_out"]["n"] == 1
    assert bromide["calibrant"] is False
    assert ion("collection/mode0", "Br- 78")["used"]["n"] == 1
    assert ion("collection/mode0", "Br- 78")["presence"] == 1.0
    assert ion("collection/mode0", "Br- 78")["kept"] == 1.0
    # The record keeps no list of its points: everything is held out
    assert ion("stored", "NO3-")["used"] is None
    assert ion("stored", "NO3-")["held_out"]["median"] == pytest.approx(-6.0, abs=0.01)
    # On the true axis the refits read every line right
    assert abs(ion("nitrate/mode0", "Br- 78")["held_out"]["median"]) < 1e-3

    bands = {band["band"]: band for band in report["fits"]["nitrate/mode0"]["bands"]}
    assert bands["40-100"]["used"]["n"] == 1  # NO3-
    assert bands["40-100"]["held_out"]["n"] == 2  # both bromide lines
    assert bands["150-200"]["used"]["n"] == 1  # NO3-.(HNO3)2


def test_a_fit_is_scored_at_the_peaks_its_own_set_matched():
    """Two sets can match one label to different peaks: each set's fits are
    read at its own, and the record at the first set's."""
    label, mz = "L", 200.0
    first = support.tof_of(mz)
    other = support.tof_of(mz * (1 + 5e-6))
    file = script.FileAudit(
        row=script.FileRow("sf1", "f", datetime(2026, 10, 20, tzinfo=UTC), "m1"),
        fits={
            "stored": support.TRUE_FIT,
            "a/mode0": support.TRUE_FIT,
            "b/mode0": support.TRUE_FIT,
        },
        warnings={},
        retained={"a/mode0": frozenset({label}), "b/mode0": frozenset({label})},
        matched={"a": frozenset({label}), "b": frozenset({label})},
        readings={label: (mz, first)},
        set_readings={"a": {label: (mz, first)}, "b": {label: (mz, other)}},
        strong_tofs=np.array([]),
        estimated=0,
        reproduction=None,
    )
    mode_audit = _mode_audit(sets={})
    summary = _summary(mode_audit, ["stored", "a/mode0", "b/mode0"])

    script.summarise_file(summary, file, mode_audit, _config("AuditTof"))

    def used(name, bucket):
        return summary.ion_errors[(name, label)][bucket]

    assert used("a/mode0", "used") == [pytest.approx(0.0, abs=1e-6)]
    assert used("b/mode0", "used") == [pytest.approx(5.0, abs=0.01)]
    assert used("stored", "held_out") == [pytest.approx(0.0, abs=1e-6)]


@pytest.mark.asyncio
async def test_the_record_is_read_at_the_collection_peaks(filestore):
    """Where the sets matched a label to different peaks, the record and
    every other set's fits read it at the first set's, the collection's: the
    set the node fitted the record under."""
    nitrate = support.isotopes(["NO3", "HN2O6", "H2N3O9"])
    mode_audit = _mode_audit(
        sets={"collection": support.isotopes(), "nitrate": nitrate}
    )
    real = audit.refit

    async def shifted(stored, params, isotopes, *args, **kwargs):
        result = await real(stored, params, isotopes, *args, **kwargs)
        if isotopes is nitrate:
            result.readings = result.readings.assign(
                sample_peak_tof=result.readings.sample_peak_tof + 1.0
            )
        return result

    with patch.object(audit, "refit", shifted):
        file = await _audit(
            filestore, support.calibrant_peaks(), support.STORED_FIT, mode_audit
        )

    label = next(label for label in file.matched["nitrate"])
    assert file.readings[label] == file.set_readings["collection"][label]
    assert file.set_readings["nitrate"][label] != file.readings[label]


@pytest.mark.asyncio
async def test_a_set_name_may_hold_a_slash(filestore):
    mode_audit = _mode_audit(
        sets={"nitrate/v2": support.isotopes(["NO3", "HN2O6", "H2N3O9"])}
    )
    file = await _audit(
        filestore, support.calibrant_peaks(), support.STORED_FIT, mode_audit
    )
    summary = _summary(mode_audit, ["stored", "nitrate/v2/mode0"])

    script.summarise_file(summary, file, mode_audit, _config("AuditTof"))
    ions = script.summary_dict(summary)["fits"]["nitrate/v2/mode0"]["ions"]

    nitrate = next(ion for ion in ions if ion["ion"].startswith("NO3-"))
    assert nitrate["calibrant"] is True
    assert nitrate["presence"] == 1.0


@pytest.mark.asyncio
async def test_a_calibrant_reports_what_sits_beside_it(filestore):
    """A peak five times NO3-'s, its 13C line 2 mDa below NO3-: the report
    carries the nearest peak and the 13C shift beside the presence, an upper
    bound, and says so; an ion of another set carries neither."""
    nitrate = float(
        support.isotopes(["NO3"]).sort_values("relative_abundance").mz.iloc[-1]
    )
    peaks = [
        *support.calibrant_peaks(),
        {"mz": nitrate - 1.003355 - 0.002, "area": 500.0},
    ]
    mode_audit = _mode_audit(
        sets={
            "collection": support.isotopes(),
            "nitrate": support.isotopes(["NO3", "HN2O6", "H2N3O9"]),
        }
    )
    names = ["stored", "collection/mode0", "nitrate/mode0"]
    config = _config("AuditTof")
    file = await _audit(filestore, peaks, support.STORED_FIT, mode_audit)
    summary = _summary(mode_audit, names)

    script.summarise_file(summary, file, mode_audit, config)
    report = script.summary_dict(summary)

    def ion(fit, prefix):
        return next(
            i for i in report["fits"][fit]["ions"] if i["ion"].startswith(prefix)
        )

    no3 = ion("collection/mode0", "NO3-")
    fwhm = nitrate / 30000.0
    assert no3["neighbour"]["ratio"] == pytest.approx(5.0)
    assert no3["neighbour"]["n"] == 1
    below = no3["c13_below"]
    assert below["ratio"] == pytest.approx(5.0)
    assert below["distance_fwhm"] == pytest.approx(0.002 / fwhm, rel=1e-2)
    assert below["shift_ppm"] < 0
    assert (below["n"], below["n_bound"]) == (1, 1)
    # The set that holds no bromide reads none beside it
    assert ion("nitrate/mode0", "Br- 78")["neighbour"] is None
    assert ion("nitrate/mode0", "Br- 78")["c13_below"] is None
    # The other set matched NO3- to the same peak, and reads it the same
    assert ion("nitrate/mode0", "NO3-")["c13_below"] == below

    lines = []
    with patch.object(script.runtime.logger, "info", lines.append):
        script.log_summary(report, config)
    # The collection's fit's line: the stored fit's has no set to read in
    line = next(
        line
        for line in lines
        if line.strip().startswith("NO3- 61") and " calibrant " in line
    )
    assert "13C below " in line and "shift up to -" in line
    assert "neighbour " in line and " x5" in line


def test_the_neighbour_readings_are_medians_over_the_files():
    values = {
        "neighbour_fwhm": [0.4, 0.6, np.nan],
        "neighbour_ratio": [0.2, 0.4, np.nan],
        "c13_fwhm": [0.1, 0.2, 0.3],
        "c13_ratio": [1.0, 2.0, 3.0],
        "c13_shift_ppm": [1.0, 2.0, 4.0],
        "c13_bound": [True, False, np.nan],
    }

    medians = script.neighbour_medians(values)

    assert medians["neighbour"] == {
        "distance_fwhm": pytest.approx(0.5),
        "ratio": pytest.approx(0.3),
        "n": 2,
    }
    assert medians["c13_below"] == {
        "distance_fwhm": pytest.approx(0.2),
        "ratio": pytest.approx(2.0),
        "shift_ppm": pytest.approx(2.0),
        "n": 3,
        "n_bound": 1,
    }
    assert script.neighbour_medians(None) == {"neighbour": None, "c13_below": None}


def test_a_line_without_readings_reports_none_beside_it():
    assert script._neighbours({"neighbour": None, "c13_below": None}) == ""
    exact = {
        "neighbour": {"distance_fwhm": 0.5, "ratio": 0.33, "n": 4},
        "c13_below": {
            "distance_fwhm": 0.15,
            "ratio": 5.0,
            "shift_ppm": 3.2,
            "n": 4,
            "n_bound": 0,
        },
    }
    assert script._neighbours(exact) == (
        " | neighbour 0.50 FWHM x0.33 | 13C below 0.15 FWHM, shift +3.2 ppm"
    )


@pytest.mark.asyncio
async def test_a_failed_refit_is_counted_with_its_reason(filestore):
    mode_audit = _mode_audit(sets={"collection": support.isotopes(["NO3"])})
    names = ["stored", "collection/mode0"]
    file = await _audit(
        filestore, support.calibrant_peaks(), support.STORED_FIT, mode_audit
    )
    summary = _summary(mode_audit, names)

    script.summarise_file(summary, file, mode_audit, _config("AuditTof"))
    report = script.summary_dict(summary)

    assert report["fits"]["collection/mode0"]["fitted"] == 0
    assert report["fits"]["collection/mode0"]["failed"] == {
        "Not enough calibration peaks": 1
    }
    assert report["fits"]["stored"]["fitted"] == 1


@pytest.mark.asyncio
async def test_family_offsets_are_read_per_band_under_each_fit(filestore):
    """Strong peaks on CHO members of a mechanism read 0 ppm on the true axis
    and the stored axis's 6 ppm low under the record."""
    mechanism = IonizationMechanism(
        ionization_mechanism_id="nitrate",
        ionization_mechanism="[M+NO3]-",
        ionization_mechanism_polarity="-",
    )
    family = audit.family_of(mechanism, audit.cho_neutral_masses(3))
    (shift,) = audit.mechanism_shifts(mechanism)
    members = [
        audit.composition_mass(audit.parse_composition(neutral)) + shift
        for neutral in ("C5H8O4", "C10H16O6", "C10H16O9")
    ]
    peaks = support.calibrant_peaks() + [{"mz": mz} for mz in members]
    mode_audit = _mode_audit(families=[family])
    names = ["stored", "collection/mode0"]
    file = await _audit(filestore, peaks, support.STORED_FIT, mode_audit)
    # A peak or two per band, each a reading here
    summary = _summary(mode_audit, names, min_peaks=1)

    script.summarise_file(summary, file, mode_audit, _config("AuditTof"))
    report = script.summary_dict(summary)

    def offsets(fit, band):
        bands = {b["band"]: b for b in report["fits"][fit]["bands"]}
        return bands[band]["families"]["[M+NO3]-"]

    assert offsets("collection/mode0", "150-200")["median"] == pytest.approx(
        0.0, abs=0.01
    )
    assert offsets("collection/mode0", "200-300")["n"] == 1
    assert offsets("collection/mode0", "300-500")["n"] == 1
    assert offsets("stored", "150-200")["median"] == pytest.approx(-6.0, abs=0.01)
    assert offsets("collection/mode0", "150-200")["window_ppm"] == 30.0
    assert offsets("collection/mode0", "150-200")["peaked"]


def _family_file_and_audit(spread_ppm, mz=800.0):
    """A nitrate family and, near ``mz``, one strong peak per offset."""
    mechanism = IonizationMechanism(
        ionization_mechanism_id="nitrate",
        ionization_mechanism="[M+NO3]-",
        ionization_mechanism_polarity="-",
    )
    family = audit.family_of(mechanism, audit.cho_neutral_masses(3))
    members = family.lattice[np.searchsorted(family.lattice, mz) :][::7]
    peaks = support.calibrant_peaks() + [
        {"mz": member * (1 + offset * 1e-6)}
        for member, offset in zip(members, spread_ppm)
    ]
    return peaks, _mode_audit(families=[family])


def _band_families(report, fit="collection/mode0", band="500+"):
    bands = {b["band"]: b for b in report["fits"][fit]["bands"]}
    return bands[band]["families"]


@pytest.mark.asyncio
async def test_a_family_offset_that_fills_its_window_is_no_reading(filestore):
    """Above 500 Th the window is half the spacing, 23 ppm at 800 Th: offsets
    spread over it are flat, and the report gives no median."""
    peaks, mode_audit = _family_file_and_audit(np.linspace(-20, 20, 11))
    file = await _audit(filestore, peaks, support.STORED_FIT, mode_audit)
    summary = _summary(mode_audit, ["collection/mode0"])

    script.summarise_file(summary, file, mode_audit, _config("AuditTof"))
    report = script.summary_dict(summary)
    nitrate = _band_families(report)["[M+NO3]-"]

    assert nitrate["n"] == 11
    assert nitrate["window_ppm"] == pytest.approx(23.0, abs=1.0)
    assert not nitrate["peaked"]
    # Peaked under a looser rule, which the summary takes from the config
    loose = _summary(mode_audit, ["collection/mode0"], peaked_iqr=1.0)
    script.summarise_file(loose, file, mode_audit, _config("AuditTof"))
    assert _band_families(script.summary_dict(loose))["[M+NO3]-"]["peaked"]


@pytest.mark.asyncio
async def test_a_family_offset_of_too_few_peaks_is_no_reading(filestore):
    """Three peaks within 1 ppm of each other at 800 Th have a small IQR by
    chance: below the minimum count the report gives no median."""
    peaks, mode_audit = _family_file_and_audit([-16.0, -15.0, -14.0])
    file = await _audit(filestore, peaks, support.STORED_FIT, mode_audit)

    def nitrate(summary):
        script.summarise_file(summary, file, mode_audit, _config("AuditTof"))
        return _band_families(script.summary_dict(summary))["[M+NO3]-"]

    few = nitrate(_summary(mode_audit, ["collection/mode0"]))
    assert few["n"] == 3
    assert few["iqr"] == pytest.approx(1.0, abs=0.1)
    assert few["min_peaks"] == audit.DEFAULT_FAMILY_MIN_PEAKS
    assert not few["peaked"]
    # A reading under a lower minimum, which the summary takes from the config
    enough = nitrate(_summary(mode_audit, ["collection/mode0"], min_peaks=3))
    assert enough["peaked"]
    assert enough["median"] == pytest.approx(-15.0, abs=0.1)


@pytest.mark.asyncio
async def test_the_family_window_is_the_config_share_of_the_spacing(filestore):
    """15 ppm off at 800 Th is inside half the spacing, 23 ppm, and outside a
    quarter of it."""
    peaks, mode_audit = _family_file_and_audit([15.0])
    file = await _audit(filestore, peaks, support.STORED_FIT, mode_audit)

    def families(config):
        summary = _summary(mode_audit, ["collection/mode0"])
        script.summarise_file(summary, file, mode_audit, config)
        bands = script.summary_dict(summary)["fits"]["collection/mode0"]["bands"]
        return {b["band"]: b["families"] for b in bands}.get("500+", {})

    half = families(_config("AuditTof"))["[M+NO3]-"]
    assert half["median"] == pytest.approx(15.0, abs=0.1)
    assert half["window_ppm"] == pytest.approx(22.7, abs=0.1)
    assert families(_config("AuditTof", family_window_spacing=0.25)) == {}


def test_the_reproduction_adds_up_with_the_files_that_missed(filestore):
    summary = _summary(_mode_audit(), ["stored"])
    summary.reproduction = [
        {"sample_file_id": "a", "reproduced": True, "difference_ppm": 0.001},
        {
            "sample_file_id": "b",
            "reproduced": False,
            "difference_ppm": 0.4,
            "reason": "x",
        },
        {
            "sample_file_id": "c",
            "reproduced": False,
            "difference_ppm": None,
            "reason": "y",
        },
    ]
    reproduction = script.summary_dict(summary)["reproduction"]
    assert reproduction["checked"] == 3
    assert reproduction["reproduced"] == 1
    assert reproduction["worst_ppm"] == 0.4
    assert [entry["sample_file_id"] for entry in reproduction["mismatches"]] == [
        "b",
        "c",
    ]


@pytest.mark.asyncio
async def test_a_run_audits_each_mode_and_counts_what_it_could_not_read(
    site, filestore
):
    """The other mode has no collection; a file with no store on disk is
    counted, not fatal."""
    config = _config(
        site["instrument"],
        sets={"nitrate": ["NO3", "HN2O6", "H2N3O9"]},
        models=(0, None),
    )
    with patch.object(
        script,
        "read_instrument_functions",
        AsyncMock(return_value=({}, support.resolution)),
    ):
        report = await script.run_audit(config)

    assert report["models"] == ["mode0", "node"]
    by_mode = {mode["mode"].split()[0]: mode for mode in report["modes"]}
    assert by_mode["Nitrate"]["unreadable"] == {script.NO_PEAK_STORE: 3}
    assert by_mode["Other"]["unreadable"] == {script.NO_PEAK_STORE: 1}
    files = site["files"]
    assert [
        (entry["sample_file_id"], entry["cause"]) for entry in report["unreadable"]
    ] == [
        (files["first"], script.NO_PEAK_STORE),
        (files["second"], script.NO_PEAK_STORE),
        (files["last"], script.NO_PEAK_STORE),
        (files["other mode"], script.NO_PEAK_STORE),
    ]
    assert "collection/mode0" in by_mode["Nitrate"]["fits"]
    assert "collection/node" in by_mode["Nitrate"]["fits"]
    assert "collection/mode0" not in by_mode["Other"]["fits"]
    assert "nitrate/mode0" in by_mode["Other"]["fits"]
    assert report["files"] == []
    assert report["without_mode"] == 1

    only = await script.run_audit(
        _config(site["instrument"], mode=by_mode["Other"]["mode"])
    )
    assert [mode["mode"] for mode in only["modes"]] == [by_mode["Other"]["mode"]]


async def _write_blank_and_peaked(site, filestore) -> dict[str, str]:
    """Write stores for the mode's first, second and last file, the first the
    converter's own blank one, and return each file's name by id."""
    files = site["files"]
    async with script.async_session() as session:
        names = dict(
            (
                await session.execute(
                    select(SampleFile.sample_file_id, SampleFile.filename).where(
                        SampleFile.sample_file_id.in_(
                            [files["first"], files["second"], files["last"]]
                        )
                    )
                )
            ).all()
        )
    for key in ("first", "second", "last"):
        support.write_file(
            filestore, support.calibrant_peaks(), filename=names[files[key]]
        )
    await asyncio.to_thread(write_empty_peak_timeseries, names[files["first"]])
    return names


@pytest.mark.asyncio
async def test_a_run_counts_each_unreadable_file_by_its_cause(site, filestore):
    """Read with the real instrument functions: a file the converter stored as
    a blank has an empty peak store and none, a file with peaks may still
    have none, and a file's own may not read. Each is counted, and listed,
    by that cause rather than by the ``ValueError`` all three raise."""
    files = site["files"]
    await _write_blank_and_peaked(site, filestore)

    report = await script.run_audit(_config(site["instrument"]))

    by_mode = {mode["mode"].split()[0]: mode for mode in report["modes"]}
    unreadable_functions = "instrument functions unreadable (ValueError)"
    assert by_mode["Nitrate"]["unreadable"] == {
        script.STORED_AS_BLANK: 1,
        script.NO_INSTRUMENT_FUNCTIONS: 1,
        unreadable_functions: 1,
    }
    assert [
        (
            entry["sample_file_id"],
            entry["acquired"],
            entry["cause"],
            entry["mode"].split()[0],
        )
        for entry in report["unreadable"]
        if entry["mode"] == by_mode["Nitrate"]["mode"]
    ] == [
        (
            files[key],
            datetime(2026, 10, day, 12, tzinfo=UTC).isoformat(),
            cause,
            "Nitrate",
        )
        for key, day, cause in [
            ("first", 12, script.STORED_AS_BLANK),
            ("second", 14, script.NO_INSTRUMENT_FUNCTIONS),
            ("last", 18, unreadable_functions),
        ]
    ]
    assert report["files"] == []

    lines = []
    with patch.object(script.runtime.logger, "info", lines.append):
        script.log_summary(by_mode["Nitrate"], _config(site["instrument"]))
    assert any(
        f"1 ({script.STORED_AS_BLANK})" in line
        and f"1 ({script.NO_INSTRUMENT_FUNCTIONS})" in line
        for line in lines
    )


@pytest.mark.asyncio
async def test_a_file_without_instrument_functions_is_not_read_for_them(
    site, filestore
):
    """A file whose row has no function id is said from the row: an error the
    read would raise, such as a dropped connection, is not the file's."""
    files = site["files"]
    names = await _write_blank_and_peaked(site, filestore)

    read = AsyncMock(side_effect=ConnectionError("dropped"))
    with patch.object(script, "read_instrument_functions", read):
        report = await script.run_audit(_config(site["instrument"]))

    by_mode = {mode["mode"].split()[0]: mode for mode in report["modes"]}
    assert by_mode["Nitrate"]["unreadable"] == {
        script.STORED_AS_BLANK: 1,
        script.NO_INSTRUMENT_FUNCTIONS: 1,
        "instrument functions unreadable (ConnectionError)": 1,
    }
    assert [call.args[0] for call in read.await_args_list] == [names[files["last"]]]


@pytest.mark.parametrize(
    "error", [FileNotFoundError("store"), ValueError("no peaks")], ids=["io", "value"]
)
def test_any_other_failure_is_counted_by_its_type(error):
    assert script.unreadable_cause(error) == type(error).__name__
    assert script.unreadable_cause(script.Unreadable("why")) == "why"


@pytest.mark.asyncio
async def test_a_run_judges_family_offsets_by_the_config_rule(site, filestore):
    summaries = []
    mode_summary = script.ModeSummary

    def recording(*args, **kwargs):
        summaries.append(mode_summary(*args, **kwargs))
        return summaries[-1]

    with (
        patch.object(
            script,
            "read_instrument_functions",
            AsyncMock(return_value=({}, support.resolution)),
        ),
        patch.object(script, "ModeSummary", recording),
    ):
        await script.run_audit(
            _config(site["instrument"], family_peaked_iqr=0.3, family_min_peaks=4)
        )

    assert summaries
    assert {summary.family_peaked_iqr for summary in summaries} == {0.3}
    assert {summary.family_min_peaks for summary in summaries} == {4}


@pytest.mark.asyncio
async def test_a_run_reports_the_files_whose_record_is_the_converter(site):
    def audited(unfitted):
        async def audit_file(row, mode_audit, config):
            return script.FileAudit(
                row=row,
                fits={},
                warnings={},
                retained={},
                matched={},
                readings={},
                set_readings={},
                strong_tofs=np.array([]),
                estimated=0,
                reproduction=None,
                unfitted=unfitted,
            )

        return audit_file

    config = _config(site["instrument"])
    with patch.object(script, "audit_file", audited(True)):
        report = await script.run_audit(config)
    assert report["files"]
    assert all(file["unfitted"] for file in report["files"])
    assert sum(mode["unfitted"] for mode in report["modes"]) == len(report["files"])

    with patch.object(script, "audit_file", audited(False)):
        report = await script.run_audit(config)
    assert not any(file["unfitted"] for file in report["files"])
    assert all(mode["unfitted"] == 0 for mode in report["modes"])


def test_a_record_that_is_not_a_fit_is_not_one():
    assert not script._node_record(None)
    assert not script._node_record({"mode": 0, "par": [1, 2]})
    assert script._node_record({"mode": 0, "par": [1, 2], "quality": {}})


@pytest.mark.asyncio
async def test_the_whole_result_can_be_printed_as_json(no_env, capsys):
    """One document on stdout, for a run whose log is read by people and
    whose numbers go into the plan's tables."""
    import json

    no_env.setenv("TOF_AUDIT_JSON", "1")
    result = {"instrument": "TOF H", "modes": [], "files": []}
    with (
        patch.object(script, "configure_database_engine", AsyncMock()),
        patch.object(script, "run_audit", AsyncMock(return_value=result)),
    ):
        await script.run()

    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == result


@pytest.mark.asyncio
async def test_nothing_is_printed_unless_asked(no_env, capsys):
    with (
        patch.object(script, "configure_database_engine", AsyncMock()),
        patch.object(script, "run_audit", AsyncMock(return_value={"x": 1})),
    ):
        await script.run()

    assert '{"x": 1}' not in capsys.readouterr().out


def test_the_report_gives_a_flat_family_offset_no_median():
    peaked = audit.family_spread([-1.0, 0.0, 1.0], [30.0] * 3, min_peaks=3)
    flat = audit.family_spread(np.linspace(-20, 20, 41), [20.0] * 41)
    few = audit.family_spread([-17.0, -15.3], [30.0] * 2)
    assert script._family(peaked) == "+0.0 (IQR 1.0, n 3) within +-30 ppm"
    assert script._family(flat) == "no reading: flat within +-20 ppm (IQR 20.0, n 41)"
    assert script._family(few) == (
        "no reading: too few peaks within +-30 ppm (n 2, fewer than 10)"
    )
    assert script._family(None) == "-"
