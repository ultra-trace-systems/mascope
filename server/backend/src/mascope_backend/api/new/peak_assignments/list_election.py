"""A row's rivals and other readings, and the election on the peaks the lists read.

The cap on a row's stored alternatives (:func:`cap_alternatives`); the other
readings of an ion, Stage A's and the search's
(:func:`record_stage_a_same_ion_readings`, :func:`record_same_ion_readings`);
the formula search's rivals on a list hit's peak (:func:`record_grid_rivals`);
how the search settled the peaks the lists had read
(:func:`list_readings`, :class:`ListElection`, :func:`settle_list_election`)
and the readings it displaced (:func:`reading_as_alternative`,
:func:`record_displaced_list_readings`); and the ions and neutrals a Stage A
known set holds (:func:`listed_formula_identities`, :func:`listed_ions`).

Split from ``engine``, which re-exports its public names, so
``from ...engine import settle_list_election`` keeps working. Of its six
modules this one imports ``row_sources`` alone.
"""

from collections import Counter
from dataclasses import dataclass, field

import pandas as pd

from mascope_backend.api.new.peak_assignments.cut_contenders import count_untargeted_cut
from mascope_backend.api.new.peak_assignments.row_sources import (
    _float_or_none,
    is_target_library_row,
    reference_mirror_mask,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    REFERENCE_IDENTITIES_COL,
    ROLE_M0,
    SOURCE_DATABASE,
    SOURCE_UNTARGETED,
)
from mascope_tools.composition.finder import (
    HELD_BY_LIBRARY,
    HELD_BY_LINES,
    KNOWN_DISPLACED,
    KNOWN_KEPT,
    KNOWN_RIVALS,
    ListReading,
    ReadingRivals,
)
from mascope_tools.composition.heuristic_filter import (
    element_counts,
    formula_plausibility,
    propose_same_ion_readings,
)
from mascope_tools.composition.models import (
    CompositionSearchConfig,
    HeuristicFilterConfig,
)
from mascope_tools.composition.utils import formula_identity


#: The provenance key a row carries where the cap on its stored
#: ``alternatives`` (``max_alternatives``) left a rival out: how many distinct
#: rival formulas the run competed or proposed for the peak and stores no
#: entry of. A reading of the row's own ion (``same_ion``) is no rival and is
#: not counted. Absent where the cap cut no rival. The identification level
#: (``identification_level``) reads it: a rival the row does not store is one
#: no test can be shown to have excluded.
RIVALS_PAST_CAP = "rivals_past_cap"


#: The provenance key an untargeted winner carries where the run measured its
#: formula-only shortlist (step 4.15,
#: ``alternatives_scoring.seed_shortlists``, ``rival_set``): each formula, with the
#: ion, fit and mass error of the adduct that placed it on the peak best, or
#: ``placed: False`` where no adduct of the run places it there. An empty list
#: on a winner whose shortlist held no such formula. Absent on a winner the
#: pass did not reach, so its presence is what says the shortlist was
#: measured; the identification level reads it (``identification_level``).
MEASURED_SHORTLIST = "measured_shortlist"


def cap_alternatives(
    row: dict, entries: list, max_alternatives: int | None
) -> list | None:
    """Store a row's alternatives under the cap, counting the rivals it cuts.

    Every place that writes a row's ``alternatives`` cuts the list at the run's
    ``max_alternatives``; this does the cut and adds the distinct rival
    formulas it left out to :data:`RIVALS_PAST_CAP`, so the row can say that
    its shortlist is not all stored. A formula is a rival when it is not the
    row's own, is not a reading of the row's own ion (``same_ion``) and has no
    entry left in the stored list.

    On an untargeted row it also splits the rivals it cuts into formula-only
    names and losing contenders (``cut_contenders``).

    :param row: The row, whose provenance is updated in place.
    :param entries: The alternatives in the order they rank.
    :param max_alternatives: The run's cap; 0 or None stores none.
    :return: The entries kept, or None where none is.
    """
    cap = max(int(max_alternatives or 0), 0)
    kept = list(entries[:cap])
    listed = {
        formula_identity(entry.get("assigned_formula"))
        for entry in kept
        if isinstance(entry, dict)
    }
    own = formula_identity(row.get("assigned_formula"))
    cut = (
        {
            formula_identity(entry.get("assigned_formula"))
            for entry in entries[cap:]
            if isinstance(entry, dict)
            and entry.get("assigned_formula")
            and not entry.get("same_ion")
        }
        - listed
        - {own}
    )
    if cut:
        provenance = row.get("provenance")
        if not isinstance(provenance, dict):
            provenance = {}
            row["provenance"] = provenance
        provenance[RIVALS_PAST_CAP] = int(provenance.get(RIVALS_PAST_CAP) or 0) + len(
            cut
        )
        if row.get("source") == SOURCE_UNTARGETED:
            count_untargeted_cut(provenance, entries[cap:], cut)
    return kept or None


