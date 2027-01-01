"""
A TOF sample file on disk for the calibration audit tests.

A plain module rather than conftest.py content, so the tests can import it
(see ``calibration_test_support``).

The file's peaks sit at the TOF index a known mode-0 axis gives each of a few
negative-ion calibrants, and its stored axis is that one moved by a few ppm,
as a file the node has not fitted yet reads.
"""

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

import mascope_file.name as m_name
from mascope_backend.api.controllers.calibration.lib import (
    tof_calibration_audit as audit,
)
from mascope_backend.api.models.calibration.calibration_pydantic_model import (
    CalibrationFitParams,
    TofCalibrationParams,
)
from mascope_backend.db import IonizationMechanism
from mascope_tofwerk.calibration import tof_to_mass


FILENAME = "AuditTof_2026.10.20_12h00m00s_audit"

#: The axis the peaks were placed by: ``i = p1 * sqrt(m) + p2``.
TRUE_FIT = {"mode": 0, "par": [10850.0, -18500.0]}
#: The axis the file carries: the true one read 6 ppm low.
STORED_FIT = {"mode": 0, "par": [10850.0 * (1 + 3e-6), -18500.0]}


def axis_off(ppm: float) -> dict:
    """The true axis read ``ppm`` off at every m/z, as a drifted acquisition
    axis reads: a mode-0 m/z goes with ``1 / p1 ** 2``, so a p1 smaller by
    half of ``ppm`` reads every peak ``ppm`` high."""
    p1, p2 = TRUE_FIT["par"]
    return {"mode": 0, "par": [p1 / np.sqrt(1 + ppm * 1e-6), p2]}


RADICAL_ANION = IonizationMechanism(
    ionization_mechanism_id="radical-",
    ionization_mechanism="[M]-.",
    ionization_mechanism_polarity="-",
)

#: Five lines in all: NO3-, NO3-.HNO3, NO3-.(HNO3)2 and both bromide lines.
CALIBRANTS = ["NO3", "HN2O6", "H2N3O9", "Br"]
#: Two more, which take a set past five matches: HSO4- and HSO4-.H2SO4.
MORE_CALIBRANTS = ["HSO4", "H3S2O8"]

N_SCANS = 4


def isotopes(formulas=CALIBRANTS):
    """The calibrants' isotopes, as an audit set holds them."""
    return audit.isotopes_of(formulas, [RADICAL_ANION])


def params(**update) -> CalibrationFitParams:
    """The node's TOF parameters for a negative mode."""
    return CalibrationFitParams(
        calibration_collection_id="collection",
        ionization_mechanism_ids=[RADICAL_ANION.ionization_mechanism_id],
        polarity="-",
        **TofCalibrationParams().model_dump(),
    ).model_copy(update=update)


def resolution(mz):
    """A resolving power of 30,000 everywhere: one FWHM is 33 ppm, so a peak
    50 ppm from a calibrant is a neighbour of its own inside the refine
    window, and one 20 ppm from it overlaps it."""
    return np.full_like(np.asarray(mz, dtype=np.float64), 30000.0)


def tof_of(mz: float, fit: dict = TRUE_FIT) -> float:
    """The TOF index a mode-0 fit puts an m/z at."""
    p1, p2 = fit["par"]
    return p1 * np.sqrt(mz) + p2


