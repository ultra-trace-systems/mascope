"""A synthetic IoniTOF acquisition in the filestore, as a conversion leaves it.

No IoniTOF file is committed beyond a small trimmed one, so the file is written
on demand, by the writer the reader's own tests use
(``libraries/ionicon/tests/ionicon_test_support.py``). Unless a test asks for
another, its calibration is ``bin = 10,000 * sqrt(m) - 20,000`` in every cycle,
so where the axis starts can be worked out by hand.
"""

import importlib.util
import json
import os
import sys
from pathlib import Path

import h5py

import mascope_file.name as m_name
from mascope_ionicon.ionitof import read_acquisition


_IONICON_TESTS_DIR = Path(__file__).resolve().parents[3] / "libraries/ionicon/tests"

#: The file's calibration record when a test asks for no other: TofDaq's mode 0,
#: ``i = p1 * sqrt(m) + p2``.
CALIBRATION = {"mode": 0, "par": [10_000.0, -20_000.0]}

#: The time bins below 10 Th, which the converter cuts: m/z 10 is at bin
#: 10,000 * sqrt(10) - 20,000 = 11,622.8, so bins 0 to 11,622 are.
CUT = 11_623


def ionicon_test_support():
    """``ionicon_test_support``, imported by path, as the library's test
    directory is not on this suite's, and under the name its own tests import it
    by, so a run spanning both suites holds one module."""
    name = "ionicon_test_support"
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(
            name, _IONICON_TESTS_DIR / f"{name}.py"
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


def write_ionitof_sample(filename: str, **options) -> str:
    """Write the acquisition and its props as the sample ``filename``.

    The props keep the file's own calibration, as the converter's record. No sum
    signal is cached: the first read of it computes it from the file.

    :param filename: The sample's stored file name.
    :param options: What to write otherwise than the writer does by default
        (``ionicon_test_support.write_ionitof_file``).
    :return: ``filename``.
    """
    path = m_name.parse_path_from_item_filename(filename)
    os.makedirs(path)
    datafile_path = ionicon_test_support().write_ionitof_file(
        os.path.join(path, "data.h5"),
        **{"cycles": 2, "calibration": tuple(CALIBRATION["par"]), **options},
    )
    with h5py.File(datafile_path, "r") as h5_file:
        mz_calibration = read_acquisition(h5_file).calibration.mz_calibration
    with open(os.path.join(path, ".props"), "w") as props:
        json.dump(
            {
                "instrument_type": "tof",
                "source_format": "ionicon_h5",
                "sample_interval": 0.1,
                "mz_calibration": {**mz_calibration, "status": "unfitted"},
            },
            props,
        )
    return filename