def record_stage_a_same_ion_readings(
    assignments: list[dict],
    *,
    mechanism_id_by_notation: dict[str, str],
    search_config: CompositionSearchConfig,
    heuristics_config: HeuristicFilterConfig,
    formula_formatter=None,
    max_alternatives: int = 5,
) -> int:
    """Give each Stage A row the other readings of its ion.

    An election leaves the readings it displaced on its winner, flagged
    ``same_ion``. A Stage A row was matched rather than elected, so it arrives
    with none, and the question they answer is as open on it: the ion a list's
    formula makes through one mechanism is, to the same mass and envelope,
    another neutral's through another. This writes the family the one
    enumerator gives that ion (``heuristic_filter.propose_same_ion_readings``,
    the search's own ``same_ion_family``) the way an election's displaced
    readings are written: ahead of the row's scored rivals, and carrying the
    row's own fit and mass error, since the ion and so the measurement is the
    same.

    A rival already on the row that restates a reading - the same neutral
    through the same mechanism, which the known set can hold as a compound of
    its own - is that reading, so it is flagged and moved ahead rather than
    repeated.

    A reference list's row and a target library's row alike: the library's
    formula is the workspace's own curation (:func:`is_target_library_row`),
    which settles which reading of the ion the row is
    (``cross_channel.same_ion_question``), and the other readings are still
    what the peak's ion reads as. Only a monoisotopic row gets them, as in an
    election: an isotopologue is its owner's ion on another line.

    :param assignments: Every row built for this sample; Stage A rows are
        modified in place.
    :param mechanism_id_by_notation: The mechanisms the run searched, in the
        finder's notation, mapped to their ids.
    :param search_config: The untargeted search's configuration, whose element
        box a reading has to sit in.
    :param heuristics_config: The untargeted search's heuristic filter.
    :param formula_formatter: How the untargeted stage writes a formula.
    :param max_alternatives: Cap on stored alternatives per row.
    :return: How many Stage A rows carry at least one reading.
    """
    return record_same_ion_readings(
        [row for row in assignments if row.get("source") == SOURCE_DATABASE],
        mechanism_id_by_notation=mechanism_id_by_notation,
        search_config=search_config,
        heuristics_config=heuristics_config,
        formula_formatter=formula_formatter,
        max_alternatives=max_alternatives,
    )