def write_file(
    root,
    peaks: list[dict],
    *,
    sparsity: bool = True,
    record: dict | None = None,
    filename: str = FILENAME,
    stored: dict = STORED_FIT,
) -> str:
    """Write a TOF sample file whose store holds these peaks.

    :param root: The filestore
    :param peaks: One dict per peak: ``mz`` (exact, placed by
        :data:`TRUE_FIT`), and optionally ``ppm`` (how far off it sits),
        ``area`` (its mean peak area), ``height`` (its mean peak height, a
        tenth of its area unless given), ``snr``, ``polarity``, ``weak``,
        ``satellite``, ``computed`` (whether the store holds its timeseries).
    :param sparsity: Whether the store has the ``sparsity`` variable, which
        stores written before it existed lack
    :param record: The stored calibration record; ``stored`` when None
    :param filename: The file's name, which places it in the filestore
    :param stored: The axis the store's m/z are read on (:func:`axis_off`)
    :return: The file's name
    """
    path = os.path.join(root, *_relative_path(filename))
    os.makedirs(path, exist_ok=True)
    peaks = sorted(peaks, key=lambda peak: peak["mz"])
    tof = np.array(
        [tof_of(peak["mz"] * (1 + peak.get("ppm", 0.0) * 1e-6)) for peak in peaks]
    )
    mz = np.asarray(tof_to_mass(tof, stored["mode"], stored["par"]))
    area = np.array([peak.get("area", 100.0) for peak in peaks])
    height = np.array(
        [peak.get("height", peak.get("area", 100.0) / 10) for peak in peaks]
    )
    computed = np.array([peak.get("computed", True) for peak in peaks])
    times = np.arange(N_SCANS, dtype=np.float64)
    areas = np.where(computed[:, None], area[:, None], np.nan) * np.ones(N_SCANS)
    data_vars = {
        "peak_areas": (("mz", "time"), areas),
        "peak_heights": (
            ("mz", "time"),
            np.where(computed[:, None], height[:, None], np.nan) * np.ones(N_SCANS),
        ),
        "sum_peak_areas": ("mz", area * N_SCANS),
        "sum_peak_heights": ("mz", height * N_SCANS),
        "signal_to_noise": ("mz", np.array([p.get("snr", 50.0) for p in peaks])),
        "polarity": ("mz", np.array([p.get("polarity", "-") for p in peaks])),
        "is_weak": ("mz", np.array([p.get("weak", False) for p in peaks])),
        "is_satellite": ("mz", np.array([p.get("satellite", False) for p in peaks])),
        "is_timeseries_computed": ("mz", computed),
        "peak_id": ("mz", np.array([f"p{i}" for i in range(len(peaks))])),
    }
    if sparsity:
        data_vars["sparsity"] = ("mz", np.zeros(len(peaks)))
    xr.Dataset(data_vars, coords={"mz": mz, "tof": ("mz", tof), "time": times}).to_zarr(
        os.path.join(path, "peak_timeseries.zarr"), mode="w", consolidated=True
    )
    xr.Dataset(
        {"signal": (("mz", "time"), np.ones((8, N_SCANS)))},
        coords={"mz": np.linspace(10.0, 300.0, 8), "time": times},
    ).to_zarr(os.path.join(path, "signal.zarr"), mode="w", consolidated=True)
    with open(os.path.join(path, ".props"), "w") as props:
        json.dump(
            {
                "instrument_type": "tof",
                "polarity": "-",
                "mz_calibration": record if record is not None else stored,
            },
            props,
        )
    return filename


def _relative_path(filename: str = FILENAME) -> list[str]:
    return [
        m_name.get_instrument_name(filename),
        m_name.timestamp_from_filename(filename).strftime("%Y.%m.%d"),
        filename,
    ]


def calibrant_peaks(formulas=CALIBRANTS, off: dict | None = None) -> list[dict]:
    """One peak per calibrant line, each where the true axis puts it.

    :param off: How far some lines sit off it, in ppm, by their exact m/z
        rounded to whole Th
    """
    off = off or {}
    lines = isotopes(formulas)
    lines = lines[lines.relative_abundance >= 0.15]
    return [{"mz": float(mz), "ppm": off.get(round(mz), 0.0)} for mz in lines.mz]


#: A bromide set: Br-, BrH2O-, Br2- and Br3-, nine lines at the abundance
#: floor or above (Br3-'s two outer lines are below it).
BROMIDE = ["Br", "H2OBr", "Br2", "Br3"]

#: A bromide file of B1 from a weeks-long spell in which Br2- and Br3- had
#: all but gone (MAS-1810), each peak as the line it sits beside (its m/z to
#: 3 decimals), how far off that line the file's axis reads it in ppm, its
#: intensity and its S/N. Br- and BrH2O- agree on an axis; Br2- and Br3- have
#: faint peaks only, whose other lines are missing at their offsets (Br2-'s
#: 161.833 line has no peak at all) or, for Br3-, 21 ppm apart.
FADED_BROMIDE = [
    (78.919, 91.0, 18900.0, 9630.0),
    (80.917, 89.8, 18200.0, 11715.0),
    (96.929, 70.9, 11600.0, 6493.0),
    (98.927, 68.9, 11500.0, 7297.0),
    (157.837, 206.4, 0.078, 16.0),
    (159.835, 495.2, 0.846, 169.0),
    (159.835, 261.6, 0.114, 23.0),
    (238.754, 209.8, 3.15, 95.0),
    (240.751, 188.6, 2.67, 95.0),
    (240.751, 353.3, 1.89, 71.0),
]

