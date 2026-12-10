"""An acquisition whose MS1 scans are all of one polarity and whose
fragmentation scans include the other.

Such a file is stored with both polarities: the reader's polarities count
every scan, fragmentation scans included. Binding makes a sample of each
polarity of the file, and the other polarity's sample has no MS1 scan in the
whole file, so every MS1 read through it - matching's first, the scan times
of its polarity - finds none and fails (mascope#3604). The census, which
records each stream's polarity and MS order, is what tells it: it shows no
MS1 stream of that polarity, and the backend's matching passes such a sample
over by it (``process/census.py``, ``holds_no_ms1_scans_of``).

No committed file records a fragmentation scan, so the committed negative
MS1 file is read as such an acquisition: its first scan stays the negative
survey scan it is, and its second is played as a positive fragmentation
scan, as ``test_manual_ms2_acquisition.py`` scripts one. On OpenTFRaw alone:
on the Thermo library the polarity and the MS order are read from .NET
filter objects a stand-in would have to answer for every selection.
"""

import pytest
from thermo_test_support import NEG_ORBI_FILE_PATH

import mascope_thermo.thermo as m_thermo
from mascope_thermo.backend import OpenTFRawBackend, open_backend
from mascope_thermo.streams import scan_streams


_FRAGMENT_SCAN = 2
_FRAGMENT_FILTER = "FTMS + p NSI Full ms2 137.0960@hcd30.00 [40.0000-160.0000]"


class _PositiveFragmentScan:
    """An ``opentfraw.RawFile`` whose second scan is a positive MS2 scan."""

    def __init__(self, raw):
        self._raw = raw

    def __getattr__(self, name):
        return getattr(self._raw, name)

    def scan_table(self):
        table = {name: list(values) for name, values in self._raw.scan_table().items()}
        row = table["scan_number"].index(_FRAGMENT_SCAN)
        table["ms_level"][row] = 2
        table["polarity"][row] = "+"
        table["filter_string"][row] = _FRAGMENT_FILTER
        table["low_mz"][row], table["high_mz"][row] = 40.0, 160.0
        return table

    def scan_filter(self, scan_number):
        if int(scan_number) == _FRAGMENT_SCAN:
            return _FRAGMENT_FILTER
        return self._raw.scan_filter(scan_number)


@pytest.fixture
def negative_ms1_positive_ms2(monkeypatch):
    monkeypatch.setenv("MASCOPE_THERMO_BACKEND", "opentfraw")
    enter = OpenTFRawBackend.__enter__

    def entered(self):
        backend = enter(self)
        backend._raw = _PositiveFragmentScan(backend._raw)
        return backend

    monkeypatch.setattr(OpenTFRawBackend, "__enter__", entered)
    return NEG_ORBI_FILE_PATH


def test_the_fixture_is_such_an_acquisition(negative_ms1_positive_ms2):
    """Guards the stand-in: one negative MS1 scan, one positive MS2 scan."""
    path = negative_ms1_positive_ms2

    assert m_thermo.get_scan_timestamps(path, polarity="-", scan_type="Ms").size == 1
    assert m_thermo.get_scan_timestamps(path, polarity="+", scan_type="Ms2").size == 1


def test_its_polarity_reads_both(negative_ms1_positive_ms2):
    """What the file is stored with, and binding makes a sample per polarity
    of (``process/bindings.py``): a ``+`` sample among them."""
    assert m_thermo.get_polarity_options(negative_ms1_positive_ms2) == "+-"


def test_its_census_has_no_positive_ms1_stream(negative_ms1_positive_ms2):
    with open_backend(negative_ms1_positive_ms2) as backend:
        streams = scan_streams(backend)

    orders = {
        (stream["signature"]["polarity"], stream["signature"]["ms_order"])
        for stream in streams
    }
    assert orders == {("-", 1), ("+", 2)}


def test_the_positive_ms1_read_finds_no_scan(negative_ms1_positive_ms2):
    """The failure matching met: the positive sample's MS1 scan times, over
    the whole file."""
    with pytest.raises(m_thermo.NoScansFoundError, match="polarity='\\+'"):
        m_thermo.get_scan_timestamps(negative_ms1_positive_ms2, polarity="+")