def record_same_ion_readings(
    rows: list[dict],
    *,
    mechanism_id_by_notation: dict[str, str],
    search_config: CompositionSearchConfig,
    heuristics_config: HeuristicFilterConfig,
    formula_formatter=None,
    max_alternatives: int = 5,
) -> int:
    """Give each monoisotopic row the other readings of its ion: the family
    the untargeted search would have given that ion, written as an election's
    displaced readings are (:func:`record_stage_a_same_ion_readings` says how).

    Stage A's rows take it, which were matched rather than elected, and so
    does a batch decision measured on a sample and read as the search's
    row there (``pipeline``), which a search of the sample would have elected
    out of that family. Each reading carries the row's own source, as an
    election's do.

    :param rows: The rows to give a family; modified in place. An isotopologue,
        a row with no formula and one through a mechanism the run did not
        search are left as they are.
    :param mechanism_id_by_notation: The mechanisms the run searched, in the
        finder's notation, mapped to their ids.
    :param search_config: The untargeted search's configuration, whose element
        box a reading has to sit in.
    :param heuristics_config: The untargeted search's heuristic filter.
    :param formula_formatter: How the untargeted stage writes a formula.
    :param max_alternatives: Cap on stored alternatives per row.
    :return: How many rows carry at least one reading.
    """
    notation_by_id = {
        str(mechanism_id): notation
        for notation, mechanism_id in mechanism_id_by_notation.items()
    }
    format_formula = formula_formatter or (lambda formula: formula)
    rows = [
        row
        for row in rows
        if row.get("role") == ROLE_M0
        and row.get("assigned_formula")
        and str(row.get("ionization_mechanism_id")) in notation_by_id
    ]
    families = propose_same_ion_readings(
        [
            (
                str(row["assigned_formula"]),
                notation_by_id[str(row["ionization_mechanism_id"])],
            )
            for row in rows
        ],
        list(mechanism_id_by_notation),
        search_config,
        heuristics_config,
    )
    carrying = 0
    for row, family in zip(rows, families, strict=True):
        if not family:
            continue
        rivals = list(row.get("alternatives") or [])
        readings = []
        for member in family:
            mechanism_id = mechanism_id_by_notation[member["ionization_mechanism"]]
            counts = element_counts(member["formula"])
            restated = next(
                (
                    index
                    for index, rival in enumerate(rivals)
                    if str(rival.get("ionization_mechanism_id")) == str(mechanism_id)
                    and element_counts(str(rival.get("assigned_formula") or ""))
                    == counts
                ),
                None,
            )
            if restated is not None:
                readings.append({**rivals.pop(restated), "same_ion": True})
                continue
            readings.append(
                {
                    "assigned_formula": format_formula(member["formula"]),
                    "ion_formula": row.get("ion_formula"),
                    "ionization_mechanism_id": mechanism_id,
                    "isotope_label": row.get("isotope_label"),
                    "fit_score": row.get("fit_score"),
                    "mz_error_ppm": row.get("mz_error_ppm"),
                    "plausibility": round(
                        float(formula_plausibility(member["formula"])), 4
                    ),
                    "same_ion": True,
                    "source": row.get("source"),
                }
            )
        row["alternatives"] = cap_alternatives(row, readings + rivals, max_alternatives)
        carrying += 1
    return carrying


#: The provenance block a list hit carries once the formula search has been
#: asked about its peak: the grid's rivals its density counts.
GRID_RIVALS = "grid_rivals"

#: The provenance block a search row carries where it took a list hit's peak:
#: the list reading it displaced and the evidence the two were weighed on.
LIST_READING = "list_reading"

#: How much a list reading's evidence counts for against the formula search's.
#: A rival takes a list hit's peak only where its evidence (fit times
#: plausibility) exceeds twice the reading's, and then by more than a tie (the
#: plan owner's answer on step 2.5f). Measured before it was taken, it lets the
#: grid take the peaks of readings the run already held below assignability,
#: and none on which the reference commits the list's formula.
LIST_PRIOR_WEIGHT = 2.0

#: How many of those rivals a row keeps by name. The count is on the row in
#: full; the names are for a reader, as a row's alternatives are.
GRID_RIVALS_KEPT = 5


