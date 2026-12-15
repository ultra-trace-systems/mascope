"""``compute_peaks``'s ``write_if``, and the detections of
``redetect_tof_borrowed_peaks`` that use it, on a real store (MAS-1668).

A file detected again with a neighbour's function keeps its store as it is
when the detection finds no peak: ``write_if`` is asked how many were found,
before ``before_write``, and ends the call on False with nothing recorded or
written. The script's choice and its steps against the database are tested
with stand-ins in ``tests/unit/db/test_redetect_tof_borrowed_peaks.py``.
"""

import asyncio

from scripted_acquisition import SAMPLE_FILENAME

import mascope_file.io as m_io
import mascope_signal.peak as m_peak
from mascope_backend.db.scripts import redetect_tof_borrowed_peaks as script


NEG = "FTMS - p NSI Full ms [40.0000-600.0000]"
SCANS = [(NEG, 1, {62.0: 100.0, 125.0: 10.0, 188.0: 5.0})] * 6


def _ids():
    return m_io.load_array(SAMPLE_FILENAME, var="peak_timeseries").peak_id.values


def test_write_if_false_writes_and_resets_nothing(acquire, instrument_functions):
    acquire(SCANS)
    m_peak.compute_peaks(SAMPLE_FILENAME, instrument_functions)
    ids = _ids().tolist()
    props = m_io.read_props(SAMPLE_FILENAME)
    asked, reset = [], []

    def write_if(found):
        asked.append(found)
        return False

    written = m_peak.compute_peaks(
        SAMPLE_FILENAME,
        instrument_functions,
        before_write=lambda: reset.append(True),
        write_if=write_if,
    )

    assert written is False
    assert asked == [3]
    assert reset == []
    assert _ids().tolist() == ids
    assert m_io.read_props(SAMPLE_FILENAME) == props


def test_write_if_true_writes_after_before_write(acquire, instrument_functions):
    acquire(SCANS)
    m_peak.compute_peaks(SAMPLE_FILENAME, instrument_functions)
    ids = set(_ids().tolist())
    order = []

    written = m_peak.compute_peaks(
        SAMPLE_FILENAME,
        instrument_functions,
        before_write=lambda: order.append("before_write"),
        write_if=lambda found: order.append(found) or True,
    )

    assert written is True
    assert order == [3, "before_write"]
    assert not ids & set(_ids().tolist())


def test_the_scripts_detection_writes_where_it_finds_peaks(
    acquire, instrument_functions
):
    acquire(SCANS)
    m_peak.write_empty_peak_timeseries(SAMPLE_FILENAME)
    reset = []

    async def before_write():
        reset.append(True)

    written = asyncio.run(
        script._detect(SAMPLE_FILENAME, instrument_functions, before_write)
    )

    assert written is True
    assert reset == [True]
    assert _ids().size == 3


def test_the_scripts_detection_of_nothing_keeps_the_blank(
    acquire, instrument_functions
):
    acquire([(NEG, 1, {})] * 6)
    m_peak.write_empty_peak_timeseries(SAMPLE_FILENAME)
    reset = []

    async def before_write():
        reset.append(True)

    written = asyncio.run(
        script._detect(SAMPLE_FILENAME, instrument_functions, before_write)
    )

    assert written is False
    assert reset == []
    assert _ids().size == 0


def test_a_dry_detection_counts_and_writes_nothing(acquire, instrument_functions):
    acquire(SCANS)
    m_peak.write_empty_peak_timeseries(SAMPLE_FILENAME)

    found = asyncio.run(script._detect_dry(SAMPLE_FILENAME, instrument_functions))

    assert found == 3
    assert _ids().size == 0
