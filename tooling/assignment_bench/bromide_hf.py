"""Whether a bromide source shows Br-(HF) and CF3O-, from stored peak lists.

    uv run python tooling/assignment_bench/bromide_hf.py FILESTORE [--glob '*neg_Br*']

``FILESTORE`` is a filestore's root, such as the public demo bundle's
(``$MASCOPE_PATH/.runtime/demo/<version>/snapshot/filestore``), and ``--glob``
picks its bromide files by folder name. Nothing is written and no database is
read. For each ion it prints:

- in how many files the peak list holds a peak within :data:`WINDOW_PPM` of it,
  with the median height, signal-to-noise and mass error;
- in how many files the averaged spectrum holds any signal within that
  distance. The instrument stores no point where it read nothing, so a line too
  weak for the peak list still shows here.

79Br-(HF) sits 23 ppm below the 81Br line of Br-(H2O). The width of that line
says whether the two would be one peak, and its ratio to the 79Br line how
strong it reads (mascope#2985).
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import zarr


_ELECTRON = 0.00054857990907
_MASS = {
    "H": 1.00782503207,
    "C": 12.0,
    "O": 15.99491461956,
    "F": 18.99840322,
    "79Br": 78.9183371,
    "81Br": 80.9162906,
}


def _mz(*atoms: tuple[str, int]) -> float:
    return sum(_MASS[a] * n for a, n in atoms) + _ELECTRON


#: The anions read, by the name they are printed under.
IONS = {
    "79Br-": _mz(("79Br", 1)),
    "81Br-": _mz(("81Br", 1)),
    "79Br-(H2O)": _mz(("79Br", 1), ("H", 2), ("O", 1)),
    "81Br-(H2O)": _mz(("81Br", 1), ("H", 2), ("O", 1)),
    "79Br-(HF)": _mz(("79Br", 1), ("H", 1), ("F", 1)),
    "81Br-(HF)": _mz(("81Br", 1), ("H", 1), ("F", 1)),
    "CF3O-": _mz(("C", 1), ("F", 3), ("O", 1)),
}

#: The 81Br line's height over the 79Br line's, from the natural abundances.
BR_RATIO = 0.4931 / 0.5069

#: How far from an ion a peak or a signal is read as its own, in ppm.
WINDOW_PPM = 5.0


@dataclass(frozen=True)
class File:
    """One file's peak list and averaged spectrum."""

    mz: np.ndarray
    height: np.ndarray
    snr: np.ndarray
    grid: np.ndarray
    signal: np.ndarray


def read(folder: Path) -> File:
    peaks = zarr.open_group(folder / "peak_timeseries.zarr", mode="r")
    spectra = sorted(folder.glob("sum_signal.*.zarr"))
    if not spectra:
        raise SystemExit("a file of the filestore has no averaged spectrum")
    spectrum = zarr.open_group(spectra[-1], mode="r")
    return File(
        mz=np.asarray(peaks["mz"][:]),
        height=np.asarray(peaks["sum_peak_heights"][:]),
        snr=np.asarray(peaks["signal_to_noise"][:]),
        grid=np.asarray(spectrum["mz"][:]),
        signal=np.asarray(spectrum["sum_signal"][:]),
    )


def peak_at(file: File, mz: float) -> tuple[float, float, float] | None:
    """The height, signal-to-noise and error in ppm of the peak nearest
    ``mz``; None where it is further than :data:`WINDOW_PPM`."""
    if not len(file.mz):
        return None
    i = int(np.argmin(np.abs(file.mz - mz)))
    error = (file.mz[i] - mz) / mz * 1e6
    if abs(error) > WINDOW_PPM:
        return None
    return float(file.height[i]), float(file.snr[i]), float(error)


def signal_at(file: File, mz: float) -> bool:
    """Whether the averaged spectrum holds any signal within the window."""
    near = np.abs(file.grid - mz) / mz * 1e6 <= WINDOW_PPM
    return bool((file.signal[near] > 0).any())


def width_ppm(file: File, mz: float) -> float | None:
    """The full width at half maximum of the line at ``mz``, in ppm, read
    between the spectrum's points; None where no side falls to half."""
    near = np.flatnonzero(np.abs(file.grid - mz) / mz * 1e6 <= WINDOW_PPM)
    if not len(near):
        return None
    top = int(near[np.argmax(file.signal[near])])
    half = file.signal[top] / 2.0
    if half <= 0:
        return None
    edges = []
    for way in (-1, 1):
        i = top
        while 0 <= i + way < len(file.grid) and file.signal[i + way] > half:
            i += way
        j = i + way
        if not 0 <= j < len(file.grid):
            return None
        part = (file.signal[i] - half) / (file.signal[i] - file.signal[j])
        edges.append(file.grid[i] + part * (file.grid[j] - file.grid[i]))
    return float((edges[1] - edges[0]) / mz * 1e6)


def report(files: list[File]) -> list[str]:
    """The readings over ``files``, as Markdown lines."""
    lines = [
        f"{len(files)} files; lowest peak at m/z {min(f.mz.min() for f in files):.1f}; "
        "weakest peak of a file, median "
        f"{np.median([f.height.min() for f in files]):.0f}",
        "",
        "| ion | m/z | files with a peak | height | S/N | error, ppm | "
        "files with any signal |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, mz in IONS.items():
        found = [p for f in files if (p := peak_at(f, mz)) is not None]
        cells = (
            [
                f"{np.median([p[i] for p in found]):.{d}f}"
                for i, d in enumerate((0, 1, 2))
            ]
            if found
            else ["-"] * 3
        )
        signal = sum(signal_at(f, mz) for f in files)
        lines.append(
            f"| {name} | {mz:.4f} | {len(found)} | {' | '.join(cells)} | {signal} |"
        )
    light, heavy = IONS["79Br-(H2O)"], IONS["81Br-(H2O)"]
    gap = (heavy - IONS["79Br-(HF)"]) / heavy * 1e6
    widths = [w for f in files if (w := width_ppm(f, heavy)) is not None]
    ratios = [
        b[0] / a[0]
        for f in files
        if (a := peak_at(f, light)) is not None and (b := peak_at(f, heavy)) is not None
    ]
    lines.append("")
    if widths:
        lines.append(
            f"81Br-(H2O) is {np.median(widths):.1f} ppm wide at half height; "
            f"79Br-(HF) would sit {gap:.1f} ppm below it."
        )
    if ratios:
        low, mid, high = np.percentile(ratios, [25, 50, 75])
        lines.append(
            f"81Br-(H2O) over 79Br-(H2O), {len(ratios)} files with both: median "
            f"{mid:.2f}, quartiles {low:.2f} to {high:.2f}; predicted {BR_RATIO:.2f}."
        )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("filestore", type=Path)
    parser.add_argument("--glob", default="*neg_Br*", help="the bromide files' folders")
    args = parser.parse_args(argv)
    folders = sorted(
        p.parent for p in args.filestore.glob(f"*/*/{args.glob}/peak_timeseries.zarr")
    )
    if not folders:
        print("no bromide file with a peak list there", file=sys.stderr)
        return 2
    with ThreadPoolExecutor(4) as pool:
        files = list(pool.map(read, folders))
    print("\n".join(report(files)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