def record_grid_rivals(rows: list[dict], measured: list) -> dict:
    """Record what the formula search held against each list hit's peak.

    A list hit's rivals are measured with the rest of its peak's, in the frame
    its own reading is and at the model the run caps at, and counted there
    into its density (``rival_set.measure_rival_sets``); the grid's are among
    them, seeded beside the search's readings (``ListElection.rivals_by_peak``).
    What this records is that the search measured the peak, and what it saw
    there at its own scale: the rivals its ranking could not separate from the
    reading, by name, the reading's fit beside them, how many candidates the
    window held, whether the searched element box holds the reading's formula,
    and the rival that cleared the list's prior and still did not take the peak.
    No count of them reaches the density from here.

    :param rows: The Stage A monoisotopic rows that were measured, modified in
        place.
    :param measured: What :func:`finder.rivals_of_readings` found for each, in
        the same order; None where it could not measure a row.
    :return: What the run records: how many rows were measured, and how many
        the search named a rival against.
    """
    with_rivals = 0
    for row, found in zip(rows, measured, strict=True):
        if found is None:
            continue
        provenance = row.get("provenance")
        if not isinstance(provenance, dict):
            provenance = {}
            row["provenance"] = provenance
        provenance[GRID_RIVALS] = {
            # The search's own ranking: the rivals it named, at its scale.
            "rivals": [
                {
                    "formula": rival["formula"],
                    "ion_formula": rival["ion"],
                    "ionization_mechanism": rival["ionization_mechanism"],
                    "fit_score": round(float(rival["fit_score"]), 4),
                    "mz_error_ppm": (
                        None
                        if rival["mz_error_ppm"] is None
                        else round(float(rival["mz_error_ppm"]), 4)
                    ),
                }
                for rival in found.rivals[:GRID_RIVALS_KEPT]
            ],
            "fit_score": round(float(found.fit_score), 4),
            "grid_candidates": found.candidates,
            # The rivals only plausibility held back, which the run measures
            # into the set apart, and the ions the candidate limit left unscored.
            "fit_tied": len(found.fit_tied),
            "unscored": found.unscored,
            # Uniqueness is relative to the searched box: a formula outside it
            # only meets the rivals the box builds.
            "in_grid": found.in_grid,
            **(
                {"held_against": _held_against_record(found.held_against)}
                if found.held_against
                else {}
            ),
        }
        with_rivals += bool(found.rivals)
    return {
        "measured": sum(1 for found in measured if found is not None),
        "with_rivals": with_rivals,
    }


def _held_against_record(held: dict) -> dict:
    """The rival a list hit kept its peak against, as the row records it."""
    return {
        "formula": held["formula"],
        "ion_formula": held["ion"],
        "ionization_mechanism": held["ionization_mechanism"],
        "fit_score": round(float(held["fit_score"]), 4),
        "prior": held["prior"],
        "why": held["why"],
        "unexplained_lines": [round(float(mz), 5) for mz in held["unexplained_lines"]],
    }


def list_readings(
    stage_a_assignments: list[dict],
    peaks_df: pd.DataFrame,
    notation_by_id: dict[str, str],
) -> dict[str, ListReading]:
    """The list readings the formula search is asked about, by row id.

    Every monoisotopic Stage A row whose channel the search runs, at its peak's
    m/z as the search's own frame holds it, so the search can key the reading
    on the value it walks. A compound of the sample's own target library keeps
    its peak whatever the grid holds, and its rivals are still counted.

    :param stage_a_assignments: Stage A's rows.
    :param peaks_df: The frame the search is handed, with ``sample_peak_id``.
    :param notation_by_id: The searched mechanisms, by id.
    :return: Row id -> the reading.
    """
    mz_by_peak = dict(
        zip(
            peaks_df["sample_peak_id"].astype(str),
            peaks_df["mz"].astype(float),
            strict=True,
        )
    )
    readings: dict[str, ListReading] = {}
    for row in stage_a_assignments:
        notation = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        mz = mz_by_peak.get(str(row.get("sample_peak_id")))
        if (
            row.get("role") != ROLE_M0
            or not row.get("assigned_formula")
            or notation is None
            or mz is None
        ):
            continue
        readings[str(row["peak_assignment_id"])] = ListReading(
            mz=mz,
            formula=str(row["assigned_formula"]),
            ionization_mechanism=notation,
            mz_error_ppm=_float_or_none(row.get("mz_error_ppm")),
            keeps_peak=is_target_library_row(row),
        )
    return readings


