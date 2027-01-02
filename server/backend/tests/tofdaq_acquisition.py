"""A writer of synthetic TofDaq files that convert.

No TofDaq file is committed, so a test that converts one writes it: everything
``H5Processor`` and the TOFWERK reader take from a file is in it.
"""

import os
from datetime import UTC, datetime

import h5py
import numpy as np

from mascope_tofwerk.calibration import tof_to_mass


#: Extractions summed into one spectrum, and their period [ns]: a spectrum
#: takes half a second.
EXTRACTIONS = 10_000
TOF_PERIOD_NS = 50_000.0
#: What one ion gives in the detector [mV ns].
SINGLE_ION_SIGNAL = 2.5

DEFAULT_START = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
_FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=UTC)


def write_tofdaq_file(
    path: str | os.PathLike,
    spectra: np.ndarray,
    *,
    calibration: tuple[float, float] = (10_000.0, -20_000.0),
    sample_interval_ns: float = 0.1,
    scan_s: float = 1.0,
    start: datetime = DEFAULT_START,
    utc_offset_h: float = 2.0,
    ion_mode: str = "positive",
    ptr: bool = False,
) -> str:
    """Write a TofDaq file.

    :param path: Where to write it.
    :param spectra: What the reader is to give back for each scan [ions/s per
        sample], scans x samples.
    :param calibration: ``(a, b)`` of ``sample = a * sqrt(m) + b``.
    :param sample_interval_ns: The time between two samples.
    :param scan_s: The time between two scans.
    :param start: The acquisition's start, an aware datetime.
    :param utc_offset_h: ``LocalTimeOffsetToUTC``: local time = UTC + offset.
    :param ion_mode: ``IonMode``, as TofDaq writes it.
    :param ptr: Whether it has the trace groups of Ionicon's PTR module beside
        TofDaq's own data (``docs/dev/ptr_tof_support.md``, section 2.7).
    :return: The path.
    """
    scans, samples = spectra.shape
    # mascope_tofwerk.tofwerk.get_conversion_coefficient, the other way round
    ions_per_mv = (
        (sample_interval_ns * 1e-9)
        / (TOF_PERIOD_NS * 1e-9)
        / (SINGLE_ION_SIGNAL * 1e-9)
        / EXTRACTIONS
    )
    signal_mv = (spectra / ions_per_mv).astype(np.float32)
    with h5py.File(path, "w") as h5_file:
        h5_file.attrs["Configuration File"] = b"synthetic.ini"
        h5_file.attrs["IonMode"] = ion_mode.encode()
        h5_file.attrs["NbrWaveforms"] = np.array([EXTRACTIONS], dtype=np.int32)
        full = h5_file.create_group("FullSpectra")
        full.create_dataset("TofData", data=signal_mv.reshape(scans, 1, 1, samples))
        full.create_dataset("SumSpectrum", data=signal_mv.sum(axis=0, dtype=float))
        axis = tof_to_mass(np.arange(float(samples)), 0, list(calibration))
        full.create_dataset("MassAxis", data=np.asarray(axis, dtype=np.float32))
        full.attrs["SampleInterval"] = np.array([sample_interval_ns * 1e-9])
        full.attrs["Single Ion Signal"] = np.array([SINGLE_ION_SIGNAL])
        full.attrs["MassCalibMode"] = np.array([0], dtype=np.int32)
        full.attrs["MassCalibration nbrParameters"] = np.array([2], dtype=np.int32)
        for i, parameter in enumerate(calibration):
            full.attrs[f"MassCalibration p{i + 1}"] = np.array([parameter])
        timing = h5_file.create_group("TimingData")
        timing.create_dataset("BufTimes", data=scan_s * np.arange(scans)[:, np.newaxis])
        timing.attrs["TofPeriod"] = np.array([TOF_PERIOD_NS])
        ticks = (start - _FILETIME_EPOCH).total_seconds() * 1e7
        timing.attrs["AcquisitionTimeZero"] = np.array([ticks])
        timing.attrs["LocalTimeOffsetToUTC"] = np.array([utc_offset_h])
        if ptr:
            _write_ptr_traces(h5_file, scans)
    return str(path)


def _write_ptr_traces(h5_file, scans: int) -> None:
    """The groups Ionicon's PTR module adds through TofDaq, with a few of their
    traces."""
    for group, traces in {
        "PTR-Reaction": ("p-Drift[mbar]", "Udrift[V]"),
        "PTR-Instrument": ("T-Drift",),
    }.items():
        traces_group = h5_file.create_group(f"AddTraces/{group}")
        data = np.full((scans, 1, len(traces)), 2.3, dtype=np.float32)
        traces_group.create_dataset("TwData", data=data)
        traces_group.create_dataset(
            "TwInfo", data=np.array([name.encode() for name in traces])
        )
