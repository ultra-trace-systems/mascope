"""
The script that fixes the exponent of a TOF instrument's mass curve: the
settings an operator types, what it writes and refuses, and what it says each
instrument's files were calibrated with. The database is the unit tests' own.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import delete, null
from test_utils import gen_test_id

from mascope_backend.db import Instrument, SampleFile
from mascope_backend.db.scripts import set_tof_mass_curve as script


@pytest.fixture(autouse=True)
def curve_env(monkeypatch):
    """The settings of one run, none of them the shell's."""
    for name in ("TOF_CURVE_INSTRUMENT", "TOF_CURVE_P3"):
        monkeypatch.delenv(name, raising=False)

    def settings(instrument=None, p3=None):
        for name, value in (
            ("TOF_CURVE_INSTRUMENT", instrument),
            ("TOF_CURVE_P3", p3),
        ):
            if value is not None:
                monkeypatch.setenv(name, value)

    return settings


def _fit(mode, p3=None, held=None, status="ok") -> dict:
    """The record of a file the node fitted."""
    model = {"mode": mode, **({} if held is None else {"fixed_p3": held})}
    return {
        "mode": mode,
        "par": [10850.0, -18500.0, *([] if p3 is None else [p3])],
        "status": status,
        "quality": {"n_points": 5, "model": model},
    }


def _lent(mode, held=None) -> dict:
    """The record of a file a neighbour's calibration was transferred to."""
    source = {"sample_file_id": "a", **({} if held is None else {"fixed_p3": held})}
    return {
        "mode": mode,
        "par": [1.0, 2.0],
        "status": "transferred",
        "transfer": {"sources": [source]},
    }


#: The records of one instrument's TOF files, and what each is listed as.
RECORDS = [
    (_fit(2, 0.50003, 0.50003), "p3 fixed at 0.50003"),
    (_fit(2, 0.50003, 0.50003, status="poor"), "p3 fixed at 0.50003"),
    (_fit(2, 0.50001, 0.50001), "p3 fixed at 0.50001"),
    (_fit(0), "the square root"),
    # From before a record had a status or a quality block
    ({"mode": 0, "par": [1.0, 2.0], "verified": True}, "the square root"),
    (_fit(2, 0.49987), "a p3 fitted to the file"),
    (_lent(2, 0.50003), "transferred, p3 fixed at 0.50003"),
    (_lent(0), "transferred, the square root (no fixed p3)"),
    # A failed refit's marker keeps the axis the file had, which is no fit
    ({**_fit(0), "status": "failed"}, "not calibrated"),
    ({"mode": 0, "par": [1.0, 2.0], "status": "unfitted"}, "not calibrated"),
    (null(), "not calibrated"),
]


@pytest_asyncio.fixture
async def site(async_session_factory):
    """A TOF instrument with a file per record, and an Orbitrap file of its
    name; a second TOF with one file, never calibrated; an Orbitrap."""
    tag = gen_test_id()[:6]
    names = {"tof": f"CurveTof{tag}", "other": f"OtherTof{tag}", "orbi": f"Orbi{tag}"}
    async with async_session_factory() as session:
        for key, name in names.items():
            session.add(
                Instrument(
                    instrument_id=gen_test_id(),
                    name=name,
                    instrument_type="orbi" if key == "orbi" else "tof",
                )
            )
        kinds = [("tof", "tof", record) for record, _ in RECORDS]
        kinds += [("tof", "orbi", _fit(0)), ("other", "tof", null())]
        for number, (key, instrument_type, record) in enumerate(kinds):
            session.add(
                SampleFile(
                    sample_file_id=gen_test_id(),
                    filename=f"{names[key]}_2026.10.20_12h00m{number:02d}s_x",
                    instrument=names[key],
                    instrument_type=instrument_type,
                    datetime=datetime(2026, 10, 20, 12, 0, number),
                    datetime_utc=datetime(2026, 10, 20, 12, 0, number, tzinfo=UTC),
                    length=1.0,
                    range=[10.0, 500.0],
                    polarity="-",
                    mz_calibration=record,
                )
            )
        await session.commit()
    yield names
    async with async_session_factory() as session:
        await session.execute(
            delete(SampleFile).where(SampleFile.instrument.in_(names.values()))
        )
        await session.execute(
            delete(Instrument).where(Instrument.name.in_(names.values()))
        )
        await session.commit()


async def _run() -> list[str]:
    """One run of the script on the tests' database, and what it logged."""
    lines = []
    with (
        patch.object(script, "configure_database_engine", AsyncMock()),
        patch.object(script.runtime.logger, "info", lines.append),
    ):
        await script.run()
    return lines