@dataclass
class ListElection:
    """How the formula search settled the peaks the lists had read.

    :param stage_a: Stage A's rows less the list hits a rival took and their
        isotopologues; the kept hits carry the grid's rivals.
    :param matches: The search's rows less the markers of kept readings.
    :param released: The peaks a rival took, with the lines of the list hits it
        took them from, which the search's rows may now hold.
    :param displaced: Peak id -> the list hit a rival took it from, and the
        weighing.
    :param summary: What the run records under its search scope.
    :param rivals_by_peak: The grid's rivals of each kept list hit, by its
        peak, which the run measures with the hit's other rivals
        (``rival_set.named_rival_seeds``).
    :param fit_tied_by_peak: The grid's formulas each kept list hit's fit
        alone could not separate and its evidence did, by its peak
        (``finder.ReadingRivals.fit_tied``): measured into its rival set
        apart, for the identification level (``rival_set.fit_tied_seeds``).
    :param scored_by_peak: With the run option ``count_scored_rivals`` on,
        every grid formula scored beside each kept list hit, by its peak
        (``finder.ReadingRivals.scored``), which only ``rival_count`` reads.
    """

    stage_a: list[dict]
    matches: pd.DataFrame
    released: set[str]
    displaced: dict[str, tuple[dict, dict]]
    summary: dict
    rivals_by_peak: dict[str, tuple[dict, ...]] = field(default_factory=dict)
    fit_tied_by_peak: dict[str, tuple[dict, ...]] = field(default_factory=dict)
    scored_by_peak: dict[str, tuple[dict, ...]] = field(default_factory=dict)


def settle_list_election(
    stage_a_assignments: list[dict],
    matches_df: pd.DataFrame,
    readings: dict[str, ListReading],
) -> ListElection:
    """Apply what the search decided on the peaks the lists had read.

    A kept reading leaves its row as Stage A built it, with what the search
    saw on its peak recorded (:func:`record_grid_rivals`) and the grid's rivals
    handed on by peak (:attr:`ListElection.rivals_by_peak`), which the run
    measures with the row's other rivals and counts into its density there
    (``rival_set.measure_rival_sets``). The run counts
    the readings a rival cleared the prior against and still did not displace:
    for the lines it left unexplained, or because the reading is the target
    library's. A reading a rival beat leaves the ledger with its isotopologues,
    and their peaks go to the search's rows.

    :param stage_a_assignments: Stage A's rows.
    :param matches_df: The search's result, with the known-peak markers.
    :param readings: The readings the search was asked about, by row id.
    :return: The settled rows and what the run records.
    """
    row_by_id = {str(row["peak_assignment_id"]): row for row in stage_a_assignments}
    row_id_by_mz = {reading.mz: row_id for row_id, reading in readings.items()}
    kept_rows: list[dict] = []
    kept_measured: list = []
    displaced: dict[str, tuple[dict, dict]] = {}
    commits = matches_df
    if not matches_df.empty and KNOWN_KEPT in matches_df.columns:
        # A frame holds a missing value on the rows that are not markers, and
        # numpy's bool where every row is one.
        is_kept = matches_df[KNOWN_KEPT].eq(True)
        for _, result in matches_df[is_kept].iterrows():
            row = row_by_id.get(row_id_by_mz.get(float(result["mz"]), ""))
            if row is not None:
                found = result.get(KNOWN_RIVALS)
                kept_rows.append(row)
                # A reading the search could not read was not measured.
                kept_measured.append(
                    found if isinstance(found, ReadingRivals) else None
                )
        commits = matches_df[~is_kept]
    if not commits.empty and KNOWN_DISPLACED in commits.columns:
        for _, result in commits.iterrows():
            weighing = result.get(KNOWN_DISPLACED)
            if not isinstance(weighing, dict):
                continue
            row = row_by_id.get(row_id_by_mz.get(float(weighing["peak_mz"]), ""))
            if row is not None:
                displaced[str(row["sample_peak_id"])] = (row, dict(weighing))
    recorded = record_grid_rivals(kept_rows, kept_measured)
    by_peak = {
        str(row["sample_peak_id"]): found
        for row, found in zip(kept_rows, kept_measured, strict=True)
        if found is not None
    }
    held = Counter(f.held_against["why"] for f in by_peak.values() if f.held_against)
    taken_ids = {str(row["peak_assignment_id"]) for row, _ in displaced.values()}
    released = set(displaced)
    stage_a = []
    for row in stage_a_assignments:
        owner = str(row.get("owner_peak_assignment_id") or "")
        if str(row["peak_assignment_id"]) in taken_ids or owner in taken_ids:
            released.add(str(row["sample_peak_id"]))
            continue
        stage_a.append(row)
    return ListElection(
        stage_a=stage_a,
        matches=commits,
        released=released,
        displaced=displaced,
        rivals_by_peak={p: f.rivals for p, f in by_peak.items() if f.rivals},
        fit_tied_by_peak={p: f.fit_tied for p, f in by_peak.items() if f.fit_tied},
        scored_by_peak={p: f.scored for p, f in by_peak.items() if f.scored},
        summary={
            "measured": recorded["measured"] + len(displaced),
            "with_rivals": recorded["with_rivals"],
            "taken_by_rivals": len(displaced),
            "kept_by_lines": held[HELD_BY_LINES],
            "kept_by_library": held[HELD_BY_LIBRARY],
            "prior": LIST_PRIOR_WEIGHT,
        },
    )


