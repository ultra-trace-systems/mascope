"""``redetect_tof_borrowed_peaks``: the stored TOF files whose peaks are
detected again with a neighbouring file's peak width and shape (MAS-1668).

The choice is the one ingest makes (``instrument_configs.borrow``), made
from what is stored: a blank with a lender, or a file whose own width is more
than 1.3 times off its lender's, is detected again; every other file is left
and counted. The detection itself is a stand-in here that awaits the
script's ``before_write`` as ``compute_peaks`` does; the library's side of it
(``write_if``) is tested on a real store in
``unit/libraries/signal/test_redetect_borrowed_detection.py``. Everything
else runs against the database: the lender lookup, the batches set to
rematch, the instrument function row, and ``recalibrate_tof``'s transfer step
reading the files afterwards.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from test_utils import gen_test_id

from mascope_backend.api.controllers.calibration.lib.calibration_mz_fit import (
    TOF_CALIBRATION_NODE_VERSION,
)
from mascope_backend.api.new.instrument_configs.borrow import (
    OWN_FIT_FAILED,
    WIDTH_DIFFERS,
    Lender,
)
from mascope_backend.db import (
    Dataset,
    InstrumentFunction,
    IonizationMode,
    SampleBatch,
    SampleFile,
    SampleItem,
    TargetCollection,
    Workspace,
)
from mascope_backend.db.scripts import rebuild_stale_peak_stores, recalibrate_tof
from mascope_backend.db.scripts import redetect_tof_borrowed_peaks as script


T0 = datetime(2026, 11, 20, 12, tzinfo=UTC)
PEAKSHAPE = {"x": [-1.0, 0.0, 1.0], "y": [0.2, 1.0, 0.2]}
OWN_SHAPE = {"x": [-2.0, 0.0, 2.0], "y": [0.1, 1.0, 0.1]}
#: The lender's resolution function: a width of 0.026, 0.04 and 0.06 Th at
#: 60, 200 and 400 Th (``m / R(m) = a m + b``).
LENT = [1e-4, 0.02]
#: Widths 1.5 and 1.1 times the lender's at every m/z.
WIDE = [1.5e-4, 0.03]
CLOSE = [1.1e-4, 0.022]
#: A converter's record, which a transfer replaces, and a node's fit on
#: target, which lends one.
CONVERTER = {"mode": 0, "par": [10850.0, -18500.0], "status": "unfitted"}
TARGET = {
    "collection": {"id": "c1", "isotopes_sha256": "abc"},
    "node_version": TOF_CALIBRATION_NODE_VERSION,
}
ON = {
    "mode": 0,
    "par": [10850.0, -18500.0],
    "status": "ok",
    "verified": True,
    "quality": dict(TARGET),
}


def _width(coefficients, mz=200.0):
    a, b = coefficients
    return a * mz + b


# --- The choice, from what is stored -------------------------------------------


def _lender(**update) -> Lender:
    values = {
        "sample_file_id": "lender",
        "filename": "Tof_2026.11.20_11h52m00s_lender",
        "instrument_function_id": "f-lender",
        "gap_s": -480.0,
        "peakshape": PEAKSHAPE,
        "resolution_function": LENT,
    }
    return Lender(**{**values, **update})


def _row(resolution_function, borrowed_from=None):
    return SimpleNamespace(
        peakshape=OWN_SHAPE,
        resolution_function=resolution_function,
        borrowed_from=borrowed_from,
    )


def test_a_blank_with_a_lender_takes_its_function():
    plan = script.choose(None, _lender())

    assert plan.outcome == script.BLANK_WITH_LENDER
    assert plan.functions.borrowed_from["reason"] == OWN_FIT_FAILED
    assert plan.functions.borrowed_from["width_ratio"] is None
    np.testing.assert_allclose(plan.functions.peakshape["x"], PEAKSHAPE["x"])
    assert plan.functions.resolution_function(200.0) == pytest.approx(
        200.0 / _width(LENT)
    )


@pytest.mark.parametrize(
    "row, outcome",
    [
        (None, script.BLANK_NO_LENDER),
        (_row(WIDE), script.NO_LENDER),
    ],
    ids=["blank", "own function"],
)
def test_a_file_without_a_lender_is_left(row, outcome):
    assert script.choose(row, None) == script.Plan(outcome)


def test_a_file_whose_own_width_agrees_is_left():
    plan = script.choose(_row(CLOSE), _lender())

    assert plan.outcome == script.WIDTH_AGREES
    assert plan.functions is None


def test_a_file_1_5_times_off_takes_the_lenders_function():
    plan = script.choose(_row(WIDE), _lender())

    assert plan.outcome == script.WIDTH_DIFFERS
    assert plan.functions.borrowed_from["reason"] == WIDTH_DIFFERS
    assert plan.functions.borrowed_from["width_ratio"] == pytest.approx(1.5)
    assert plan.functions.resolution_function(200.0) == pytest.approx(
        200.0 / _width(LENT)
    )


def test_a_borrowed_function_is_left_whatever_its_width():
    borrowed = {"sample_file_id": "x", "reason": WIDTH_DIFFERS}

    assert script.choose(_row(WIDE, borrowed), _lender()).outcome == (script.BORROWED)


def test_an_own_function_that_cannot_be_read_is_left():
    assert script.choose(_row([1.0, 2.0, 3.0, 4.0]), _lender()).outcome == (
        script.UNREADABLE
    )


@pytest.mark.asyncio
async def test_a_borrowed_file_looks_for_no_lender():
    asked = []

    async def own_row(_):
        return _row(LENT, {"sample_file_id": "x"})

    async def find_lender(candidate):
        asked.append(candidate)

    plan = await script.plan_file(
        _candidate(instrument_function_id="f"), script.Reads(own_row, find_lender)
    )

    assert plan == script.Plan(script.BORROWED)
    assert asked == []


@pytest.mark.asyncio
async def test_a_file_the_ingest_is_processing_is_left():
    async def unread(*_):
        raise AssertionError("read")

    plan = await script.plan_file(
        _candidate(processing_status="queued", processing_updated=datetime.now(UTC)),
        script.Reads(unread, unread),
    )

    assert plan == script.Plan(script.BEING_PROCESSED)


def _candidate(**update) -> script.Candidate:
    values = {
        "sample_file_id": "file",
        "filename": "Tof_2026.11.20_12h00m00s_file",
        "instrument": "Tof",
        "polarity": "-",
        "datetime_utc": T0,
        "length": 120.0,
        "method_file": "",
        "instrument_function_id": None,
        "modes": ("Ambient",),
    }
    return script.Candidate(**{**values, **update})


# --- One file, with stand-in steps ---------------------------------------------


class Recorder:
    """Stand-in steps that record the order they ran in."""

    def __init__(self, found=True, fail=None):
        self.calls = []
        self.found = found
        self.fail = fail
        self.functions = []

    async def samples_of(self, sample_file_id):
        self.calls.append("samples")
        return ["s1", "s2"], ["b1"]

    async def refresh_tic(self, sample_file_id, filename):
        self.calls.append("tic")
        return 2

    async def queue_rematch(self, batches):
        self.calls.append(("rematch", tuple(batches)))

    async def remove_matches(self, samples):
        self.calls.append(("matches", tuple(samples)))

    async def detect(self, filename, functions, before_write):
        self.functions.append(functions)
        if self.fail == "detection":
            raise RuntimeError("the detection failed")
        if not self.found:
            return False
        await before_write()
        if self.fail == "store":
            raise RuntimeError("the store could not be written")
        self.calls.append("store")
        return True

    async def store_function(self, candidate, plan):
        self.calls.append("row")

    async def detect_dry(self, filename, functions):
        self.calls.append("dry")
        return 42

    def steps(self) -> script.Steps:
        return script.Steps(
            samples_of=self.samples_of,
            refresh_tic=self.refresh_tic,
            queue_rematch=self.queue_rematch,
            remove_matches=self.remove_matches,
            detect=self.detect,
            store_function=self.store_function,
            detect_dry=self.detect_dry,
        )


@pytest.mark.asyncio
async def test_a_file_is_reset_before_its_store_and_marked_done_after_it():
    recorder = Recorder()
    plan = script.choose(None, _lender())

    outcome = await script.redetect(_candidate(), plan, recorder.steps())

    assert outcome == script.DETECTED
    assert recorder.calls == [
        "samples",
        "tic",
        ("rematch", ("b1",)),
        ("matches", ("s1", "s2")),
        "store",
        "row",
    ]
    assert recorder.functions == [plan.functions.detection]


@pytest.mark.parametrize("fail", ["detection", "store"])
@pytest.mark.asyncio
async def test_a_file_whose_store_is_not_written_gets_no_row(fail):
    recorder = Recorder(fail=fail)

    with pytest.raises(RuntimeError):
        await script.redetect(
            _candidate(), script.choose(None, _lender()), recorder.steps()
        )

    assert "row" not in recorder.calls
    if fail == "detection":
        assert recorder.calls == ["samples"]


@pytest.mark.asyncio
async def test_a_detection_that_finds_no_peak_leaves_the_file():
    recorder = Recorder(found=False)

    outcome = await script.redetect(
        _candidate(), script.choose(None, _lender()), recorder.steps()
    )

    assert outcome == script.NO_PEAKS
    assert recorder.calls == ["samples"]


# --- Pacing, with stand-ins ----------------------------------------------------


class _Pacer:
    def __init__(self, stop_after=None):
        self.asked = 0
        self.stop_after = stop_after

    def stop_requested(self):
        self.asked += 1
        return self.stop_after is not None and self.asked > self.stop_after


def _config(tmp_path, **update) -> script.Config:
    values = {
        "action": script.RUN,
        "instrument": "Tof",
        "modes": ("Ambient",),
        "limit": 0,
        "gap_s": 0.0,
        "backlog": 20,
        "sample": 3,
        "directory": str(tmp_path),
    }
    return script.Config(**{**values, **update})


async def _no_backlog():
    return 0


def _chosen(n):
    plan = script.choose(None, _lender())
    return [
        (_candidate(sample_file_id=f"f{i}", filename=f"F{i}"), plan) for i in range(n)
    ]


async def _run_files(
    tmp_path, chosen, recorder, monkeypatch, pacer=None, no_peaks=None, **config
):
    monkeypatch.setattr(recalibrate_tof, "fresh_in_progress", _no_backlog)

    async def fresh(candidate):
        return candidate

    async def own_row(_):
        return None

    async def find_lender(_):
        return _lender()

    report = script.Report(action=script.RUN, instrument="Tof")
    await script.run_files(
        chosen,
        _config(tmp_path, **config),
        recorder.steps(),
        report,
        pacer or _Pacer(),
        reads=script.Reads(own_row, find_lender),
        fresh=fresh,
        no_peaks=no_peaks,
    )
    return report


@pytest.mark.asyncio
async def test_a_limit_caps_the_files_one_run_takes(tmp_path, monkeypatch):
    recorder = Recorder()

    report = await _run_files(tmp_path, _chosen(3), recorder, monkeypatch, limit=2)

    assert report.taken == 2
    assert report.left_over == 1
    assert report.done == {script.DETECTED: 2}
    assert recorder.calls.count("row") == 2


@pytest.mark.asyncio
async def test_stop_ends_the_run_before_the_next_file(tmp_path, monkeypatch):
    recorder = Recorder()

    report = await _run_files(
        tmp_path, _chosen(3), recorder, monkeypatch, pacer=_Pacer(stop_after=2)
    )

    assert report.stopped
    assert report.taken == 1
    assert report.left_over == 2


@pytest.mark.asyncio
async def test_the_backlog_guard_holds_before_a_file(tmp_path, monkeypatch):
    recorder = Recorder()
    waiting = iter([25, 25, 3])

    async def in_progress():
        return next(waiting)

    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(recalibrate_tof, "fresh_in_progress", in_progress)

    async def fresh(candidate):
        return candidate

    async def own_row(_):
        return None

    async def find_lender(_):
        return _lender()

    report = script.Report(action=script.RUN, instrument="Tof")
    await script.run_files(
        _chosen(1),
        _config(tmp_path),
        recorder.steps(),
        report,
        _Pacer(),
        reads=script.Reads(own_row, find_lender),
        fresh=fresh,
        sleep=sleep,
    )

    assert slept == [recalibrate_tof.BACKLOG_POLL_S] * 2
    assert report.done == {script.DETECTED: 1}


@pytest.mark.asyncio
async def test_a_file_that_fails_is_named_and_the_run_goes_on(tmp_path, monkeypatch):
    class FailsFirst(Recorder):
        async def detect(self, filename, functions, before_write):
            if filename == "F0":
                raise RuntimeError("broken file")
            return await super().detect(filename, functions, before_write)

    recorder = FailsFirst()

    report = await _run_files(tmp_path, _chosen(2), recorder, monkeypatch)

    assert report.done == {script.FAILED: 1, script.DETECTED: 1}
    assert report.failed == ["F0"]
    assert recorder.calls.count("row") == 1


class FindsNoPeakIn(Recorder):
    """Finds no peak in the files named, and fails on those named ``broken``."""

    def __init__(self, empty=(), broken=()):
        super().__init__()
        self.empty, self.broken = set(empty), set(broken)
        self.taken = []

    async def detect(self, filename, functions, before_write):
        self.taken.append(filename)
        if filename in self.broken:
            raise RuntimeError("broken file")
        if filename in self.empty:
            return False
        return await super().detect(filename, functions, before_write)


@pytest.mark.asyncio
async def test_files_that_fail_do_not_count_toward_the_limit(tmp_path, monkeypatch):
    """The newest files fail every time: a limited run still reaches the
    files after them."""
    recorder = FindsNoPeakIn(broken={"F0", "F1"})

    report = await _run_files(tmp_path, _chosen(4), recorder, monkeypatch, limit=1)

    assert recorder.taken == ["F0", "F1", "F2"]
    assert report.done == {script.FAILED: 2, script.DETECTED: 1}
    assert report.left_over == 1


@pytest.mark.asyncio
async def test_a_file_with_no_peak_is_remembered_and_left_by_later_runs(
    tmp_path, monkeypatch
):
    """The newest files find no peak with their lender's function: the next
    run with a limit leaves them and goes on to the older files."""
    chosen = _chosen(3)

    async def own_row(_):
        return None

    async def find_lender(_):
        return _lender()

    reads = script.Reads(own_row, find_lender)
    taken = []
    for _ in range(2):
        recorder = FindsNoPeakIn(empty={"F0", "F1"})
        no_peaks = script.NoPeaks(str(tmp_path))
        report = script.Report(action=script.RUN, instrument="Tof")
        again = await script.plan_all(
            [candidate for candidate, _ in chosen], report, reads, no_peaks
        )
        await _run_files(
            tmp_path, again, recorder, monkeypatch, no_peaks=no_peaks, limit=2
        )
        taken.append((recorder.taken, dict(report.counts["Ambient"])))

    assert taken == [
        (["F0", "F1"], {script.BLANK_WITH_LENDER: 3}),
        (["F2"], {script.NO_PEAKS_BEFORE: 2, script.BLANK_WITH_LENDER: 1}),
    ]
    assert (tmp_path / script.NO_PEAKS_FILE).read_text() == (
        "f0\tf-lender\nf1\tf-lender\n"
    )


@pytest.mark.asyncio
async def test_a_file_with_no_peak_is_detected_again_with_another_lender(
    tmp_path, monkeypatch
):
    no_peaks = script.NoPeaks(str(tmp_path))
    no_peaks.add("f0", _lender())
    recorder = FindsNoPeakIn()

    report = await _run_files(
        tmp_path,
        _chosen(1),
        recorder,
        monkeypatch,
        no_peaks=script.NoPeaks(str(tmp_path)),
    )

    # The stand-in reads give the same lender at the file's turn: left
    assert recorder.taken == []
    assert report.done == {script.NO_PEAKS_BEFORE: 1}

    other = _lender(instrument_function_id="f-nearer")
    plan = script.choose(None, other)
    assert script.remembered(_candidate(sample_file_id="f0"), plan, no_peaks) is plan
    # Only a file to detect is held back: one left for its own reason keeps it
    agrees = script.choose(_row(CLOSE), _lender())
    assert (
        script.remembered(_candidate(sample_file_id="f0"), agrees, no_peaks) is agrees
    )


@pytest.mark.asyncio
async def test_a_run_started_while_stop_is_there_detects_nothing(tmp_path):
    (tmp_path / script.STOP_FILE).touch()
    recorder = Recorder()

    report = await script.run(_config(tmp_path), recorder.steps())

    assert report.stopped
    assert recorder.calls == []


def test_the_configuration_names_an_instrument_and_modes(monkeypatch, tmp_path):
    monkeypatch.setenv("TOF_REDETECT_INSTRUMENT", "Tof")
    monkeypatch.setenv("TOF_REDETECT_MODES", "Ambient, Zero air,")
    monkeypatch.setenv("TOF_REDETECT_DIR", str(tmp_path))
    monkeypatch.setenv("TOF_REDETECT_LIMIT", "10")

    config = script.read_config()

    assert config.action == script.DRY_RUN
    assert config.modes == ("Ambient", "Zero air")
    assert config.limit == 10
    assert config.directory == str(tmp_path)

    monkeypatch.delenv("TOF_REDETECT_MODES")
    with pytest.raises(ValueError, match="TOF_REDETECT_MODES"):
        script.read_config()
    monkeypatch.setenv("TOF_REDETECT_MODES", "Ambient")
    monkeypatch.setenv("TOF_REDETECT_ACTION", "apply")
    with pytest.raises(ValueError, match="TOF_REDETECT_ACTION"):
        script.read_config()


# --- Against the database ------------------------------------------------------


@pytest_asyncio.fixture
async def site(async_session_factory, monkeypatch):
    """A TOF's files around a file of a mode with calibrants, by their
    minutes from :data:`T0`: an ambient blank 8 minutes after it, one 12
    minutes before it (its lender comes after it), one two days away (no
    lender), an ambient file whose own width is 1.5 times the lender's and
    one whose own is 1.1 times. The blank and the wide file each have a
    sample in an analysis batch too: the blank's at ``ready``, the wide
    file's waiting on ``recalibrate``."""
    monkeypatch.setattr(
        rebuild_stale_peak_stores.m_io, "delete_batch_cache", lambda _: None
    )
    instrument = f"RedetTof{gen_test_id()[:6]}"
    ids = {
        key: gen_test_id()
        for key in ("workspace", "dataset", "acq", "ready", "pending", "coll")
    }
    modes = {"nitrate": gen_test_id(), "ambient": gen_test_id()}
    names = {key: f"{key} {mode_id}" for key, mode_id in modes.items()}
    layout = {
        "lender": (-8, "nitrate", LENT, ON),
        "blank": (0, "ambient", None, CONVERTER),
        "blank before": (-20, "ambient", None, CONVERTER),
        "far blank": (2 * 24 * 60, "ambient", None, CONVERTER),
        "wide": (3, "ambient", WIDE, CONVERTER),
        "close": (5, "ambient", CLOSE, CONVERTER),
        # Blanks beside the blank that are not the instrument's TOF files
        "other instrument": (1, "ambient", None, CONVERTER),
        "orbitrap": (1, "ambient", None, CONVERTER),
    }
    other = f"{instrument}x"
    kind_of = {"other instrument": (other, "tof"), "orbitrap": (instrument, "orbi")}
    async with async_session_factory() as session:
        session.add_all(
            [
                Workspace(
                    workspace_id=ids["workspace"],
                    workspace_name=f"redetect {ids['workspace']}",
                    workspace_status="active",
                ),
                TargetCollection(
                    target_collection_id=ids["coll"],
                    target_collection_name=f"redetect calibrants {ids['coll']}",
                    target_collection_type="CALIBRATION",
                ),
            ]
        )
        await session.flush()
        session.add(
            Dataset(
                dataset_id=ids["dataset"],
                workspace_id=ids["workspace"],
                dataset_name="redetect",
                dataset_type="ACQUISITION",
                instrument=instrument,
            )
        )
        for key, mode_id in modes.items():
            session.add(
                IonizationMode(
                    ionization_mode_id=mode_id,
                    ionization_mode_name=names[key],
                    ionization_mode_polarity="-",
                    ionization_mechanism_ids=[],
                    calibration_collection_id=ids["coll"] if key == "nitrate" else None,
                )
            )
        await session.flush()
        for key, kind, status in (
            ("acq", "ACQUISITION", "ready"),
            ("ready", "ANALYSIS", "ready"),
            ("pending", "ANALYSIS", "recalibrate"),
        ):
            session.add(
                SampleBatch(
                    sample_batch_id=ids[key],
                    dataset_id=ids["dataset"],
                    sample_batch_name=f"redetect {key}",
                    sample_batch_type=kind,
                    status=status,
                    polarity="-",
                )
            )
        await session.flush()
        files, filenames, functions, samples = {}, {}, {}, {}
        for number, (key, (minutes, mode, resolution, record)) in enumerate(
            layout.items()
        ):
            at = T0 + timedelta(minutes=minutes)
            file_instrument, file_type = kind_of.get(key, (instrument, "tof"))
            function_id = None
            if resolution is not None:
                function_id = gen_test_id()
                session.add(
                    InstrumentFunction(
                        instrument_function_id=function_id,
                        instrument=instrument,
                        method_file="method.ini",
                        datetime_utc=at,
                        peakshape=PEAKSHAPE if key == "lender" else OWN_SHAPE,
                        resolution_function=resolution,
                    )
                )
                await session.flush()
            sample_file = SampleFile(
                sample_file_id=gen_test_id(),
                instrument_function_id=function_id,
                filename=f"{file_instrument}_{at:%Y.%m.%d-%Hh%Mm%Ss}_{number}",
                instrument=file_instrument,
                instrument_type=file_type,
                method_file="method.ini",
                datetime=at.replace(tzinfo=None),
                datetime_utc=at,
                length=60.0,
                range=[10.0, 500.0],
                polarity="-",
                mz_calibration=record,
            )
            session.add(sample_file)
            await session.flush()
            item_id = gen_test_id()
            session.add(
                SampleItem(
                    sample_item_id=item_id,
                    sample_batch_id=ids["acq"],
                    sample_file_id=sample_file.sample_file_id,
                    sample_item_name=key,
                    sample_item_type="ACQUISITION",
                    ionization_mode_id=modes[mode],
                )
            )
            files[key] = sample_file.sample_file_id
            filenames[key] = sample_file.filename
            functions[key] = function_id
            samples[key] = [item_id]
        for key, batch in (("blank", "ready"), ("wide", "pending")):
            item_id = gen_test_id()
            session.add(
                SampleItem(
                    sample_item_id=item_id,
                    sample_batch_id=ids[batch],
                    sample_file_id=files[key],
                    sample_item_name=f"{key}, analysed",
                    sample_item_type="ANALYSIS",
                    ionization_mode_id=modes["ambient"],
                )
            )
            samples[key].append(item_id)
        await session.commit()

    yield SimpleNamespace(
        instrument=instrument,
        files=files,
        filenames=filenames,
        functions=functions,
        samples=samples,
        modes=modes,
        names=names,
        batches=ids,
    )

    async with async_session_factory() as session:
        batches = [ids["acq"], ids["ready"], ids["pending"]]
        rows = (
            await session.execute(
                select(SampleFile.instrument_function_id).where(
                    SampleFile.instrument == instrument
                )
            )
        ).scalars()
        function_ids = [row for row in rows if row] + [
            f for f in functions.values() if f
        ]
        await session.execute(
            delete(SampleItem).where(SampleItem.sample_batch_id.in_(batches))
        )
        await session.execute(
            delete(SampleFile).where(SampleFile.instrument.in_([instrument, other]))
        )
        await session.execute(
            delete(InstrumentFunction).where(
                InstrumentFunction.instrument_function_id.in_(function_ids)
            )
        )
        await session.execute(
            delete(SampleBatch).where(SampleBatch.sample_batch_id.in_(batches))
        )
        await session.execute(
            delete(IonizationMode).where(
                IonizationMode.ionization_mode_id.in_(list(modes.values()))
            )
        )
        await session.execute(
            delete(Dataset).where(Dataset.dataset_id == ids["dataset"])
        )
        await session.execute(
            delete(TargetCollection).where(
                TargetCollection.target_collection_id == ids["coll"]
            )
        )
        await session.execute(
            delete(Workspace).where(Workspace.workspace_id == ids["workspace"])
        )
        await session.commit()


