"""The neutral grids a search of many peaks shares, and their mass windows.

Split out of :mod:`finder`: a spectrum's targets are walked in bands, each
with one grid from :func:`grid.build_neutral_grid` covering every target in
it (:func:`grids_for_targets`), and a target's neutral mass windows, one per
ionization mechanism.
"""

import warnings
from typing import Iterator, Sequence

import numpy as np

from mascope_tools.composition.exceptions import CompositionFinderWarning
from mascope_tools.composition.grid import (
    DEFAULT_MAX_GRID_ROWS,
    NeutralGrid,
    build_neutral_grid,
)
from mascope_tools.composition.models import (
    CompositionSearchConfig,
    IonizationMechanism,
)


#: The narrowest band worth building a shared grid for. A band this small that
#: still overflows the row bound means an element box no spectrum-wide grid can
#: hold, and the search falls back to a window per peak.
_MIN_BAND_DA = 1.0


def grids_for_targets(
    target_mzs: np.ndarray,
    config: CompositionSearchConfig,
    mechanisms: Sequence[IonizationMechanism],
    max_rows: int = DEFAULT_MAX_GRID_ROWS,
) -> Iterator[tuple[float, NeutralGrid | None]]:
    """Pair each target with a grid covering it, rebuilding as the band advances.

    The targets arrive in ascending m/z, so a band is a contiguous run of them
    and one grid answers every target until the band ends. Bands rather than one
    grid because the element box is the same everywhere but the compositions it
    allows are not: a box wide enough for a TOF's whole mass range holds millions
    of them, and only the band being searched has to be resident.

    The band width is found by halving until it fits, and the width that worked
    is the first guess for the next band - so a spectrum pays the search for its
    density once rather than at every band. A grid of None means even one band
    would not fit, and the caller searches each peak's own window instead.

    :param target_mzs: The peaks to be searched, ascending.
    :param config: The search, whose element box the grid enumerates.
    :param mechanisms: The ionization mechanisms, which decide how far a target's
        m/z is from the neutral masses that could explain it.
    :param max_rows: The row bound a single band's grid must fit inside.
    :yield: Each target with the grid that covers it.
    """
    if target_mzs.size == 0:
        return
    spectrum_end = float(target_mzs[-1])
    grid: NeutralGrid | None = None
    band_end = float("-inf")
    band_width = spectrum_end - float(target_mzs[0])
    banded = True

    for value in target_mzs:
        mz = float(value)
        if banded and mz > band_end:
            wanted_end = min(spectrum_end, mz + band_width) if band_width else mz
            grid, band_end, band_width = _grid_for_band(
                config, mechanisms, mz, max(wanted_end, mz), max_rows
            )
            if grid is None:
                banded = False
                warnings.warn(
                    "The element ranges are too wide to enumerate over this "
                    "spectrum's mass range; searching each peak separately, "
                    "which is slower.",
                    CompositionFinderWarning,
                )
        yield mz, (grid if banded else None)


def _grid_for_band(
    config: CompositionSearchConfig,
    mechanisms: Sequence[IonizationMechanism],
    band_start: float,
    band_end: float,
    max_rows: int,
) -> tuple[NeutralGrid | None, float, float]:
    """Build the widest band starting here that fits inside the row bound.

    :return: The grid, the m/z its band reaches, and the band's width - which the
        caller carries forward as the first guess for the band after it.
    """
    while True:
        # One window per mechanism rather than the span between them: a
        # doubly charged channel reads neutrals twice the band's mass, a dimer
        # half of it, and the masses between are no channel's.
        grid = build_neutral_grid(
            config,
            *neutral_mass_bounds(
                [band_start, band_end], mechanisms, config.mass_range_ppm
            ),
            max_rows=max_rows,
            windows=neutral_mass_windows(
                [band_start, band_end], mechanisms, config.mass_range_ppm
            ),
        )
        if grid is not None:
            return grid, band_end, band_end - band_start
        span = band_end - band_start
        if span <= _MIN_BAND_DA:
            return None, band_end, span
        band_end = band_start + span / 2


def neutral_mass_bounds(
    target_mzs: Sequence[float],
    mechanisms: Sequence[IonizationMechanism],
    mass_range_ppm: float,
) -> tuple[float, float]:
    """The neutral masses any of these targets could be, under any of these ions.

    The range a grid has to span to answer every one of the targets: from the
    lightest neutral any mechanism leaves of the lightest peak - the
    heaviest-adding adduct's, or a dimer's - up to the heaviest any leaves of
    the heaviest peak (:func:`neutral_mass_windows`).

    :param target_mzs: The m/z values to be searched.
    :param mechanisms: The ionization mechanisms they are searched under.
    :param mass_range_ppm: The search window, which widens the bounds by its own
        tolerance at each end.
    :return: ``(mass_min, mass_max)``; the minimum is never below zero.
    """
    windows = neutral_mass_windows(target_mzs, mechanisms, mass_range_ppm)
    if not windows:
        return (0.0, -1.0)
    return (
        max(0.0, min(low for low, _ in windows)),
        max(high for _, high in windows),
    )


def neutral_mass_windows(
    target_mzs: Sequence[float],
    mechanisms: Sequence[IonizationMechanism],
    mass_range_ppm: float,
) -> list[tuple[float, float]]:
    """The neutral masses these targets could be under each of these ions.

    One window per mechanism, from the neutral it leaves of the lightest peak
    to the one it leaves of the heaviest, each widened by the search window
    in neutral mass (:meth:`IonizationMechanism.neutral_tolerance`).

    :param target_mzs: The m/z values to be searched.
    :param mechanisms: The ionization mechanisms they are searched under.
    :param mass_range_ppm: The search window.
    :return: ``(lowest, highest)`` neutral mass per mechanism, in their order;
        empty where there are no targets or no mechanisms.
    """
    if not target_mzs or not mechanisms:
        return []
    lowest_mz, highest_mz = min(target_mzs), max(target_mzs)
    tolerance = highest_mz * mass_range_ppm * 1e-6
    return [
        (
            mechanism.neutral_mass(lowest_mz) - mechanism.neutral_tolerance(tolerance),
            mechanism.neutral_mass(highest_mz) + mechanism.neutral_tolerance(tolerance),
        )
        for mechanism in mechanisms
    ]