#: On an alternative, what says it is the reading an isotopologue claim took
#: the peak from (:mod:`envelope_claims`).
DISPLACED_BY_CLAIM = "displaced_by_claim"

#: On an alternative, what says it is the list reading a rival took the peak
#: from (:func:`settle_list_election`).
DISPLACED_BY_RIVAL = "displaced_by_rival"


def reading_as_alternative(row: dict, displaced_by: str) -> dict:
    """What a row said, shaped as an alternative of the row that took its peak.

    The inspector lists it with the row's other readings, and promoting it by
    hand commits it again, with its compound.

    :param row: The row whose reading was displaced.
    :param displaced_by: What tells a reader this is the reading something took
        the peak from, rather than a rival the peak's own election considered:
        :data:`DISPLACED_BY_CLAIM` or :data:`DISPLACED_BY_RIVAL`.
    """
    provenance = row.get("provenance") or {}
    return {
        "assigned_formula": row.get("assigned_formula"),
        "ion_formula": row.get("ion_formula"),
        "ionization_mechanism_id": row.get("ionization_mechanism_id"),
        "isotope_label": row.get("isotope_label"),
        "isotope_formula": row.get("isotope_formula"),
        "target_compound_id": row.get("target_compound_id"),
        "target_ion_id": row.get("target_ion_id"),
        "fit_score": row.get("fit_score"),
        "mz_error_ppm": row.get("mz_error_ppm"),
        "plausibility": provenance.get("plausibility"),
        "source": row.get("source"),
        displaced_by: True,
        **(
            {REFERENCE_IDENTITIES_COL: provenance[REFERENCE_IDENTITIES_COL]}
            if provenance.get(REFERENCE_IDENTITIES_COL)
            else {}
        ),
    }


def record_displaced_list_readings(
    stage_b_assignments: list[dict],
    displaced: dict[str, tuple[dict, dict]],
    max_alternatives: int,
) -> int:
    """Give each search row that took a list hit's peak the reading it displaced.

    The reading goes first among the row's alternatives, and the weighing into
    :data:`LIST_READING`: the list's formula, its identities, and the evidence
    the two readings were weighed on with the prior.

    :return: How many of the taken peaks a search row holds.
    """
    holding = 0
    for assignment in stage_b_assignments:
        taken = displaced.get(str(assignment.get("sample_peak_id")))
        if taken is None or assignment.get("role") != ROLE_M0:
            continue
        row, weighing = taken
        provenance = assignment.setdefault("provenance", {})
        row_provenance = row.get("provenance") or {}
        provenance[LIST_READING] = {
            "assigned_formula": row.get("assigned_formula"),
            "ion_formula": row.get("ion_formula"),
            "source": row.get("source"),
            "target_compound_id": row.get("target_compound_id"),
            # The tier the reading's evidence gave it. The election settles on
            # the rows as Stage A built them, before any rule of the run judges
            # the ledger, so a reading the run would have held at candidate can
            # read assigned here.
            "tier": row.get("tier"),
            "evidence": round(float(weighing["evidence"]), 4),
            "fit_score": round(float(weighing["fit_score"]), 4),
            "rival_evidence": round(float(weighing["rival_evidence"]), 4),
            "prior": weighing["prior"],
            **(
                {REFERENCE_IDENTITIES_COL: row_provenance[REFERENCE_IDENTITIES_COL]}
                if row_provenance.get(REFERENCE_IDENTITIES_COL)
                else {}
            ),
        }
        assignment["alternatives"] = cap_alternatives(
            assignment,
            [
                reading_as_alternative(row, DISPLACED_BY_RIVAL),
                *(assignment.get("alternatives") or []),
            ],
            max_alternatives,
        )
        holding += 1
    return holding