class SiteSteps(Recorder):
    """The steps against the database, but for the file's reads: the
    detection, which awaits ``before_write`` as ``compute_peaks`` does, and
    the TIC, which reads the raw file. The samples, the batches and the
    instrument function row are the script's own."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.detected = {}
        self.removed = []

    async def detect(self, filename, functions, before_write):
        self.detected[filename] = functions
        return await super().detect(filename, functions, before_write)

    async def remove_matches(self, samples):
        self.removed.extend(samples)

    def steps(self) -> script.Steps:
        return script.Steps(
            refresh_tic=self.refresh_tic,
            remove_matches=self.remove_matches,
            detect=self.detect,
            detect_dry=self.detect_dry,
        )


def _site_config(site, tmp_path, **update) -> script.Config:
    values = {"instrument": site.instrument, "modes": (site.names["ambient"],)}
    return _config(tmp_path, **{**values, **update})


async def _state(site, async_session_factory) -> dict:
    """Each file's instrument function row, and each batch's status."""
    async with async_session_factory() as session:
        rows = (
            await session.execute(
                select(SampleFile.sample_file_id, InstrumentFunction)
                .outerjoin(
                    InstrumentFunction,
                    InstrumentFunction.instrument_function_id
                    == SampleFile.instrument_function_id,
                )
                .where(SampleFile.instrument == site.instrument)
            )
        ).all()
        statuses = dict(
            (
                await session.execute(
                    select(SampleBatch.sample_batch_id, SampleBatch.status).where(
                        SampleBatch.sample_batch_id.in_(
                            [site.batches[k] for k in ("acq", "ready", "pending")]
                        )
                    )
                )
            ).all()
        )
        all_rows = (
            await session.execute(
                select(InstrumentFunction.instrument_function_id).where(
                    InstrumentFunction.instrument == site.instrument
                )
            )
        ).scalars()
        name_of = {file_id: key for key, file_id in site.files.items()}
        return {
            "rows": {
                name_of[file_id]: None
                if row is None
                else {
                    "id": row.instrument_function_id,
                    "peakshape": row.peakshape,
                    "resolution_function": row.resolution_function,
                    "borrowed_from": row.borrowed_from,
                    "instrument": row.instrument,
                    "method_file": row.method_file,
                    "datetime_utc": row.datetime_utc,
                }
                for file_id, row in rows
            },
            "statuses": {
                key: statuses[site.batches[key]] for key in ("acq", "ready", "pending")
            },
            "all_rows": set(all_rows),
        }


@pytest.mark.asyncio
async def test_a_run_detects_the_blanks_with_a_lender_and_the_wide_file(
    site, tmp_path, async_session_factory
):
    before = await _state(site, async_session_factory)
    recorder = SiteSteps()

    report = await script.run(_site_config(site, tmp_path), recorder.steps())

    files = site.files
    assert set(recorder.detected) == {
        site.filenames[key] for key in ("blank", "blank before", "wide")
    }
    # Each detected with the lender's function
    for shape, resolution in recorder.detected.values():
        np.testing.assert_allclose(shape["x"], PEAKSHAPE["x"])
        assert resolution(200.0) == pytest.approx(200.0 / _width(LENT))
    assert report.counts == {
        site.names["ambient"]: {
            script.BLANK_WITH_LENDER: 2,
            script.BLANK_NO_LENDER: 1,
            script.WIDTH_DIFFERS: 1,
            script.WIDTH_AGREES: 1,
        }
    }
    assert report.done == {script.DETECTED: 3}

    after = await _state(site, async_session_factory)
    rows = after["rows"]
    lender = {
        "sample_file_id": files["lender"],
        "instrument_function_id": site.functions["lender"],
    }
    for key, gap, reason, ratio in (
        ("blank", -480.0, OWN_FIT_FAILED, None),
        ("blank before", 720.0, OWN_FIT_FAILED, None),
        ("wide", -660.0, WIDTH_DIFFERS, 1.5),
    ):
        row = rows[key]
        assert row["peakshape"] == PEAKSHAPE
        assert row["resolution_function"] == LENT
        record = row["borrowed_from"]
        assert {k: record[k] for k in lender} == lender
        assert record["gap_s"] == pytest.approx(gap)
        assert record["reason"] == reason
        assert record["width_ratio"] == (
            None if ratio is None else pytest.approx(ratio)
        )
        # As ingest writes the row: the file's instrument, method and start
        assert row["instrument"] == site.instrument
        assert row["method_file"] == "method.ini"
        assert row["datetime_utc"] == T0 + timedelta(
            minutes={"blank": 0, "blank before": -20, "wide": 3}[key]
        )
    # The wide file's own row is gone, a new one in its place
    assert rows["wide"]["id"] != site.functions["wide"]
    assert site.functions["wide"] not in after["all_rows"]
    # Left alone
    for key in ("lender", "far blank", "close", "orbitrap"):
        assert rows[key] == before["rows"][key]
    # Its batches set to rematch, but the one waiting on a recalibration
    assert after["statuses"] == {
        "acq": "rematch",
        "ready": "rematch",
        "pending": "recalibrate",
    }
    assert sorted(recorder.removed) == sorted(
        site.samples["blank"] + site.samples["blank before"] + site.samples["wide"]
    )


@pytest.mark.asyncio
async def test_a_second_run_changes_nothing(site, tmp_path, async_session_factory):
    await script.run(_site_config(site, tmp_path), SiteSteps().steps())
    done = await _state(site, async_session_factory)
    recorder = SiteSteps()

    report = await script.run(_site_config(site, tmp_path), recorder.steps())

    assert recorder.calls == []
    assert report.done == {}
    assert report.counts[site.names["ambient"]] == {
        script.BORROWED: 3,
        script.BLANK_NO_LENDER: 1,
        script.WIDTH_AGREES: 1,
    }
    assert await _state(site, async_session_factory) == done


@pytest.mark.asyncio
async def test_a_second_run_leaves_the_files_that_found_no_peak(
    site, tmp_path, async_session_factory
):
    before = await _state(site, async_session_factory)

    first = await script.run(
        _site_config(site, tmp_path), SiteSteps(found=False).steps()
    )

    assert first.done == {script.NO_PEAKS: 3}
    assert await _state(site, async_session_factory) == before
    recorder = SiteSteps()

    again = await script.run(_site_config(site, tmp_path), recorder.steps())

    assert recorder.calls == []
    assert again.done == {}
    assert again.counts[site.names["ambient"]] == {
        script.NO_PEAKS_BEFORE: 3,
        script.BLANK_NO_LENDER: 1,
        script.WIDTH_AGREES: 1,
    }
    # A dry run reads the file too
    dry = await script.run(
        _site_config(site, tmp_path, action=script.DRY_RUN), recorder.steps()
    )
    assert dry.counts == again.counts
    assert recorder.calls == []


@pytest.mark.parametrize("fail", ["detection", "store"])
@pytest.mark.asyncio
async def test_a_file_whose_store_is_not_written_is_done_by_the_next_run(
    site, tmp_path, async_session_factory, fail
):
    before = await _state(site, async_session_factory)

    report = await script.run(
        _site_config(site, tmp_path), SiteSteps(fail=fail).steps()
    )

    assert report.done == {script.FAILED: 3}
    after = await _state(site, async_session_factory)
    assert after["rows"] == before["rows"]
    if fail == "detection":
        # Failed before anything was reset
        assert after["statuses"] == before["statuses"]

    again = await script.run(_site_config(site, tmp_path), SiteSteps().steps())

    assert again.done == {script.DETECTED: 3}


@pytest.mark.asyncio
async def test_a_dry_run_writes_nothing_and_estimates_the_time(
    site, tmp_path, async_session_factory
):
    before = await _state(site, async_session_factory)
    recorder = SiteSteps()

    report = await script.run(
        _site_config(site, tmp_path, action=script.DRY_RUN, sample=2), recorder.steps()
    )

    assert recorder.calls == ["dry", "dry"]
    assert [found for _, found in report.sampled] == [42, 42]
    assert report.counts[site.names["ambient"]][script.BLANK_WITH_LENDER] == 2
    assert report.done == {}
    assert await _state(site, async_session_factory) == before
    # It takes no lock and leaves no directory behind
    assert not (tmp_path / script.LOCK_FILE).exists()
    assert not (tmp_path / script.NO_PEAKS_FILE).exists()


@pytest.mark.asyncio
async def test_only_the_modes_named_are_read(site, tmp_path):
    recorder = SiteSteps()

    report = await script.run(
        _site_config(site, tmp_path, modes=("no such mode",)), recorder.steps()
    )

    assert report.counts == {}
    assert recorder.calls == []


@pytest.mark.asyncio
async def test_the_transfer_step_takes_a_blank_once_it_is_detected(
    site, tmp_path, async_session_factory
):
    """``recalibrate_tof``'s transfer step left a blank alone; once detected
    again it has a function and is a blank no more, and the step takes it."""
    recal = recalibrate_tof.Config(
        action=recalibrate_tof.DRY_RUN,
        instrument=site.instrument,
        first_day=None,
        last_day=None,
        mode=None,
        batch_size=25,
        gap_s=0.0,
        backlog=20,
        limit=0,
        retry=False,
        rollback=(),
        band_edges=(40.0, 100.0),
        ledger_dir=str(tmp_path / "ledger"),
        as_json=False,
    )
    target = recalibrate_tof.ModeTarget(
        mode=None, params=None, isotopes=None, target=TARGET
    )

    async def transfers():
        report = recalibrate_tof.Report(
            action=recalibrate_tof.DRY_RUN, instrument=site.instrument
        )
        candidates = [
            candidate
            for candidate in await recalibrate_tof.select_candidates(recal)
            if candidate.sample_file_id in (site.files["blank"], site.files["wide"])
        ]
        chosen = await recalibrate_tof.choose_transfers(
            candidates,
            recalibrate_tof.SourceJudge({site.modes["nitrate"]: target}),
            recalibrate_tof.Ledger(recal.ledger_dir, writable=False),
            {},
            recal,
            report,
        )
        return {c.sample_file_id for c in chosen}, report.transfer

    chosen, counts = await transfers()
    assert chosen == {site.files["wide"]}
    assert counts == {
        recalibrate_tof.CANNOT_TAKE + "a blank, with no instrument functions": 1
    }

    await script.run(_site_config(site, tmp_path / "run"), SiteSteps().steps())

    chosen, counts = await transfers()
    assert chosen == {site.files["blank"], site.files["wide"]}
    assert counts == {}


@pytest.mark.asyncio
async def test_a_file_of_a_mode_with_calibrants_is_not_its_own_lender(site, tmp_path):
    """Named too, the lender's mode: the lender has no other lender within
    the window, and the file itself is never one."""
    recorder = SiteSteps()

    report = await script.run(
        _site_config(
            site,
            tmp_path,
            action=script.DRY_RUN,
            modes=(site.names["ambient"], site.names["nitrate"]),
        ),
        recorder.steps(),
    )

    assert report.counts[site.names["nitrate"]] == {script.NO_LENDER: 1}


@pytest.mark.asyncio
async def test_a_row_another_file_links_to_is_kept(
    site, tmp_path, async_session_factory
):
    """The far blank linked to the wide file's row, as a copy made before
    each file had a row of its own could: the wide file gets a row of its
    own, and the far blank keeps the one it had."""
    async with async_session_factory() as session:
        far = await session.get(SampleFile, site.files["far blank"])
        far.instrument_function_id = site.functions["wide"]
        await session.commit()

    await script.run(_site_config(site, tmp_path), SiteSteps().steps())

    after = await _state(site, async_session_factory)
    assert after["rows"]["wide"]["id"] != site.functions["wide"]
    assert after["rows"]["far blank"]["id"] == site.functions["wide"]
    assert after["rows"]["far blank"]["resolution_function"] == WIDE


@pytest.mark.asyncio
async def test_a_file_taken_up_since_it_was_chosen_is_left(tmp_path, monkeypatch):
    """Each file is read again at its turn: one the ingest took up since the
    selection is not detected."""
    monkeypatch.setattr(recalibrate_tof, "fresh_in_progress", _no_backlog)
    recorder = Recorder()

    async def fresh(candidate):
        return replace(
            candidate,
            processing_status="queued",
            processing_updated=datetime.now(UTC),
        )

    report = script.Report(action=script.RUN, instrument="Tof")
    await script.run_files(
        _chosen(1), _config(tmp_path), recorder.steps(), report, _Pacer(), fresh=fresh
    )

    assert report.done == {script.BEING_PROCESSED: 1}
    assert recorder.calls == []


def test_one_run_at_a_time(tmp_path):
    first, second = script.Pacer(str(tmp_path)), script.Pacer(str(tmp_path))
    first.lock()
    try:
        with pytest.raises(recalibrate_tof.LedgerHeld, match="Another run"):
            second.lock()
    finally:
        first.unlock()
    second.lock()
    second.unlock()


@pytest.mark.asyncio
async def test_a_run_refuses_to_start_while_another_holds_the_directory(tmp_path):
    other = script.Pacer(str(tmp_path))
    other.lock()
    recorder = Recorder()
    try:
        with pytest.raises(recalibrate_tof.LedgerHeld):
            await script.run(_config(tmp_path), recorder.steps())
    finally:
        other.unlock()
    assert recorder.calls == []