#: A good bromide file of the same TOF, as :data:`FADED_BROMIDE` gives one:
#: Br- and BrH2O- on one axis, and Br2-'s 157.837 line beside them at S/N
#: 401 with no 159.835 line. The intensities of Br- and BrH2O- are the faded
#: file's.
GOOD_BROMIDE = [
    (78.919, 71.3, 18900.0, 9630.0),
    (80.917, 69.7, 18200.0, 11715.0),
    (96.929, 56.3, 11600.0, 6493.0),
    (98.927, 54.1, 11500.0, 7297.0),
    (157.837, 36.7, 40.0, 401.0),
]


def bromide_peaks(rows) -> list[dict]:
    """Peaks for :func:`write_file`, placed by the ppm each sits off its
    line on the axis the file is written with.

    :param rows: ``(line, ppm, intensity, snr)`` each, as
        :data:`FADED_BROMIDE` holds them; a line is named by its m/z to 3
        decimals.
    """
    lines = isotopes(BROMIDE)
    lines = lines[lines.relative_abundance >= 0.15].mz.to_numpy()

    def exact(mz: float) -> float:
        return float(lines[np.argmin(np.abs(lines - mz))])

    # Placed by their m/z, as the file is written in the order of the peaks'
    return [
        {"mz": exact(mz) * (1 + ppm * 1e-6), "area": area, "snr": snr}
        for mz, ppm, area, snr in rows
    ]


def bent_axis(p3: float) -> list[float]:
    """The mode-2 axis at this p3 closest to :data:`TRUE_FIT`, as parameters.

    Its p1 and p2 are the least-squares fit of the true axis' index over 50
    to 250 Th, so the two part by the bend alone: a p3 of 0.49997 leaves a
    bow of about 3 ppm across the calibrants under mode 0.
    """
    grid = np.linspace(50.0, 250.0, 200)
    design = np.vstack([grid**p3, np.ones_like(grid)]).T
    (p1, p2), *_ = np.linalg.lstsq(design, tof_of(grid), rcond=None)
    return [float(p1), float(p2), p3]


def bent_peaks(
    formulas=CALIBRANTS, axis: list[float] | None = None, off: dict | None = None
) -> list[dict]:
    """One peak per calibrant line, each at the index a mode-2 axis gives it.

    :param axis: Mode-2 parameters (:func:`bent_axis`); :data:`TRUE_FIT` if
        None
    :param off: How far some lines sit off that axis, in ppm, by their exact
        m/z rounded to whole Th
    """
    off = dict(off or {})
    if axis is not None:
        p1, p2, p3 = axis
        for peak in calibrant_peaks(formulas):
            mz = peak["mz"]
            on_true = tof_to_mass(p1 * mz**p3 + p2, 0, TRUE_FIT["par"])
            off[round(mz)] = off.get(round(mz), 0.0) + (on_true / mz - 1) * 1e6
    return calibrant_peaks(formulas, off=off)


def snapshot(root) -> dict:
    """Every file under the filestore, with its size and modification time."""
    found = {}
    for directory, _, files in os.walk(root):
        for name in files:
            full = os.path.join(directory, name)
            stat = os.stat(full)
            found[os.path.relpath(full, root)] = (stat.st_size, stat.st_mtime_ns)
    return found


# --- Real specimens ---

#: The derived fixtures of real TOF files, one per reagent class (MAS-191):
#: what the node reads near each calibrant, and the fit it made.
SPECIMEN_DIR = (
    Path(__file__).resolve().parents[6] / "libraries" / "tofwerk" / "tests" / "data"
)
SPECIMENS = ("bromide", "nitrate", "propylamine")