async def _values(names) -> dict[str, float | None]:
    """The value of each of the site's two TOF instruments."""
    values = {}
    for key in ("tof", "other"):
        ((_, values[key]),) = await script.tof_instruments(names[key])
    return values


# --- The settings ---


def test_nothing_set_writes_nothing():
    assert script.read_config() == script.Config(instrument=None, write=False, p3=None)


@pytest.mark.parametrize(
    ("typed", "p3"),
    [("0.50003", 0.50003), (" 0.499 ", 0.499), ("none", None), ("None", None)],
)
def test_a_value_is_a_number_or_none(curve_env, typed, p3):
    curve_env(" TOF H ", typed)

    assert script.read_config() == script.Config("TOF H", write=True, p3=p3)


@pytest.mark.parametrize(
    ("instrument", "p3", "message"),
    [
        (None, "0.50003", "TOF_CURVE_INSTRUMENT"),
        ("TOF H", "0,50003", "not a number"),
        ("TOF H", "50.003", "between"),
        ("TOF H", "0.4989", "between"),
        ("TOF H", "0.5011", "between"),
        ("TOF H", "nan", "between"),
    ],
)
def test_what_cannot_be_read_is_refused(curve_env, instrument, p3, message):
    curve_env(instrument, p3)

    with pytest.raises(script.Refused, match=message):
        script.read_config()


# --- What it writes ---


@pytest.mark.asyncio
async def test_a_value_is_set_changed_and_cleared_on_the_one_instrument(
    site, curve_env
):
    none = {"tof": None, "other": None}
    assert await _values(site) == none

    curve_env(site["tof"], "0.50003")
    lines = await _run()
    assert await _values(site) == {**none, "tof": 0.50003}
    assert lines[0].startswith(
        f"{site['tof']}: the square root (no fixed p3) -> p3 fixed at 0.50003."
    )
    assert lines[1] == f"{site['tof']}: p3 fixed at 0.50003"

    # The same value again, then another: each says what it replaced
    assert (await _run())[0] == f"{site['tof']} has it already: p3 fixed at 0.50003."
    curve_env(p3="0.5000125")
    lines = await _run()
    assert await _values(site) == {**none, "tof": 0.5000125}
    assert "p3 fixed at 0.50003 -> p3 fixed at 0.5000125." in lines[0]

    curve_env(p3="none")
    lines = await _run()
    assert await _values(site) == none
    assert "p3 fixed at 0.5000125 -> the square root (no fixed p3)." in lines[0]


@pytest.mark.parametrize(
    ("which", "message"),
    [("unknown", "No instrument is called"), ("orbi", "registered no TOF file")],
)
@pytest.mark.asyncio
async def test_an_instrument_that_is_no_tof_is_refused(site, which, message):
    name = {**site, "unknown": site["tof"].lower()}[which]

    with pytest.raises(script.Refused, match=message):
        await script.set_p3(name, 0.50003)

    assert await _values(site) == {"tof": None, "other": None}


def test_a_refusal_ends_the_script_with_an_error_and_no_traceback(curve_env):
    curve_env("TOF H", "half")
    with (
        patch.object(script.runtime.logger, "error") as error,
        pytest.raises(SystemExit) as ended,
    ):
        script.main()

    assert ended.value.code == 1
    assert "not a number" in error.call_args.args[0]


# --- What it shows ---


@pytest.mark.asyncio
async def test_each_file_is_listed_by_what_its_record_says(site, curve_env):
    """Counted from the records, whatever the instrument has now: a file
    fitted before a value was set, or changed, is told from one fitted since.
    An Orbitrap file of the instrument has no such curve and is not counted."""
    wanted = script.Counter(what for _, what in RECORDS)

    assert await script.file_curves(site["tof"]) == wanted
    assert await script.file_curves(site["other"]) == {"not calibrated": 1}

    curve_env(site["tof"])
    lines = await _run()
    assert lines[0] == f"{site['tof']}: the square root (no fixed p3)"
    assert sorted(lines[1:]) == sorted(
        f"  {files} file(s): {what}" for what, files in wanted.items()
    )


@pytest.mark.asyncio
async def test_with_no_instrument_named_every_tof_is_listed(
    site, async_session_factory
):
    lines = await _run()

    assert f"{site['tof']}: the square root (no fixed p3)" in lines
    assert f"{site['other']}: the square root (no fixed p3)" in lines
    assert not any(line.startswith(site["orbi"]) for line in lines)


@pytest.mark.asyncio
async def test_a_name_with_no_tof_says_so(site, curve_env):
    curve_env(site["orbi"])

    assert await _run() == [f"No TOF instrument is called '{site['orbi']}'."]
