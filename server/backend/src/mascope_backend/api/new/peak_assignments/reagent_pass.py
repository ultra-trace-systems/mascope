"""The reagent pre-pass: the peaks the source made, taken out before the stages.

A chemical-ionization source is loud on its own account. Its reagent ion
clusters with itself, with water, and with the acid it sheds, and those ions are
the brightest things in the spectrum - the top ten peaks of every sample on the
gate, most of the total signal. None of them is sample chemistry.

Left alone they do one of two harmful things. They sit in the residual, where
they make the unexplained signal look like a measurement problem rather than a
known source background. Or, worse, a stage reads one of them as an analyte:
a reagent cluster has a perfectly ordinary elemental composition, so an
untargeted search will happily fit a neutral to it and commit a phantom that
then dominates the assigned signal. The reference engine hit exactly that -
its bright urea reagent ions came back as ammonium-adduct analytes - and had
to add a merge-level guard to strip them again afterwards.

So the library runs FIRST, before either stage sees the peak list, and the peaks
it claims are removed from both stages' inputs. That ordering is what makes the
claim stick: there is no lock to fight over, because nothing downstream is ever
offered the peak. The cost of the ordering is that a curated target compound
whose exact mass coincides with a reagent cluster would lose - which is why
membership of the library is drawn as narrowly as it is (see
``mascope_tools.composition.reagents``): every atom of a library ion comes from
the reagent, the solvent or the instrument background, and a cluster of the
reagent with anything the sample supplied is deliberately left out, because that
ion IS the analyte's adduct channel.

Membership is only half of what keeps the claim honest; the other half is the
mass a claim is made against. It is not a fixed tolerance around the library's
own number: the source's base ions are found first and say where THIS spectrum
puts the reagent's masses, and every other rung is claimed at the instrument's
own precision against a mass they have corrected. Without that a window wide
enough to absorb a real miscalibration is also wide enough to absorb the
neighbouring analyte, and on the gate it did exactly that - see
:func:`mascope_tools.composition.reagents.match_reagent_clusters`.

What a reagent row claims, and what it does not: it names the ion formula, which
is known exactly, and it names no ``assigned_formula``, because there is no
analyte. That is the whole point rather than a gap in the data - a row with no
assigned formula votes on no consensus, weighs on no tier, and is counted as
explained by its role. The tier is 'unassigned' for the same reason, and means
what it says: no analyte was assigned to this peak. The role is what says the
peak is accounted for.

An ion's isotope lines are one ion, as an analyte's are one compound: each line
the pass claims beside an ion's monoisotopic peak names that peak's row as its
owner, so a ledger folds the lines under the ion the way it folds an analyte's
isotopologues under its M0. The lines keep the reagent role - being owned is
what makes them a family, not what makes them an analyte's.

The library holds more than the reagent's own ladder: the ions a source makes
of the air it ionizes and the calibrant beam an Orbitrap's internal-calibration
source runs, each ion carrying its family and the literature that names it -
or, for the few no work found names, what shows it - which the row records so
a reader can check the claim against a paper. Beside them the pass climbs the
source's ladders, the clusters it builds of its solvent vapour and its
reagent's water ladder, whose rungs are claimed on the ladder's own shape
(:func:`claim_ladder_peaks`). A last family is claimed after the stages rather
than before them: the fragments a source makes of an analyte, which only the
analyte's own commit licenses (:func:`claim_fragments`).

A file's claim can also take its batch's word. Where the batch pooled a library
ion's evidence over its files and decided it present (step 4.2h,
``batch_known_species``), the pass claims the ion on the file's corrected mass
even where the file's own floor or ladder would not (:func:`claim_batch_species`),
and the row names the batch's decision as its reason. The batch's own claim on
the files it has already folded writes the same row over the reading a file's
run made (:func:`batch_species_row`). So does its water ladder: where the
batch's own series passes a rung of a reagent ion's water ladder in an
acquisition segment (step 4.2j, ``batch_water_ladder``), the files of that
segment read the rung's peak as the reagent's ion (:func:`water_rung_row`), and
a file's next run, or the fold of a file acquired in that segment, claims the
rung on the same word (:func:`claim_batch_species`, MAS-985).

A claim on the batch's word is wider than the file's own: a rung the grammar
builds, a library ion with no height floor. So a run matches it here but
claims it only after Stage A and the search, on what they read of the peak,
by the keep rules the batch's own claims take a member by
(``batch_decisions.claim_source_ions``, MAS-1089): the cost of the ordering
above is the file's own claims' alone.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import pandas as pd

from mascope_backend.api.new.peak_assignments.config import MAX_ALTERNATIVES_CEILING
from mascope_backend.api.new.peak_assignments.cross_channel import same_ion_readings
from mascope_backend.api.new.peak_assignments.engine import (
    DISPLACED_BY_CLAIM,
    is_target_library_row,
    reading_as_alternative,
    shows_molecule,
)
from mascope_backend.api.new.peak_assignments.mass_gate import is_committed
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ISO_CHILD,
    ROLE_M0,
    ROLE_REAGENT,
    SOURCE_REAGENT,
)
from mascope_backend.api.new.peak_assignments.tiers import TIER_UNASSIGNED
from mascope_backend.db.id import gen_id
from mascope_tools.composition.reagents import (
    FAMILY_FRAGMENT,
    FAMILY_REAGENT,
    KIND_CLUSTER,
    KIND_FRAGMENT,
    FragmentIon,
    FragmentLadder,
    IonLadder,
    ReagentCalibration,
    ReagentCluster,
    ReagentHit,
    fragment_ladders,
    ion_ladders,
    match_batch_species,
    match_ion_ladders,
    match_reagent_clusters,
    reagent_library,
)
from mascope_tools.composition.utils import formula_identity


__all__ = [
    "REASON_BATCH_KNOWN_SPECIES",
    "REASON_BATCH_WATER_LADDER",
    "BatchSpecies",
    "FragmentClaims",
    "batch_species_from",
    "library_ion",
    "batch_species_row",
    "read_as",
    "record_displaced",
    "build_reagent_assignments",
    "claim_batch_species",
    "claim_fragments",
    "claim_ladder_peaks",
    "claim_reagent_peaks",
    "fragment_ladders_for",
    "ion_ladders_for",
    "reagent_library_for",
    "water_rung_row",
]


def reagent_library_for(profile_name: str) -> tuple[ReagentCluster, ...]:
    """The cluster library a resolved profile's source makes.

    A thin pass-through, kept so the backend names the library in one place and
    a caller does not have to know that the table is keyed on the profile name.

    :param profile_name: The resolved profile's name.
    :return: Its reagent ions, empty when the profile has no single reagent.
    """
    return reagent_library(profile_name)


def ion_ladders_for(profile_name: str) -> tuple[IonLadder, ...]:
    """The ladders a resolved profile's source climbs: its solvents' clusters
    and its reagent's water ladder.

    A pass-through for the same reason :func:`reagent_library_for` is one.

    :param profile_name: The resolved profile's name.
    :return: Its ladders, empty when it names none.
    """
    return ion_ladders(profile_name)


def fragment_ladders_for(profile_name: str) -> tuple[FragmentLadder, ...]:
    """The analytes a resolved profile's source breaks, and what into.

    A pass-through for the same reason :func:`reagent_library_for` is one.

    :param profile_name: The resolved profile's name.
    :return: Its fragment ladders, empty when it names none.
    """
    return fragment_ladders(profile_name)


def _signed_ion(formula: str, charge: int) -> str:
    """An ion's formula written with its charge, as an analyte row spells its ion.

    The library holds compositions with the charge apart (``"Br"``, -1); a row
    that showed that bare would read as a neutral atom or molecule, where an
    analyte row beside it reads ``"CHBr4-"``.

    :param formula: The ion's composition, charge excluded.
    :param charge: Its charge.
    :return: The composition followed by one sign per unit of charge.
    """
    return formula + ("+" * charge if charge > 0 else "-" * -charge)


def _provenance(hit: ReagentHit, batch: BatchSpecies | None = None) -> dict:
    """What a reagent row records about why it was claimed.

    The ion's family and the literature that names it travel with every row, so
    a reader checks a claim against a paper rather than against the table.

    :param batch: Where the file claimed the ion on its batch's word
        (:func:`claim_batch_species`), the batch's decision and why it is the
        batch's: a known species decided present, or a rung its water ladder
        passed in the sample's segment; None otherwise.
    """
    record: dict = {
        "reagent": {
            "ion": hit.cluster.label,
            "kind": hit.cluster.kind,
            "family": hit.cluster.family,
            "references": list(hit.cluster.references),
            "mz": round(hit.cluster.mz, 5),
        }
    }
    if hit.cluster.observed:
        # No work names this ion; the row says what shows it instead.
        record["reagent"]["observed"] = hit.cluster.observed
    if hit.cluster.shows_molecule:
        # The ion may come from the sample too: the row says which molecule it
        # shows, and the claim stays the source's.
        record["reagent"]["shows_molecule"] = hit.cluster.shows_molecule
    if hit.is_isotopologue and hit.predicted_relative is not None:
        # The isotopologue's share of its cluster's monoisotopic peak, so a reader
        # can check the claim against the peak's own height. Which cluster it
        # belongs to is already in `ion` above, and which line of that cluster
        # is in the row's `isotope_label`.
        record["reagent"]["predicted_relative"] = round(hit.predicted_relative, 5)
    if hit.ladder is not None:
        # A rung is claimed on its ladder, and the row says on what: the ion
        # the ladder grew from, the rung below and the step, and the molecules
        # the rung's ion also reads as, which it displaced.
        record["reagent"]["ladder"] = dict(hit.ladder)
    if batch is not None:
        record["reagent"]["reason"] = batch.reason
        record["reagent"][batch.reason] = dict(batch.record)
    return record


def build_reagent_assignments(
    hits: list[ReagentHit],
    peaks_df: pd.DataFrame,
    sample_item_id: str,
    peak_assignment_run_id: str,
    batch: dict[str, BatchSpecies] | None = None,
) -> list[dict]:
    """Turn claimed peaks into ledger rows.

    An isotope line names its ion's monoisotopic row as its owner, and carries
    how far its height sits from the envelope's prediction the way an analyte's
    isotopologue does (``abundance_error``, the observed share of the
    monoisotopic peak over the predicted one, less one), so the line reads
    against its prediction wherever an isotopologue is read. A line whose
    monoisotopic hit is not among ``hits`` stays a row of its own.

    :param hits: The claims, from :func:`claim_reagent_peaks`.
    :param peaks_df: The frame the hits' positions index into, positionally.
    :param sample_item_id: The sample these rows belong to.
    :param peak_assignment_run_id: The run they belong to.
    :param batch: Ion formula -> the batch's decision, for the ions the file
        claimed on its batch's word (:func:`claim_batch_species`); their rows,
        lines included, record it and why it is the batch's as their reason.
    :return: One row per claimed peak.
    """
    batch = batch or {}
    peak_ids = peaks_df["sample_peak_id"].to_numpy()
    ids = [gen_id(32) for _ in hits]
    monoisotopic = {
        hit.index: (row_id, hit)
        for row_id, hit in zip(ids, hits, strict=True)
        if not hit.is_isotopologue
    }
    rows = []
    for row_id, hit in zip(ids, hits, strict=True):
        owner_id, owner = monoisotopic.get(hit.parent_index, (None, None))
        rows.append(
            {
                "peak_assignment_id": row_id,
                "peak_assignment_run_id": peak_assignment_run_id,
                "sample_item_id": sample_item_id,
                "sample_peak_id": str(peak_ids[hit.index]),
                "sample_peak_mz": float(hit.mz),
                "sample_peak_intensity": float(hit.intensity),
                "sample_peak_tof": None,
                "role": ROLE_REAGENT,
                # No analyte was assigned to this peak, and none should be
                # inferred from the ion formula: the ion is the source's, not
                # the sample's.
                "assigned_formula": None,
                "ion_formula": _signed_ion(hit.cluster.formula, hit.cluster.charge),
                "ionization_mechanism_id": None,
                "isotope_label": hit.isotope_label,
                "isotope_formula": None,
                "source": SOURCE_REAGENT,
                "fit_score": None,
                "mz_error_ppm": round(float(hit.mz_error_ppm), 4),
                "abundance_error": (
                    None if owner is None else _abundance_error(hit, owner)
                ),
                "tier": TIER_UNASSIGNED,
                "target_compound_id": None,
                "target_ion_id": None,
                "owner_peak_assignment_id": owner_id,
                "alternatives": None,
                "provenance": _provenance(hit, batch.get(hit.cluster.formula)),
            }
        )
    return rows


def _abundance_error(line: ReagentHit, monoisotopic: ReagentHit) -> float | None:
    """How far an isotope line's height sits from its prediction, as a fraction.

    The matcher's measure for an analyte's isotopologue: the line's observed
    share of its reference peak over the share predicted for it, less one. The
    reference here is the monoisotopic peak, which is what the pass predicted
    the line against (``ReagentHit.predicted_relative``).

    :return: The error, or None where there is no prediction to hold it to.
    """
    predicted = line.predicted_relative
    if not predicted or predicted <= 0.0 or monoisotopic.intensity <= 0.0:
        return None
    observed = float(line.intensity) / float(monoisotopic.intensity)
    return round(observed / predicted - 1.0, 4)


def claim_reagent_peaks(
    peaks_df: pd.DataFrame,
    library: tuple[ReagentCluster, ...],
    *,
    claim_ppm: float,
    purity: float | None = None,
    resolution: Callable[[float], float] | None = None,
) -> tuple[list[ReagentHit], ReagentCalibration | None]:
    """Match the library against a sample's peaks.

    :param peaks_df: The sample's peaks, with ``mz`` and ``intensity`` columns.
        Hits index into this frame positionally.
    :param library: The reagent ions, from :func:`reagent_library_for`.
    :param claim_ppm: The run's own m/z precision. A claim is made at the
        instrument's precision against a mass the sample's anchor ions have
        corrected, not in a window wide enough to swallow a neighbour.
    :param purity: The labelled reagent's isotopic purity, so a labelled
        reagent's isotopologues are predicted with the label's own abundance.
    :param resolution: The file's resolving power as a function of m/z, so an
        ion's isotope line is one peak of the file: on a TOF its 13C, 15N, 2H
        and 17O lines one mass unit up are one line. None where the run could
        read none.
    :return: One hit per claimed peak, and what the anchors said; the
        calibration is ``None`` when there was nothing to match.
    """
    if not library or peaks_df.empty:
        return [], None
    return match_reagent_clusters(
        library,
        peaks_df["mz"].to_numpy(),
        peaks_df["intensity"].to_numpy(),
        claim_ppm=claim_ppm,
        purity=purity,
        resolution=resolution,
    )


def claim_ladder_peaks(
    peaks_df: pd.DataFrame,
    ladders: tuple[IonLadder, ...],
    *,
    calibration: ReagentCalibration | None,
    claimed: list[ReagentHit],
    channels: list[str] | tuple[str, ...],
    claim_ppm: float,
    purity: float | None = None,
    resolution: Callable[[float], float] | None = None,
) -> tuple[list[ReagentHit], dict | None]:
    """Claim the rungs of the source's ladders, beside the cluster claim.

    Made after :func:`claim_reagent_peaks`, on the masses its anchors
    corrected and the peaks it left (``reagents.match_ion_ladders`` says
    what licenses a rung). A ladder's evidence is its own shape rather than a
    work naming the ion, which is why it is a claim of its own: a rung is
    claimed only above an ion the spectrum shows, one step at a time.

    :param peaks_df: The sample's peaks, as for :func:`claim_reagent_peaks`.
    :param ladders: The profile's ladders, from :func:`ion_ladders_for`.
    :param calibration: What the cluster claim's anchors said; None when it had
        nothing to match, and then the ladders claim nothing either.
    :param claimed: The cluster claim's hits, whose peaks no rung takes.
    :param channels: The run's channels: whether it abstracts a hydride, and
        what a stage could read a rung as.
    :param claim_ppm: The run's own m/z precision.
    :param purity: A labelled reagent's isotopic purity.
    :param resolution: The file's resolving power as a function of m/z.
    :return: The rungs and their isotope lines, and the claim's summary; None
        for the summary where there were no ladders to climb.
    """
    if not ladders or calibration is None or peaks_df.empty:
        return [], None
    return match_ion_ladders(
        ladders,
        peaks_df["mz"].to_numpy(),
        peaks_df["intensity"].to_numpy(),
        calibration=calibration,
        taken=[hit.index for hit in claimed],
        channels=channels,
        claim_ppm=claim_ppm,
        purity=purity,
        resolution=resolution,
    )


# --- the batch's word ---------------------------------------------------------
#
# A batch that pooled a library ion's evidence over its files and decided it
# present (step 4.2h, ``batch_known_species``) has said what one file's floor
# or ladder cannot. A file of that batch claims the ion on its batch's word, and
# the batch's own decision writes the same row over a reading a file's run made.


#: The reason a row claimed on its batch's decision names, under
#: ``provenance.reagent.reason``, with the decision beside it under the same key.
REASON_BATCH_KNOWN_SPECIES = "batch_known_species"

#: The reason a row claimed as a rung of its batch's water ladder names, under
#: ``provenance.reagent.reason``, with the batch's reading of the rung beside it
#: under the same key: the batch's own claim on a file it folded
#: (:func:`water_rung_row`), and a file's claim on the rung its batch passed in
#: the file's segment (:func:`claim_batch_species`).
REASON_BATCH_WATER_LADDER = "batch_water_ladder"


@dataclass(frozen=True)
class BatchSpecies:
    """A source ion a file's batch decided is there: a library ion it decided
    present (step 4.2h), or a rung its water ladder passed in the acquisition
    segment the file falls in (step 4.2j).

    :param cluster: The ion, as the library or the ladder's grammar names it.
    :param record: What the batch decided, as a row records it: the batch
        peak, the reading it was decided on, the batch run and the version of
        the batch stage that wrote it.
    :param reason: Why the batch says so, which a row claimed on it names
        under ``provenance.reagent.reason``: :data:`REASON_BATCH_KNOWN_SPECIES`
        or :data:`REASON_BATCH_WATER_LADDER`.
    """

    cluster: ReagentCluster
    record: dict
    reason: str = REASON_BATCH_KNOWN_SPECIES


def _unsigned(ion_formula: str) -> tuple[str, int]:
    """An ion's composition and charge from its formula written with the
    charge (:func:`_signed_ion`'s inverse)."""
    text = str(ion_formula or "").strip()
    composition = text.rstrip("+-")
    signs = text[len(composition) :]
    return composition, signs.count("+") - signs.count("-")


def batch_species_from(record: dict, batch_peak_id: str) -> BatchSpecies | None:
    """The library ion an anchor's known-species record decided present.

    :param record: The anchor's standing record
        (``batch_peaks.standing_known_species_record``).
    :param batch_peak_id: The anchor's id.
    :return: The species, or None where the record is not a library ion's, did
        not decide it present, or held its claim: a file then keeps its own.
    """
    species = record.get("species") if isinstance(record, dict) else None
    if (
        not isinstance(species, dict)
        or species.get("kind") != "library"
        or record.get("verdict") != "present"
        or record.get("held")
        or not species.get("ion_formula")
    ):
        return None
    composition, charge = _unsigned(species["ion_formula"])
    if not composition or not charge:
        return None
    cluster = ReagentCluster(
        composition,
        charge,
        species.get("label") or species["ion_formula"],
        species.get("ion_kind") or KIND_CLUSTER,
        family=species.get("family") or FAMILY_REAGENT,
        references=tuple(species.get("references") or ()),
        observed=species.get("observed") or "",
        shows_molecule=species.get("shows_molecule") or "",
    )
    return BatchSpecies(
        cluster,
        {
            "batch_peak_id": batch_peak_id,
            "verdict": record.get("verdict"),
            "files": record.get("files"),
            "present": record.get("present"),
            "test_held": record.get("test_held"),
            "batch_peak_run_id": record.get("batch_peak_run_id"),
            "version": record.get("version"),
        },
    )


def library_ion(
    ion_formula: str | None, profiles: Iterable[str]
) -> ReagentCluster | None:
    """The ion of a profile's source library (step 3.3's list, every family of
    it) that an ion formula names, or None.

    Read for a batch's flat-series record (step 4.2e), which names the ion
    and claims nothing: the claim is the known-species step's. Two spellings
    of one composition name one ion; the profiles are read in order, the
    first naming the ion winning.

    :param ion_formula: An ion's formula written with its charge (``"NO2+"``).
    :param profiles: The names of the profiles whose libraries are read: the
        ones the batch's own runs resolved.
    """
    composition, charge = _unsigned(ion_formula)
    if not composition or not charge:
        return None
    key = (formula_identity(composition), charge)
    for profile in profiles:
        for cluster in reagent_library_for(profile):
            if (formula_identity(cluster.formula), cluster.charge) == key:
                return cluster
    return None


def claim_batch_species(
    peaks_df: pd.DataFrame,
    species: list[BatchSpecies] | tuple[BatchSpecies, ...],
    *,
    calibration: ReagentCalibration | None,
    claimed: list[ReagentHit],
    claim_ppm: float,
    purity: float | None = None,
    resolution: Callable[[float], float] | None = None,
) -> list[ReagentHit]:
    """Match the source ions the file's batch decided are there, where the
    file's own claims did not (``reagents.match_batch_species``): the library
    ions it decided present, and the rungs its water ladder passed in the
    file's acquisition segment. A run claims the hits after Stage A and the
    search, by the batch claim's keep rules
    (``batch_decisions.claim_source_ions``).

    Made after :func:`claim_reagent_peaks` and :func:`claim_ladder_peaks`, on
    the masses their anchors corrected and the peaks they left. An ion either
    claim already took is the file's own, and its batch's word adds nothing.
    A rung's isotope lines are claimed with it, as a library ion's are: the
    file's own lines, at its own envelope, whichever of the ladder's tracks
    passed.

    :param peaks_df: The sample's peaks, as for :func:`claim_reagent_peaks`.
    :param species: The ions the batch decided are there, one entry per ion
        (:func:`batch_species_from`, ``batch_decisions.rung_from``).
    :param calibration: What the cluster claim's anchors said; None where it
        had nothing to match, and then nothing is claimed.
    :param claimed: The file's own claims, whose peaks and ions are left.
    :param claim_ppm: The run's own m/z precision.
    :param purity: A labelled reagent's isotopic purity.
    :param resolution: The file's resolving power as a function of m/z.
    :return: The ions and their isotope lines.
    """
    if not species or calibration is None or peaks_df.empty:
        return []
    own = {hit.cluster.formula for hit in claimed}
    return match_batch_species(
        [one.cluster for one in species if one.cluster.formula not in own],
        peaks_df["mz"].to_numpy(),
        peaks_df["intensity"].to_numpy(),
        calibration=calibration,
        claim_ppm=claim_ppm,
        taken=[hit.index for hit in claimed],
        purity=purity,
        resolution=resolution,
    )


def read_as(row: dict) -> dict:
    """The reading a claim on the batch's word displaced, as the claimed row
    records it under ``provenance.reagent.read_as``.

    :param row: The row the reading was, before the claim.
    """
    return {
        "role": row.get("role"),
        "formula": row.get("assigned_formula"),
        "ion_formula": row.get("ion_formula"),
        "ionization_mechanism_id": row.get("ionization_mechanism_id"),
        "isotope_label": row.get("isotope_label"),
        "source": row.get("source"),
        "tier": row.get("tier"),
    }


def record_displaced(row: dict, displaced: dict) -> None:
    """Record on a row a run claimed on the batch's word the reading of the
    run's own it displaced from the peak (``batch_decisions
    .claim_source_ions``), as the batch's own claim records the reading it
    rewrites (:func:`batch_species_row`): under ``provenance.reagent.read_as``,
    and first among the row's alternatives where it named a formula, so "use
    this" puts it back.

    :param row: The claimed row, from :func:`build_reagent_assignments`;
        written into.
    :param displaced: The run's row the claim displaced.
    """
    row["provenance"]["reagent"]["read_as"] = read_as(displaced)
    if displaced.get("assigned_formula"):
        row["alternatives"] = [
            reading_as_alternative(displaced, DISPLACED_BY_CLAIM),
            *(displaced.get("alternatives") or []),
        ][:MAX_ALTERNATIVES_CEILING]


def batch_species_row(
    row: dict, species: BatchSpecies, *, exact_mz: float | None = None
) -> dict:
    """The values that rewrite a sample's row as the library ion its batch
    decided present: the batch's own claim on a file it folded.

    Shaped as the pre-pass's rows are (:func:`build_reagent_assignments`): the
    ion and no analyte, its tier ``unassigned``. A monoisotopic row is measured
    against the ion's own mass; an isotope line of the row keeps the label and
    the errors its run measured it at, and the owner it folds under, as the
    fragment claim keeps a claimed fragment's lines (:func:`claim_fragments`).
    The reading the row carried is recorded, not dropped: under
    ``provenance.reagent.read_as``, and first among its alternatives where it
    named a formula, so "use this" puts it back. The row is left as it is; the
    caller writes the values.

    :param row: The sample's row on the ion's peak, or on one of its lines.
    :param species: The ion and the batch's decision.
    :param exact_mz: The ion's m/z, where the caller read it off a row the
        file's own claim made; the library ion's otherwise.
    :return: The row's new column values.
    """
    isotopologue = row.get("role") == ROLE_ISO_CHILD or bool(
        row.get("owner_peak_assignment_id")
    )
    cluster = species.cluster
    exact = exact_mz if exact_mz else cluster.mz
    mz = row.get("sample_peak_mz")
    record: dict = {
        "ion": cluster.label,
        "kind": cluster.kind,
        "family": cluster.family,
        "references": list(cluster.references),
        "mz": round(exact, 5),
        "reason": REASON_BATCH_KNOWN_SPECIES,
        REASON_BATCH_KNOWN_SPECIES: dict(species.record),
        "read_as": read_as(row),
    }
    if cluster.observed:
        record["observed"] = cluster.observed
    if cluster.shows_molecule:
        record["shows_molecule"] = cluster.shows_molecule
    alternatives = list(row.get("alternatives") or [])
    if row.get("assigned_formula") and not isotopologue:
        alternatives = [reading_as_alternative(row, DISPLACED_BY_CLAIM), *alternatives]
    try:
        error = (
            None
            if isotopologue or mz is None
            else round((float(mz) - exact) / exact * 1e6, 4)
        )
    except (TypeError, ValueError):
        error = None
    return {
        "role": ROLE_REAGENT,
        "assigned_formula": None,
        "ion_formula": _signed_ion(cluster.formula, cluster.charge),
        "ionization_mechanism_id": None,
        "isotope_label": row.get("isotope_label") if isotopologue else None,
        "isotope_formula": None,
        "source": SOURCE_REAGENT,
        "fit_score": None,
        "mz_error_ppm": row.get("mz_error_ppm") if isotopologue else error,
        "abundance_error": row.get("abundance_error") if isotopologue else None,
        "tier": TIER_UNASSIGNED,
        "target_compound_id": None,
        "target_ion_id": None,
        "owner_peak_assignment_id": (
            row.get("owner_peak_assignment_id") if isotopologue else None
        ),
        "alternatives": alternatives[:MAX_ALTERNATIVES_CEILING] or None,
        # A reagent row commits no formula, so it states no identification
        # level, whatever level the reading it displaced stated.
        "level": None,
        "provenance": {"reagent": record},
    }


def water_rung_row(
    row: dict,
    rung: ReagentCluster,
    record: dict,
    *,
    exact_mz: float,
    isotope_label: str | None = None,
    owner_peak_assignment_id: str | None = None,
    keep_line: bool = False,
) -> dict:
    """The values that rewrite a sample's row as a rung of its batch's water
    ladder: the batch's claim on a file of a segment the rung passed in.

    Shaped as the pre-pass's ladder rows are (:func:`build_reagent_assignments`):
    the ion and no analyte, its tier ``unassigned``, its family and works, and
    the batch's reading of the rung (``record``) as its reason. Three kinds of
    row take it. The rung's monoisotopic peak is measured against the rung's
    own mass. A line of a row the claim rewrites (``keep_line``), the rung's
    81Br line a stage read as the analyte's, keeps the label and the errors its
    run measured it at and the owner it folds under, as
    :func:`batch_species_row` keeps a library ion's lines. A peak at one of the
    rung's heavier lines read on its own takes the line's label and, where the
    file's row on the rung's monoisotopic peak is the rung, that row as its
    owner. The reading the row carried is recorded under
    ``provenance.reagent.read_as``, and first among its alternatives where it
    named a formula and was no line, so "use this" puts it back. The row is
    left as it is; the caller writes the values.

    :param row: The sample's row.
    :param rung: The rung.
    :param record: The batch's reading of the rung, as the row records it.
    :param exact_mz: The mass of the line the row sits at.
    :param isotope_label: The line's label, for a heavier line read on its
        own; None for the monoisotopic peak.
    :param owner_peak_assignment_id: The file's row on the rung's monoisotopic
        peak, for a heavier line read on its own, where that row is the rung.
    :param keep_line: Whether the row is a line of a row the claim rewrites.
    :return: The row's new column values.
    """
    mz = row.get("sample_peak_mz")
    reagent: dict = {
        "ion": rung.label,
        "kind": rung.kind,
        "family": rung.family,
        "references": list(rung.references),
        "mz": round(exact_mz, 5),
        "reason": REASON_BATCH_WATER_LADDER,
        REASON_BATCH_WATER_LADDER: dict(record),
        "read_as": read_as(row),
    }
    if rung.observed:
        reagent["observed"] = rung.observed
    alternatives = list(row.get("alternatives") or [])
    if row.get("assigned_formula") and not keep_line:
        alternatives = [reading_as_alternative(row, DISPLACED_BY_CLAIM), *alternatives]
    if keep_line:
        label = row.get("isotope_label")
        error = row.get("mz_error_ppm")
        abundance = row.get("abundance_error")
        owner = row.get("owner_peak_assignment_id")
    else:
        label = isotope_label
        try:
            error = (
                None
                if mz is None
                else round((float(mz) - exact_mz) / exact_mz * 1e6, 4)
            )
        except (TypeError, ValueError, ZeroDivisionError):
            error = None
        abundance = None
        owner = owner_peak_assignment_id if isotope_label else None
    return {
        "role": ROLE_REAGENT,
        "assigned_formula": None,
        "ion_formula": _signed_ion(rung.formula, rung.charge),
        "ionization_mechanism_id": None,
        "isotope_label": label,
        "isotope_formula": None,
        "source": SOURCE_REAGENT,
        "fit_score": None,
        "mz_error_ppm": error,
        "abundance_error": abundance,
        "tier": TIER_UNASSIGNED,
        "target_compound_id": None,
        "target_ion_id": None,
        "owner_peak_assignment_id": owner,
        "alternatives": alternatives[:MAX_ALTERNATIVES_CEILING] or None,
        # No formula, no level (:func:`batch_species_row`).
        "level": None,
        "provenance": {"reagent": reagent},
    }


# --- fragments ----------------------------------------------------------------
#
# A fragment is claimed after the stages, not before them, because what licenses
# the claim is a commit: the parent's. The pre-pass sees only peaks, and a peak
# at a fragment's mass is as often a component's own ion - C6H7+ is a
# monoterpene's fragment and protonated benzene - so a claim made before either
# stage could only bury the component whenever the parent was also there.


@dataclass
class FragmentClaims:
    """What the fragment claim took from a sample's committed rows.

    :param rows: The committed rows it left, in the order given. The rows passed
        in are not modified.
    :param fragments: The reagent rows it wrote on the peaks it took: each
        fragment, then the lines of its envelope the stages had committed.
    :param peak_ids: The peaks those rows are on.
    :param summary: A JSON-serializable record for the run's config.
    """

    rows: list[dict]
    fragments: list[dict]
    peak_ids: set[str]
    summary: dict


def _ion_key(formula: str | None) -> str:
    """An ion's composition, however its charge was written.

    A committed row spells its ion with the charge (``C6H7+``), a ladder
    without it. A labelled or isotope-substituted ion keys to nothing a ladder
    holds, which is what it should.
    """
    text = str(formula or "").strip().rstrip("+-.")
    return formula_identity(text) if text else ""


def _height(row: dict) -> float:
    """A row's peak height, 0 for one that has none."""
    try:
        height = float(row.get("sample_peak_intensity") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return height if math.isfinite(height) else 0.0


def _channel(row: dict, notation_by_id: dict[str, str]) -> str | None:
    """The channel a row was read through, None where the run does not search it."""
    return notation_by_id.get(str(row.get("ionization_mechanism_id")))


def _shown_on(
    rows: list[dict],
    notation_by_id: dict[str, str],
    minor_channels: frozenset[str],
) -> dict[str, set[str]]:
    """The peaks on which the sample shows each molecule.

    Per neutral, every peak through whose row the sample shows it
    (``engine.shows_molecule``): what the partner gate calls a partner and the
    cross-channel pass a molecule the sample shows, by the one test, read under
    the mass gate's ceiling as they read it. An opportunistic channel shows
    nothing on its own.
    """
    shown: dict[str, set[str]] = {}
    for row in rows:
        if not shows_molecule(row, notation_by_id, minor_channels):
            continue
        shown.setdefault(formula_identity(row.get("assigned_formula")), set()).add(
            str(row.get("sample_peak_id"))
        )
    return shown


def _fragment_row(
    row: dict,
    fragment: FragmentIon,
    ladder: FragmentLadder,
    *,
    parent: dict,
    ratio: float,
    read_as: dict | None,
    owner_id: str | None = None,
) -> dict:
    """The reagent row a claimed fragment's peak becomes.

    Shaped as the pre-pass's rows are (:func:`build_reagent_assignments`): the
    fragment's ion and no analyte, since the peak is an ion the source made of
    the parent, not a molecule of the sample. The parent it was claimed for, and
    the reading the stages had committed on the peak, are provenance.

    :param row: The committed row on the fragment's peak, or on one of the
        lines of its envelope.
    :param fragment: The fragment ion.
    :param ladder: The ladder it belongs to.
    :param parent: The parent's brightest committed row.
    :param ratio: The fragment's height over the parent's.
    :param read_as: What the stages had read the peak as; None on an
        isotopologue line, whose reading was its monoisotopic row's.
    :param owner_id: On an isotopologue line, the fragment's own row, which
        the line folds under as it did under the reading it replaces.
    """
    mz = float(row.get("sample_peak_mz") or 0.0)
    record: dict = {
        "ion": fragment.label,
        "kind": KIND_FRAGMENT,
        "family": FAMILY_FRAGMENT,
        "references": list(ladder.references),
        "mz": round(fragment.mz, 5),
        "parent": {
            "formula": ladder.parent,
            "label": ladder.label,
            "peak_mz": round(float(parent.get("sample_peak_mz") or 0.0), 5),
            "ratio": round(ratio, 4),
            "max_ratio": round(fragment.max_ratio, 4),
        },
    }
    if read_as is not None:
        record["read_as"] = read_as
    isotopologue = row.get("role") == ROLE_ISO_CHILD
    return {
        "peak_assignment_id": gen_id(32),
        "peak_assignment_run_id": row.get("peak_assignment_run_id"),
        "sample_item_id": row.get("sample_item_id"),
        "sample_peak_id": str(row.get("sample_peak_id")),
        "sample_peak_mz": mz,
        "sample_peak_intensity": row.get("sample_peak_intensity"),
        "sample_peak_tof": row.get("sample_peak_tof"),
        "role": ROLE_REAGENT,
        # No analyte: the ion is one the source made of the parent.
        "assigned_formula": None,
        "ion_formula": _signed_ion(fragment.formula, fragment.charge),
        "ionization_mechanism_id": None,
        "isotope_label": row.get("isotope_label") if isotopologue else None,
        "isotope_formula": None,
        "source": SOURCE_REAGENT,
        "fit_score": None,
        # The fragment's own line is measured against the fragment's mass, as a
        # reagent row is against its ion's. An isotopologue line keeps the errors
        # the stage measured it at, against that line's own mass and height: the
        # stage read the same ion, so its envelope is the fragment's.
        "mz_error_ppm": (
            row.get("mz_error_ppm")
            if isotopologue
            else round((mz - fragment.mz) / fragment.mz * 1e6, 4)
        ),
        "abundance_error": row.get("abundance_error") if isotopologue else None,
        "tier": TIER_UNASSIGNED,
        "target_compound_id": None,
        "target_ion_id": None,
        "owner_peak_assignment_id": owner_id if isotopologue else None,
        "alternatives": None,
        "provenance": {"reagent": record},
    }


def claim_fragments(
    rows: list[dict],
    ladders: tuple[FragmentLadder, ...],
    *,
    notation_by_id: dict[str, str],
    minor_channels: frozenset[str] = frozenset(),
) -> FragmentClaims:
    """Claim the peaks that are fragments of an analyte the stages committed.

    Read at the one point the reading changes settle, in step 1 of the
    judging round (``judging_loop.Judging.judge``, ``judging_loop.judge_commits``): on
    both stages' committed rows as the partner gate settled them, under the
    ceilings the mass gate measured on them, and before any cap. A claim is
    not kept on that ledger: the claimed rows leave it, the mass gate
    measures the rest again, the partner gate settles them again, and the
    claim reads them again, until it claims nothing new. A fragment read as a
    molecule is a partner, a second channel and a rival to every other reading
    of its mass, and the partner gate and the cross-channel pass must not
    weigh it as one. A fragment row is claimed where three things hold:

    - **The parent is committed.** A monoisotopic row commits the ladder's
      neutral through one of the mode's own channels, at any tier: a parent
      under its band is still the parent, and what the claim asks of it is its
      height, not its fit. An opportunistic channel makes no parent, as it makes
      no partner.
    - **The ladder's ratio holds.** The fragment's peak is no taller, over the
      parent's brightest such row, than the literature lets the parent make it
      (``FragmentIon.max_ratio``). There is no lower bound: a softer source
      breaks the parent less than the references' sources did.
    - **Nothing else shows a reading of the ion.** No reading of the fragment's
      ion - the row's own, or one of the same-ion readings it displaced - names
      a molecule the sample shows on a peak outside the ladder, at candidate or
      better through one of the mode's own channels. That is what tells a
      monoterpene's C6H7+ from protonated benzene: benzene's own radical cation
      is a peak of its own, and the claim yields to it. The ladder's peaks show
      nothing to the test, since a molecule read on one of them is the parent's
      fragment again.

    A row of the target library is not taken: the workspace named that compound
    for the peak. A claimed row's isotopologue lines go with it, as reagent rows
    of the fragment owned by the fragment's row, as they were owned by the
    reading it replaces.

    :param rows: Both stages' committed rows, as the partner gate settled
        them.
    :param ladders: The profile's fragment ladders.
    :param notation_by_id: The searched mechanisms, by the id the rows carry.
    :param minor_channels: The run's opportunistic channels.
    :return: What the claim left and wrote.
    """
    summary: dict = {
        "ladders": [ladder.label for ladder in ladders],
        "parents": [],
        "claimed": 0,
        "claimed_isotopologues": 0,
        # Rows on a fragment's ion that the claim left, by why.
        "held": {"taller_than_ladder": 0, "shown_elsewhere": 0, "target_library": 0},
        "claims": [],
    }
    if not ladders:
        return FragmentClaims(list(rows), [], set(), summary)
    monoisotopic = [
        row for row in rows if is_committed(row) and row.get("role") == ROLE_M0
    ]
    shown = _shown_on(monoisotopic, notation_by_id, minor_channels)
    claimed: dict[str, dict] = {}
    for ladder in ladders:
        parent_key = formula_identity(ladder.parent)
        parents = [
            row
            for row in monoisotopic
            if formula_identity(row.get("assigned_formula")) == parent_key
            and _channel(row, notation_by_id) is not None
            and _channel(row, notation_by_id) not in minor_channels
        ]
        parent = max(parents, key=_height, default=None)
        if parent is None or _height(parent) <= 0.0:
            continue
        summary["parents"].append(
            {
                "formula": ladder.parent,
                "peak_mz": round(float(parent.get("sample_peak_mz") or 0.0), 5),
                "tier": parent.get("tier"),
            }
        )
        by_ion = {_ion_key(fragment.formula): fragment for fragment in ladder.fragments}
        parent_ids = {str(row.get("peak_assignment_id")) for row in parents}
        within: list[tuple[dict, FragmentIon, float]] = []
        for row in monoisotopic:
            fragment = by_ion.get(_ion_key(row.get("ion_formula")))
            if fragment is None or str(row.get("peak_assignment_id")) in parent_ids:
                continue
            ratio = _height(row) / _height(parent)
            if ratio > fragment.max_ratio:
                summary["held"]["taller_than_ladder"] += 1
                continue
            within.append((row, fragment, ratio))
        ladder_peaks = {str(row.get("sample_peak_id")) for row in parents} | {
            str(row.get("sample_peak_id")) for row, _, _ in within
        }
        for row, fragment, ratio in within:
            if is_target_library_row(row):
                summary["held"]["target_library"] += 1
                continue
            readings = [row] + same_ion_readings(row, notation_by_id)
            if any(
                shown.get(formula_identity(reading.get("assigned_formula")), set())
                - ladder_peaks
                for reading in readings
            ):
                summary["held"]["shown_elsewhere"] += 1
                continue
            claimed.setdefault(
                str(row.get("peak_assignment_id")),
                {
                    "row": row,
                    "fragment": fragment,
                    "ladder": ladder,
                    "parent": parent,
                    "ratio": ratio,
                },
            )

    fragments: list[dict] = []
    for claim in claimed.values():
        row = claim["row"]
        fragment_row = _fragment_row(
            row,
            claim["fragment"],
            claim["ladder"],
            parent=claim["parent"],
            ratio=claim["ratio"],
            read_as={
                "formula": row.get("assigned_formula"),
                "ionization": _channel(row, notation_by_id),
                "tier": row.get("tier"),
            },
        )
        claim["fragment_row_id"] = fragment_row["peak_assignment_id"]
        fragments.append(fragment_row)
        summary["claimed"] += 1
        summary["claims"].append(
            {
                "ion": claim["fragment"].label,
                "mz": round(float(row.get("sample_peak_mz") or 0.0), 5),
                "parent": claim["ladder"].parent,
                "ratio": round(claim["ratio"], 4),
                "read_as": row.get("assigned_formula"),
            }
        )
    for row in rows:
        claim = claimed.get(str(row.get("owner_peak_assignment_id")))
        if claim is None or row.get("role") != ROLE_ISO_CHILD:
            continue
        fragments.append(
            _fragment_row(
                row,
                claim["fragment"],
                claim["ladder"],
                parent=claim["parent"],
                ratio=claim["ratio"],
                read_as=None,
                owner_id=claim["fragment_row_id"],
            )
        )
        summary["claimed_isotopologues"] += 1

    taken = set(claimed)
    kept = [
        row
        for row in rows
        if str(row.get("peak_assignment_id")) not in taken
        and str(row.get("owner_peak_assignment_id")) not in taken
    ]
    return FragmentClaims(
        kept,
        fragments,
        {str(row["sample_peak_id"]) for row in fragments},
        summary,
    )