def specimen(kind: str) -> dict:
    """The fixture of one reagent class (``SPECIMEN_DIR``'s README)."""
    with open(SPECIMEN_DIR / f"tof_specimen_{kind}.json") as fixture:
        return json.load(fixture)


def specimen_isotopes(found: dict) -> pd.DataFrame:
    """The specimen's calibrants, as an audit set holds them.

    Its ions are told apart by their formula, which is what the database's
    ids stand for.
    """
    return pd.DataFrame(
        [
            {
                "target_isotope_id": f"{line['isotope']} {line['mz']:.6f}",
                "target_ion_id": line["ion"],
                "mz": line["mz"],
                "relative_abundance": line["relative_abundance"],
                "resolution": "LOW",
                "target_isotope_formula": line["isotope"],
                "target_ion_formula": line["ion"],
                "ion_label": f"{line['ion']} {line['mz']:.4f}",
            }
            for line in found["calibrants"]
        ]
    )


def specimen_params(found: dict) -> CalibrationFitParams:
    """The node's TOF parameters for the specimen's polarity: its defaults,
    which the specimen was fitted with."""
    return CalibrationFitParams(
        calibration_collection_id="collection",
        ionization_mechanism_ids=[RADICAL_ANION.ionization_mechanism_id],
        polarity=found["polarity"],
        **TofCalibrationParams().model_dump(),
    )


def specimen_resolution(found: dict):
    """The resolving power the instrument function gave each of its peaks."""
    mz = np.array([peak["mz"] for peak in found["peaks"]])
    power = np.array([peak["resolution"] for peak in found["peaks"]])

    def resolution(at):
        return np.interp(np.asarray(at, dtype=np.float64), mz, power)

    return resolution


def write_specimen(root, found: dict, filename: str = FILENAME) -> str:
    """Write a TOF sample file whose store holds the specimen's peaks.

    The peaks keep their TOF index and their m/z on the acquisition axis,
    which the file carries as its record, so the node reads the file as it
    did before its first fit. A peak's area is the same in every scan: its
    mean over the scans, which is what the node ranks candidates by.

    :return: The file's name
    """
    path = os.path.join(root, *_relative_path(filename))
    os.makedirs(path, exist_ok=True)
    peaks = found["peaks"]
    area = np.array([peak["area"] for peak in peaks], dtype=np.float64)
    times = np.arange(N_SCANS, dtype=np.float64)
    data_vars = {
        "peak_areas": (("mz", "time"), area[:, None] * np.ones(N_SCANS)),
        "peak_heights": (
            ("mz", "time"),
            np.array([p["sum_height"] for p in peaks])[:, None]
            * np.ones(N_SCANS)
            / N_SCANS,
        ),
        "sum_peak_areas": ("mz", np.array([p["sum_area"] for p in peaks])),
        "sum_peak_heights": ("mz", np.array([p["sum_height"] for p in peaks])),
        "signal_to_noise": ("mz", np.array([p["snr"] for p in peaks])),
        "polarity": ("mz", np.array([p["polarity"] for p in peaks])),
        "is_weak": ("mz", np.array([p["weak"] for p in peaks])),
        "is_satellite": ("mz", np.array([p["satellite"] for p in peaks])),
        "is_timeseries_computed": ("mz", np.ones(len(peaks), dtype=bool)),
        "peak_id": ("mz", np.array([f"p{i}" for i in range(len(peaks))])),
        "sparsity": ("mz", np.zeros(len(peaks))),
    }
    coords = {
        "mz": np.array([peak["mz"] for peak in peaks]),
        "tof": ("mz", np.array([peak["tof"] for peak in peaks])),
        "time": times,
    }
    xr.Dataset(data_vars, coords=coords).to_zarr(
        os.path.join(path, "peak_timeseries.zarr"), mode="w", consolidated=True
    )
    xr.Dataset(
        {"signal": (("mz", "time"), np.ones((8, N_SCANS)))},
        coords={"mz": np.linspace(10.0, 600.0, 8), "time": times},
    ).to_zarr(os.path.join(path, "signal.zarr"), mode="w", consolidated=True)
    with open(os.path.join(path, ".props"), "w") as props:
        json.dump(
            {
                "instrument_type": "tof",
                "polarity": found["polarity"],
                "mz_calibration": found["axis"],
            },
            props,
        )
    return filename