def listed_formula_identities(known_isotopes_df: pd.DataFrame) -> frozenset[str]:
    """The neutrals a Stage A known set names, as :func:`formula_identity` keys.

    The target library and the reference lists the sample was read against,
    whatever channel each compound was read through: a list names a compound,
    not the channel it is seen through.

    :param known_isotopes_df: The known-isotope frame Stage A matched, with a
        ``target_compound_formula`` column; empty where no list was read.
    :return: The keys, empty for an empty frame.
    """
    if (
        known_isotopes_df.empty
        or "target_compound_formula" not in known_isotopes_df.columns
    ):
        return frozenset()
    return frozenset(
        formula_identity(formula)
        for formula in known_isotopes_df["target_compound_formula"].dropna().unique()
    )


@dataclass(frozen=True)
class ListedIon:
    """What Stage A's row for an ion of its known set says of the list.

    :ivar target_compound_id: The target library's compound, where the library
        holds the ion; None where only a reference list does.
    :ivar reference_identities: The reference lists' names for its neutral,
        which ride on the row whichever list holds the ion; None where no
        reference list names it.
    """

    target_compound_id: str | None
    reference_identities: list | None


def listed_ions(known_isotopes_df: pd.DataFrame) -> dict[tuple[str, str], ListedIon]:
    """The ions a Stage A known set holds, by neutral and channel.

    Stage A reads each list through the channels it is read through - the
    target library through the mode's own, a reference list through every
    channel the run searches - and commits an ion it matched as that list's
    row (:func:`invert_matches_to_peak_assignments`): the target library's
    names its compound, a reference list's names none, and either carries the
    reference lists' names for its neutral. A reading through a channel no
    list was read through is no list's row, though a list may still name its
    neutral (:func:`listed_formula_identities`).

    :param known_isotopes_df: The known-isotope frame Stage A matches; empty
        where no list was read. A frame that names no channel or no compound
        holds no ion.
    :return: ``(formula identity, mechanism id)`` -> what the list's row says;
        of several target compounds of one neutral, the first by id.
    """
    columns = {
        "target_compound_formula",
        "ionization_mechanism_id",
        "target_compound_id",
    }
    if known_isotopes_df.empty or not columns <= set(known_isotopes_df.columns):
        return {}
    frame = known_isotopes_df[known_isotopes_df["target_compound_formula"].notna()]
    identity = {
        formula: formula_identity(formula)
        for formula in frame["target_compound_formula"].unique()
    }
    mirror = reference_mirror_mask(frame)
    names: dict[str, list] = {}
    if mirror.any():
        for formula, identities in zip(
            frame.loc[mirror, "target_compound_formula"],
            frame.loc[mirror, REFERENCE_IDENTITIES_COL],
            strict=True,
        ):
            names.setdefault(identity[formula], identities)
    # A reference list's row carries no compound id, which is what tells the
    # two lists apart (:func:`is_target_library_row`).
    held = frame[
        ["target_compound_formula", "ionization_mechanism_id", "target_compound_id"]
    ].drop_duplicates()
    compounds: dict[tuple[str, str], str | None] = {}
    for formula, mechanism, compound in held.itertuples(index=False):
        key = (identity[formula], str(mechanism))
        library = None if pd.isna(compound) else str(compound)
        current = compounds.get(key)
        if library is not None and (current is None or library < current):
            compounds[key] = library
        else:
            compounds.setdefault(key, None)
    return {
        key: ListedIon(compound, names.get(key[0]))
        for key, compound in compounds.items()
    }
