"""The formula search of one target m/z.

Split out of :mod:`finder`: :func:`find_compositions` lists the formulas
whose ion lands on a target, through each ionization mechanism, from a
neutral grid's window: each read at its monoisotopic line, and with an
isotopologue floor also at its other lines.
"""

from collections.abc import Callable

from mascope_tools.composition import isotopologues, utils
from mascope_tools.composition.grid import NeutralGrid, build_neutral_grid
from mascope_tools.composition.isotope_labels import get_ionization_mech_string_list
from mascope_tools.composition.models import (
    CompositionSearchConfig,
    IonizationMechanism,
    Result,
)


def find_compositions(
    target_mz: float,
    config: CompositionSearchConfig,
    grid: NeutralGrid | None = None,
    isotopologue_floor: float | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> list[dict]:
    """Find molecular compositions whose ion lands on a target m/z.

    :param target_mz: The target m/z value for which to find compositions.
    :type target_mz: float
    :param config: Configuration parameters for the composition search.
    :type config: CompositionSearchConfig
    :param grid: A neutral grid already enumerated over a range covering this
        target, from :func:`grid.build_neutral_grid`. A caller searching many
        peaks of one spectrum builds it once and passes it here; without one a
        grid is built over this target's own windows, one per ionization
        mechanism, which is the same walk the search used to make per peak. The
        grid must have been built from an equivalent config - it carries the
        element box and the unsaturation cut. With ``isotopologue_floor`` it
        must also hold every row of :func:`isotopologues.isotopologue_windows`.
    :type grid: NeutralGrid, optional
    :param isotopologue_floor: When given, the target is also read as any other
        line of a candidate's ion - a 13C or 81Br line above the monoisotopic
        one, a labelled reagent's unlabelled remainder below it - whose abundance
        is at least this share of the ion's brightest line; 1.0 reads it as the
        brightest line alone. Such a reading carries the m/z of the line it is
        read as (``isotope_mz``), and its mass error is against that line.
        Without it the target is the monoisotopic line of every candidate,
        which is what a search walking a whole spectrum wants: there the
        isotopologues are claimed from the monoisotopic peak instead.
    :type isotopologue_floor: float, optional
    :param should_stop: Asked throughout the search, from the thread it runs in:
        once it answers True the search ends. Without it a search always runs to
        its end.
    :type should_stop: Callable[[], bool], optional
    :raises CompositionSearchStopped: When ``should_stop`` answered True.
    :return: A list of dictionaries containing composition results, at most
        ``config.max_result_rows`` of them per ionization mechanism: the
        closest monoisotopic readings, and in the room they leave the closest
        readings at another line.
    :rtype: list[dict]
    """
    ionization_mech_string_list = get_ionization_mech_string_list(config.ionizations)
    mechanisms = [utils.parse_ionization(name) for name in ionization_mech_string_list]
    mz_tolerance_da = target_mz * config.mass_range_ppm * 1e-6
    offsets = (
        None
        if isotopologue_floor is None
        else [
            isotopologues.line_offsets(config, mechanism, target_mz, isotopologue_floor)
            for mechanism in mechanisms
        ]
    )

    if grid is None:
        grid = _target_grid(
            target_mz, config, mechanisms, offsets, mz_tolerance_da, should_stop
        )
    if grid is None:
        # Only reachable when a target's own windows - each a few ppm wide -
        # overflow the row bound, which takes an element box orders of
        # magnitude wider than the API's species cap allows, or when no
        # mechanism leaves a neutral of positive mass. Nothing to search rather
        # than a wrong answer.
        return []

    all_results: list[Result] = []

    for index, ionization_mechanism in enumerate(mechanisms):
        readings, rows = _monoisotopic_readings(
            target_mz,
            mz_tolerance_da,
            ionization_mechanism,
            grid,
            config,
            should_stop,
        )
        # One cap for the mechanism, filled by the monoisotopic readings first.
        # A line reading is the weaker hypothesis - its ion's monoisotopic line
        # need not be in the spectrum at all - so it takes only the room they
        # leave, the closest first, and never the place of a compound read at
        # its own mass.
        room = config.max_result_rows - len(readings)
        if offsets is not None and room > 0:
            readings.extend(
                isotopologues.isotopologue_readings(
                    target_mz,
                    mz_tolerance_da,
                    ionization_mechanism,
                    grid,
                    offsets[index],
                    isotopologue_floor,
                    max_rows=room,
                    skip_rows=rows,
                    should_stop=should_stop,
                )
            )
        all_results.extend(readings)

    all_results.sort(key=lambda r: abs(r.composition_error_ppm))

    return [r.to_dict() for r in all_results]


def _target_grid(
    target_mz: float,
    config: CompositionSearchConfig,
    mechanisms: list[IonizationMechanism],
    offsets: list[isotopologues.LineOffsets] | None,
    tolerance_da: float,
    should_stop: Callable[[], bool] | None,
) -> NeutralGrid | None:
    """The grid over one target's own windows, through every mechanism.

    :param offsets: Each mechanism's line offsets, or None for a search that
        reads the monoisotopic line alone.
    :return: See :func:`grid.build_neutral_grid`.
    """
    windows = []
    for index, mechanism in enumerate(mechanisms):
        windows.append(_monoisotopic_window(target_mz, mechanism, tolerance_da))
        if offsets is not None:
            windows.extend(
                isotopologues.isotopologue_windows(
                    target_mz, mechanism, offsets[index], tolerance_da
                )
            )
    return build_neutral_grid(
        config,
        0.0,
        max((high for _, high in windows), default=-1.0),
        windows=windows,
        should_stop=should_stop,
    )


def _monoisotopic_window(
    target_mz: float, mechanism: IonizationMechanism, tolerance_da: float
) -> tuple[float, float]:
    """The neutral masses whose ion's monoisotopic line lands on a target.

    One window for the grid a search builds and for the rows it reads there:
    a grid narrower than the reading would answer fewer candidates, and say
    nothing. The m/z tolerance in neutral mass: twice as wide for a doubly
    charged ion, half as wide for a dimer.

    :return: ``(lowest, highest)`` neutral mass.
    """
    required_neutral_mass = mechanism.neutral_mass(target_mz)
    tolerance = mechanism.neutral_tolerance(tolerance_da)
    return required_neutral_mass - tolerance, required_neutral_mass + tolerance


def _monoisotopic_readings(
    target_mz: float,
    mz_tolerance_da: float,
    ionization_mechanism: IonizationMechanism,
    grid: NeutralGrid,
    config: CompositionSearchConfig,
    should_stop: Callable[[], bool] | None = None,
) -> tuple[list[Result], range]:
    """The compositions whose ion's monoisotopic line lands on a target.

    A multimer, a charge above one and a neutral loss read the same way: the
    neutral is ``(|z| * m/z - shift) / n`` (:meth:`IonizationMechanism.
    neutral_mass`), its ion the mechanism's ``n`` molecules with the species
    and less the loss. Such an ion is read only of a neutral that holds every
    atom the mechanism takes off, as its target ions are built; the reagent
    ion alone, of no molecule, is read only through a mechanism of one
    molecule with no loss.

    :return: The readings, and the grid rows the window held - capped or not,
        every one of them is read at its monoisotopic line.
    """
    # Neutral mass that would give the target m/z with this ionization mechanism
    required_neutral_mass = ionization_mechanism.neutral_mass(target_mz)
    whole = ionization_mechanism.multimer == 1 and not ionization_mechanism.neutral_loss

    # --- Ionization peak case: no analyte mass (neutral mass ~ 0) ---
    if whole and abs(required_neutral_mass) <= ionization_mechanism.neutral_tolerance(
        mz_tolerance_da
    ):
        ion_formula = ionization_mechanism.formula + ionization_mechanism.charge_signs
        # Signed, relative to the prediction; for an ionization peak the
        # prediction is the adduct's own m/z.
        adduct_mz = ionization_mechanism.ion_mz(0.0)
        compositions_error_ppm = (target_mz - adduct_mz) / adduct_mz * 1e6
        return [
            Result(
                formula="()",
                neutral_mass=0.0,
                composition_error_ppm=compositions_error_ppm,
                unsaturation=None,
                ion=ion_formula,
                ionization_mechanism=ionization_mechanism.mascope_notation,
                observed_mass=target_mz,
            )
        ], range(0)

    # --- Negative neutral mass case (ionization mechanism inapplicable) ---
    if required_neutral_mass <= 0:
        return [], range(0)

    # --- Regular case: the grid rows whose mass is close enough --- #
    # Ranked before the row cap applies, so a target with more readings than
    # the cap allows keeps the closest ones rather than whichever the walk
    # reached first.
    rows = grid.between(
        *_monoisotopic_window(target_mz, ionization_mechanism, mz_tolerance_da)
    )
    errors = [
        (
            abs(ionization_mechanism.ion_mz(grid.mass[row]) - target_mz),
            row,
        )
        for row in utils.until_stopped(rows, should_stop)
        if _makes_its_ion(grid.pyteomics_composition(row), ionization_mechanism)
    ]
    errors.sort()
    results = []
    for _, row in errors[: config.max_result_rows]:
        neutral_mass = float(grid.mass[row])
        ion_mz = ionization_mechanism.ion_mz(neutral_mass)
        formula = utils.to_hill_order(grid.composition(row))
        ion_formula = utils.combine_counts_and_ionization(
            grid.pyteomics_composition(row), ionization_mechanism
        )
        # (observed - predicted)/predicted, signed: the targeted matcher's
        # match_mz_error convention. Dividing by the PREDICTION (not by the
        # observation) is what makes the consumers' recovery of the predicted
        # m/z, observed / (1 + error/1e6), exact.
        error_ppm = (target_mz - ion_mz) / ion_mz * 1e6
        results.append(
            Result(
                formula=formula,
                neutral_mass=neutral_mass,
                composition_error_ppm=error_ppm,
                unsaturation=(
                    None if grid.unsaturation is None else float(grid.unsaturation[row])
                ),
                ion=ion_formula,
                ionization_mechanism=ionization_mechanism.mascope_notation,
                observed_mass=target_mz,
            )
        )
    return results, rows


def _makes_its_ion(counts: dict[str, int], mechanism: IonizationMechanism) -> bool:
    """Whether a neutral holds every atom a mechanism's ion takes off it: the
    species a mechanism removes and the neutral it loses. A simple mechanism
    is asked too: C6O6 has no hydrogen for ``[M-H]-`` to take, and its "ion"
    would be spelled C6O6-, one hydrogen off its own m/z. The empty neutral
    makes no multimer and loses nothing, so it never does."""
    if not counts:
        return False
    return all(count >= 0 for count in utils.ion_counts(counts, mechanism).values())
