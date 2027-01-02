"""Why a committed row holds the tier it holds, and what takes it away."""

from __future__ import annotations

import math

import numpy as np
import pytest

from mascope_backend.api.new.peak_assignments.envelope_claims import (
    ENVELOPE_CLAIM,
    ClaimedLine,
    EnvelopeClaim,
)
from mascope_backend.api.new.peak_assignments.line_reading import (
    LIST_FLOOR_SPAN_MZ,
    UNTESTABLE_NEIGHBOUR,
    list_floor,
)
from mascope_backend.api.new.peak_assignments.mass_gate import (
    REASON_ISOTOPOLOGUE_IN_DOUBT,
    REASON_ISOTOPOLOGUE_UNTRACKED,
    TRACKING_IN_DOUBT,
    TRACKING_TRACKS,
    TRACKING_UNTRACKED,
    SpectrumLines,
)
from mascope_backend.api.new.peak_assignments.peak_facts import (
    ABSENT_LINE,
    FORMULA_STRUCTURES,
    PEAK_FACTS,
    UNREAD_LINE,
    UNRESOLVED_PEAK,
)
from mascope_backend.api.new.peak_assignments.tiering import (
    DENSITY_LIMIT,
    DETECT_DEFAULT,
    DETECT_FROM_CURVE,
    FWHM_IN_SIGMA,
    HELD_CORROBORATED,
    HELD_LINE_TAKEN,
    HELD_NEIGHBOUR_NOT_ASSIGNED,
    HELD_UNTRACKED,
    LINE_ABSENT,
    LINE_FOUND,
    LINE_UNTESTABLE,
    NEIGHBOUR_HEIGHT_FLOOR,
    PEAK_SEPARATION,
    PREDICTED_ENVELOPE,
    REASON_ABSENT_LINE,
    REASON_AMBIGUOUS_ADDUCT,
    REASON_AMBIGUOUS_NITROGEN,
    REASON_CANDIDATE_DENSITY,
    REASON_CONTEXT_PRIOR,
    REASON_CORROBORATED,
    REASON_ENVELOPE_CLAIM,
    REASON_ENVELOPE_NEIGHBOUR,
    REASON_EVIDENCE_BAND,
    REASON_IN_SOURCE_FRAGMENT,
    REASON_INHERITED,
    REASON_LONE_PEAK,
    REASON_MINOR_CHANNEL,
    REASON_NO_CLOSE_RIVAL,
    REASON_NO_LINE_READ,
    REASON_NOT_MEASURED,
    REASON_NOX_SKELETON,
    REASON_ODD_ELECTRON,
    REASON_OFF_CALIBRATION,
    REASON_ON_A_LIST,
    REASON_OXYGEN_FREE_CLUSTER,
    REASON_POLYHALIDE_CLUSTER,
    REASON_SAME_ION_SETTLED,
    REASON_SECOND_LINE,
    REASON_SERIES_ANCHOR,
    REASON_UNREAD_LINE,
    REASON_UNRESOLVED_PEAK,
    SEPARATED_THROUGH,
    SERIES,
    SERIES_LIFT_MIN_SNR,
    TIERING_RULES_VERSION,
    UNTESTABLE_ARTIFACT,
    UNTESTABLE_RANGE,
    LineGate,
    absent_line_reason,
    apply_tiering,
    ask_absent_line,
    critical_separation,
    envelope_neighbours,
    find_envelope_claims,
    names_element,
    predicted_envelope,
    separated,
    separation_reach,
)
from mascope_tools.composition import formula_shape
from mascope_tools.composition import profiles as presets
from mascope_tools.composition.envelope_tolerance import EnvelopeTolerance
from mascope_tools.composition.formula_structures import ENUM_RULES
from mascope_tools.composition.line_model import LINE_EXPLAINS_AT_MOST


#: A closed-shell neutral nothing in this module has an opinion about.
PLAIN = "C6H12O6"

#: The same mass as its ion, read as a radical: C6H11O6 under a proton is an
#: odd-electron neutral, which the nitrogen rule catches.
RADICAL = "C6H11O6"

#: Two of the run's channels committing a row's neutral. A test of another rule
#: gives its row this second observation, so that it reads that rule alone and
#: not one peak being all that saw the row (decision 25) as well.
SEEN_TWICE = ["[M+H]+", "[M+NH4]+"]

#: What a run copies onto a row whose formula a homologous series of its batch
#: proposed (``batch_lines.stamp_series``): one CH2 above an assigned C5H10O6.
SERIES_BLOCK = {
    "formula": PLAIN,
    "has_anchor": True,
    "unit": "CH2",
    "step": 1,
    "depth": 1,
    "root_formula": "C5H10O6",
}


#: The provenance of a row a reference list names (``engine.named_by_a_list``).
LISTED = {"reference_identities": [{"name": "a listed compound"}]}


def row(
    row_id: str,
    formula: str = PLAIN,
    *,
    tier: str = "assigned",
    role: str = "M0",
    source: str = "untargeted",
    owner: str | None = None,
    density: int | None = 1,
    channels: list[str] | None = None,
    mz: float = 181.0707,
    peak: str | None = None,
    intensity: float = 1000.0,
    ion: str | None = "C6H13O6+",
    provenance: dict | None = None,
    ppm: float | None = 0.0,
    compound: str | None = None,
) -> dict:
    """One committed row, with the provenance the pass reads."""
    blob: dict = dict(provenance or {})
    if density is not None:
        blob["candidate_density"] = density
    blob.setdefault("cross_channel", {"channels": channels or ["[M+H]+"]})
    return {
        "peak_assignment_id": row_id,
        "assigned_formula": formula,
        "role": role,
        "tier": tier,
        "source": source,
        "owner_peak_assignment_id": owner,
        "sample_peak_id": peak or f"peak-{row_id}",
        "sample_peak_mz": mz,
        "sample_peak_intensity": intensity,
        "ion_formula": ion,
        "mz_error_ppm": ppm,
        "target_compound_id": compound,
        "provenance": blob,
    }


def line_of(
    owner: str,
    row_id: str | None = None,
    *,
    label: str = "13C",
    mz: float = 182.0741,
    tracking: str | None = None,
    **kwargs,
) -> dict:
    """A committed isotopologue row of ``owner``, as the mass gate read it."""
    provenance = {"mass_gate": {"tracking": tracking}} if tracking else None
    entry = row(
        row_id or f"{owner}-{label}",
        role="iso_child",
        owner=owner,
        mz=mz,
        intensity=60.0,
        density=None,
        provenance=provenance,
        **kwargs,
    )
    entry["isotope_label"] = label
    return entry


def tier_of(rows: list[dict], row_id: str) -> str:
    return next(r["tier"] for r in rows if r["peak_assignment_id"] == row_id)


def inherited_caps(rows: list[dict], row_id: str) -> bool:
    """The ``caps`` of a row's one ``inherited_from_owner`` reason."""
    entry = next(r for r in rows if r["peak_assignment_id"] == row_id)
    (reason,) = [
        reason
        for reason in entry["provenance"]["tier_reasons"]
        if reason["rule"] == REASON_INHERITED
    ]
    return reason["caps"]


def rules_on(rows: list[dict], row_id: str) -> set[str]:
    entry = next(r for r in rows if r["peak_assignment_id"] == row_id)
    return {reason["rule"] for reason in entry["provenance"]["tier_reasons"]}


def facts_of(rows: list[dict], row_id: str) -> dict:
    """A row's facts record (``peak_facts``), less the count of its formula's
    structures, which the pass records on every row it judges
    (:class:`TestTheFormulasStructuresAreAFact`)."""
    entry = next(r for r in rows if r["peak_assignment_id"] == row_id)
    facts = entry["provenance"][PEAK_FACTS]
    return {name: fact for name, fact in facts.items() if name != FORMULA_STRUCTURES}


def cited(reason: dict) -> dict:
    """The fact a tier reason cites: the reason less its rule and cap."""
    return {key: value for key, value in reason.items() if key not in ("rule", "caps")}


def run(rows: list[dict], **kwargs) -> dict:
    return apply_tiering(
        rows,
        mz_tolerance_ppm=kwargs.pop("mz_tolerance_ppm", 5.0),
        abundance_floor=kwargs.pop("abundance_floor", 0.01),
        notation_by_id=kwargs.pop("notation_by_id", None),
        tier_bands=kwargs.pop("tier_bands", None),
        resolution=kwargs.pop("resolution", None),
        **kwargs,
    )


class TestTheFormulasStructuresAreAFact:
    """Each monoisotopic row the pass judges records how many structures its
    neutral formula permits (MAS-1707), the fact level 2c reads; its lines
    record none of their own."""

    def structures(self, rows: list[dict], row_id: str) -> dict | None:
        entry = next(r for r in rows if r["peak_assignment_id"] == row_id)
        return entry["provenance"].get(PEAK_FACTS, {}).get(FORMULA_STRUCTURES)

    def test_each_row_counts_its_own_neutral(self):
        rows = [
            row("pa-1", "H2SO4", ion="HSO4-"),
            row("pa-2", "C2HF3O2", mz=112.98559, peak="p-2", ion="C2F3O2-"),
            row("pa-3", mz=300.0, peak="p-3"),
            line_of("pa-1"),
        ]
        run(rows)
        assert self.structures(rows, "pa-1") == {
            "count": 1,
            "peroxide": False,
            "rules": ENUM_RULES,
            "detail": "1 structure (enumeration)",
        }
        assert self.structures(rows, "pa-2")["count"] == 15
        assert self.structures(rows, "pa-3") == {
            "count": None,
            "peroxide": False,
            "rules": ENUM_RULES,
            "detail": "not enumerated: 12 non-terminal atoms, more than 6",
        }
        assert self.structures(rows, "pa-1-13C") is None

    def test_a_round_counts_the_neutral_the_row_holds_then(self):
        # The judging loop tiers the ledger again each round, and starts the
        # facts afresh: the count is the row's formula's of that round.
        rows = [row("pa-1", "H2SO4", ion="HSO4-")]
        run(rows)
        rows[0]["assigned_formula"] = "HNO2"
        run(rows)
        assert self.structures(rows, "pa-1")["count"] == 2


class TestEveryCommittedRowSaysWhy:
    def test_a_row_that_keeps_its_tier_says_what_it_kept_it_on(self):
        rows = [row("pa-1", channels=["[M+H]+", "[M+NH4]+"])]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert rules_on(rows, "pa-1")

    def test_a_row_nothing_was_measured_for_still_carries_a_reason(self):
        # An imported ledger, or one written before this pass existed. The
        # reason is honest about being an absence rather than a finding.
        rows = [row("pa-1", density=None, provenance={"cross_channel": None})]
        rows[0]["provenance"]["cross_channel"] = None
        run(rows)
        assert rules_on(rows, "pa-1") == {REASON_NOT_MEASURED}
        assert tier_of(rows, "pa-1") == "assigned"

    def test_an_isotopologue_with_no_owner_still_carries_a_reason(self):
        # Curated isotopologue rows can be committed with no owner recorded.
        # There is no owner's answer to carry, so the row says so - and keeps
        # the tier its evidence earned, since an absence takes nothing.
        rows = [row("pa-kid", RADICAL, role="iso_child", source="curated")]
        summary = run(rows)
        assert rules_on(rows, "pa-kid") == {REASON_NOT_MEASURED}
        assert tier_of(rows, "pa-kid") == "assigned"
        assert summary["capped_isotopologues"] == 0
        assert summary["capped_isotopologues_after_earlier_pass"] == 0

    def test_an_uncommitted_row_is_left_alone(self):
        rows = [
            {"peak_assignment_id": "pa-1", "role": "unassigned", "tier": "unassigned"}
        ]
        summary = run(rows)
        assert summary["committed_m0"] == 0
        assert "provenance" not in rows[0]


class TestTheRadicalRule:
    def test_an_odd_electron_neutral_loses_the_top_tier(self):
        rows = [row("pa-1", RADICAL)]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_ODD_ELECTRON in rules_on(rows, "pa-1")

    def test_no_amount_of_corroboration_rescues_one(self):
        # The gate finds none that does: 0 of 1,794 such rows are confirmed,
        # whether or not a second channel saw the neutral.
        rows = [row("pa-1", RADICAL, channels=["[M+H]+", "[M+NH4]+", "[M-H]-"])]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"

    @pytest.mark.parametrize(
        "named", [LISTED, {}], ids=["a reference list", "the target library"]
    )
    def test_whoever_names_it_it_is_capped(self, named):
        # Decision MAS-979: a cap on the ion, asked of every row. A list's row
        # used to be exempt; the target library's row still shows its match.
        rows = [
            row("pa-1", RADICAL, source="database", compound="tc-1", provenance=named)
        ]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_ODD_ELECTRON in rules_on(rows, "pa-1")
        assert (rows[0]["assigned_formula"], rows[0]["target_compound_id"]) == (
            RADICAL,
            "tc-1",
        )

    def test_a_closed_shell_neutral_is_untouched(self):
        rows = [row("pa-1", PLAIN, channels=SEEN_TWICE)]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"

    def test_an_unreadable_formula_is_never_demoted_on_a_test_that_could_not_run(self):
        rows = [row("pa-1", "O3^N", ion=None)]
        run(rows)
        assert REASON_ODD_ELECTRON not in rules_on(rows, "pa-1")


#: A run's mechanisms as the tiering pass is handed them: the finder's
#: spelling, by the id a row carries.
CHANNELS = {
    "m-nitrate": "[M+NO3]-",
    "m-labelled": "[M+[15N]O3]-",
    "m-acid-cluster": "[M+HNO3+NO3]-",
    "m-deprotonation": "[M-H]-",
    "m-bromide": "[M+Br]-",
    "m-carbonate": "[M+CO3]-",
    "m-iodide": "[M+I]-",
    "m-dibromide": "[M+Br2]-",
}


def cluster(
    row_id: str, formula: str = "C10H16", mechanism: str = "m-nitrate", **kwargs
) -> dict:
    """A committed row read through one of :data:`CHANNELS`.

    Seen through a second channel unless a test says otherwise: what these rules
    doubt is the ion, and a row one peak alone saw would be capped for that too.
    """
    kwargs.setdefault("channels", ["[M+NO3]-", "[M-H]-"])
    entry = row(row_id, formula, ion=None, **kwargs)
    entry["ionization_mechanism_id"] = mechanism
    return entry


class TestAClusterWithNothingToHoldOnTo:
    def test_nitrate_on_a_neutral_with_no_oxygen_loses_the_top_tier(self):
        rows = [cluster("pa-1")]
        summary = run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_OXYGEN_FREE_CLUSTER in rules_on(rows, "pa-1")
        assert summary["capped"] == 1
        assert summary["capped_by_rule"] == {REASON_OXYGEN_FREE_CLUSTER: 1}

    @pytest.mark.parametrize("mechanism", ["m-labelled", "m-acid-cluster"])
    def test_every_nitrate_cluster_is_asked(self, mechanism):
        rows = [cluster("pa-1", mechanism=mechanism)]
        run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "candidate"

    def test_the_row_keeps_its_reading(self):
        # What was measured on the peak still fits: the reading stays, and only
        # the tier the run stands behind it at goes.
        rows = [cluster("pa-1")]
        run(rows, notation_by_id=CHANNELS)
        assert rows[0]["assigned_formula"] == "C10H16"
        assert rows[0]["ionization_mechanism_id"] == "m-nitrate"

    def test_one_oxygen_is_enough_to_hold_on_to(self):
        rows = [cluster("pa-1", "C10H16O")]
        run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_OXYGEN_FREE_CLUSTER not in rules_on(rows, "pa-1")

    @pytest.mark.parametrize(
        "mechanism", ["m-deprotonation", "m-bromide", "m-carbonate"]
    )
    def test_a_reading_through_another_channel_is_not_asked(self, mechanism):
        rows = [cluster("pa-1", mechanism=mechanism)]
        run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_OXYGEN_FREE_CLUSTER not in rules_on(rows, "pa-1")

    def test_a_reference_list_s_row_is_asked(self):
        # A list names a compound, not the channel it is seen through.
        rows = [cluster("pa-1", source="database", provenance=LISTED)]
        run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_OXYGEN_FREE_CLUSTER in rules_on(rows, "pa-1")

    def test_a_target_library_row_is_asked_too(self):
        # It used to be exempt, as the cluster somebody chose to watch; a cap on
        # the ion is asked of every row (decision MAS-979).
        rows = [cluster("pa-1", "HBr", source="database", compound="compound-7")]
        run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_OXYGEN_FREE_CLUSTER in rules_on(rows, "pa-1")

    def test_a_second_channel_does_not_rescue_it(self):
        # What the rule doubts is the ion, not whether the neutral was seen.
        rows = [cluster("pa-1", channels=["[M+NO3]-", "[M-H]-"])]
        run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "candidate"

    def test_a_channel_the_run_does_not_name_is_not_asked(self):
        rows = [cluster("pa-1", mechanism="m-unknown")]
        run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "assigned"

    def test_without_the_run_s_mechanisms_no_row_is_asked(self):
        rows = [cluster("pa-1")]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"

    def test_its_isotopologues_follow_it_down(self):
        rows = [
            cluster("pa-1"),
            cluster("pa-kid", role="iso_child", owner="pa-1", mz=182.07),
        ]
        summary = run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-kid") == "candidate"
        assert rules_on(rows, "pa-kid") == {REASON_INHERITED}
        assert inherited_caps(rows, "pa-kid") is True
        assert summary["capped_isotopologues"] == 1

    def test_an_uncapped_owner_s_isotopologue_says_it_is_not_capped(self):
        # The line's reason reads the owner's verdict either way (MAS-1325):
        # an owner left at the top tier leaves a reason that caps nothing.
        rows = [
            cluster("pa-1", mechanism="m-unknown"),
            cluster("pa-kid", role="iso_child", owner="pa-1", mz=182.07),
        ]
        run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-kid") == "assigned"
        assert rules_on(rows, "pa-kid") == {REASON_INHERITED}
        assert inherited_caps(rows, "pa-kid") is False

    def test_the_reason_names_the_neutral_and_the_channel(self):
        rows = [cluster("pa-1", mechanism="m-labelled")]
        run(rows, notation_by_id=CHANNELS)
        (detail,) = [
            reason["detail"]
            for reason in rows[0]["provenance"]["tier_reasons"]
            if reason["rule"] == REASON_OXYGEN_FREE_CLUSTER
        ]
        assert "C10H16" in detail
        assert "[M+[15N]O3]-" in detail


def halide(
    row_id: str, formula: str = "BrI", mechanism: str = "m-bromide", **kwargs
) -> dict:
    """A reference list's row read through one of :data:`CHANNELS`: one whose
    neutral a list names, so the caps on its composition spare it."""
    kwargs.setdefault("source", "database")
    kwargs.setdefault("provenance", LISTED)
    return cluster(row_id, formula, mechanism, **kwargs)


class TestAPolyhalideTheSourceCanMakeToo:
    def test_a_halogen_through_a_halide_loses_the_top_tier(self):
        rows = [halide("pa-1")]
        summary = run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_POLYHALIDE_CLUSTER in rules_on(rows, "pa-1")
        assert summary["capped"] == 1
        assert summary["capped_by_rule"] == {REASON_POLYHALIDE_CLUSTER: 1}

    @pytest.mark.parametrize(
        "formula, mechanism",
        [("I2", "m-bromide"), ("ClI", "m-iodide"), ("BrI", "m-dibromide")],
    )
    def test_every_halogen_through_every_halide_is_asked(self, formula, mechanism):
        rows = [halide("pa-1", formula, mechanism)]
        run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "candidate"

    def test_the_row_keeps_its_reading(self):
        # The air's IBr is measured this way too: the reading stays, and only
        # the tier the run stands behind it at goes.
        rows = [halide("pa-1")]
        run(rows, notation_by_id=CHANNELS)
        assert rows[0]["assigned_formula"] == "BrI"
        assert rows[0]["ionization_mechanism_id"] == "m-bromide"

    @pytest.mark.parametrize("formula", ["HBr", "HOI", "CH2Br2"])
    def test_a_neutral_with_anything_but_halogens_is_not_asked(self, formula):
        rows = [halide("pa-1", formula)]
        run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_POLYHALIDE_CLUSTER not in rules_on(rows, "pa-1")

    @pytest.mark.parametrize(
        "mechanism", ["m-nitrate", "m-deprotonation", "m-carbonate"]
    )
    def test_a_reading_through_another_channel_is_not_asked(self, mechanism):
        rows = [halide("pa-1", mechanism=mechanism)]
        run(rows, notation_by_id=CHANNELS)
        assert REASON_POLYHALIDE_CLUSTER not in rules_on(rows, "pa-1")

    def test_a_target_library_row_is_asked_too(self):
        # Exempt until decision MAS-979; no list names this one, so the
        # carbon-free signature asks it as well.
        rows = [halide("pa-1", compound="compound-7", provenance={})]
        run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "candidate"
        assert {REASON_POLYHALIDE_CLUSTER, "carbon_free"} <= rules_on(rows, "pa-1")

    def test_a_second_channel_does_not_rescue_it(self):
        # What the rule doubts is where the ion came from, not whether the
        # neutral was seen.
        rows = [halide("pa-1", channels=["[M+Br]-", "[M+I]-"])]
        run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-1") == "candidate"

    def test_without_the_run_s_mechanisms_no_row_is_asked(self):
        rows = [halide("pa-1")]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"

    def test_its_isotopologues_follow_it_down(self):
        rows = [
            halide("pa-1"),
            halide("pa-kid", role="iso_child", owner="pa-1", mz=286.74),
        ]
        summary = run(rows, notation_by_id=CHANNELS)
        assert tier_of(rows, "pa-kid") == "candidate"
        assert rules_on(rows, "pa-kid") == {REASON_INHERITED}
        assert inherited_caps(rows, "pa-kid") is True
        assert summary["capped_isotopologues"] == 1

    def test_the_reason_names_the_neutral_and_the_channel(self):
        rows = [halide("pa-1")]
        run(rows, notation_by_id=CHANNELS)
        (detail,) = [
            reason["detail"]
            for reason in rows[0]["provenance"]["tier_reasons"]
            if reason["rule"] == REASON_POLYHALIDE_CLUSTER
        ]
        assert "BrI" in detail
        assert "[M+Br]-" in detail


class TestTheDensityRule:
    def test_a_contested_lone_reading_loses_the_top_tier(self):
        rows = [row("pa-1", density=DENSITY_LIMIT)]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_CANDIDATE_DENSITY in rules_on(rows, "pa-1")

    def test_a_second_channel_keeps_it(self):
        # Density says the peak alone cannot decide. A second channel is
        # evidence from outside the peak, which is exactly what settles it.
        rows = [row("pa-1", density=DENSITY_LIMIT, channels=["[M+H]+", "[M+NH4]+"])]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"

    def test_a_series_of_the_batch_keeps_it(self):
        # A homologue one unit away is evidence from outside the peak too, and
        # it names this formula among the rivals.
        rows = [row("pa-1", density=DENSITY_LIMIT, provenance={SERIES: SERIES_BLOCK})]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_CANDIDATE_DENSITY not in rules_on(rows, "pa-1")

    def test_a_series_on_a_faint_peak_still_keeps_it(self):
        # The S/N floor is the lone-peak rule's alone (MAS-1270): the row is
        # held by one peak being all that saw it, not by its rivals.
        rows = [
            row(
                "pa-1",
                density=DENSITY_LIMIT,
                provenance={SERIES: SERIES_BLOCK, "base_snr": 3.0},
            )
        ]
        summary = run(rows)
        assert REASON_CANDIDATE_DENSITY not in rules_on(rows, "pa-1")
        assert summary["capped_by_rule"] == {REASON_LONE_PEAK: 1}

    def test_an_uncontested_reading_keeps_it(self):
        # Its 13C line is the second observation; density does not count it.
        rows = [row("pa-1", density=DENSITY_LIMIT - 1), line_of("pa-1")]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"

    def test_a_row_with_no_density_recorded_is_not_demoted(self):
        rows = [row("pa-1", density=None)]
        run(rows)
        assert REASON_CANDIDATE_DENSITY not in rules_on(rows, "pa-1")

    def test_the_count_is_in_the_reason(self):
        rows = [row("pa-1", density=4)]
        run(rows)
        entry = rows[0]["provenance"]["tier_reasons"]
        detail = next(
            r["detail"] for r in entry if r["rule"] == REASON_CANDIDATE_DENSITY
        )
        assert "4" in detail


class TestTheContextPriors:
    """Step 3.6: a shape the context holds only on corroboration."""

    #: Sulfur in an alpha-pinene chamber with no sulfur source.
    SULFUR = "C10H16O5S"
    #: The nitrogen-rich C2 family of a nitrogen-free cylinder.
    NITROGEN = "C2H4N2"

    def reason(self, rows: list[dict], row_id: str = "pa-1") -> dict:
        return next(
            r for r in reasons_of(rows, row_id) if r["rule"] == REASON_CONTEXT_PRIOR
        )

    def test_a_sulfur_formula_seen_twice_by_its_13c_line_is_still_a_candidate(self):
        # The 13C line is a second observation (decision 25) and keeps the
        # lone-peak rule quiet; it proves the carbon count, not the sulfur.
        rows = [row("pa-1", self.SULFUR), line_of("pa-1")]
        summary = run(rows, context=presets.AMBIENT_AIR)
        assert tier_of(rows, "pa-1") == "candidate"
        assert rules_on(rows, "pa-1") >= {REASON_CONTEXT_PRIOR}
        assert REASON_LONE_PEAK not in rules_on(rows, "pa-1")
        assert summary["capped_by_rule"] == {REASON_CONTEXT_PRIOR: 1}
        # Its isotopologue follows it down.
        assert tier_of(rows, "pa-1-13C") == "candidate"

    def test_the_reason_names_the_shape_and_what_was_not_seen(self):
        rows = [row("pa-1", self.SULFUR), line_of("pa-1")]
        run(rows, context=presets.CHAMBER)
        assert self.reason(rows) == {
            "rule": REASON_CONTEXT_PRIOR,
            "detail": (
                "C10H16O5S carries sulfur, which the chamber context holds only "
                "on corroboration: no second channel of this run committed the "
                "same neutral, no series of its batch anchors it, and no 34S "
                "line of its own is committed with it"
            ),
            "caps": True,
        }

    def test_an_odd_nitrogen_formula_is_held_and_named(self):
        rows = [row("pa-1", self.NITROGEN), line_of("pa-1")]
        run(rows, context=presets.AMBIENT_AIR)
        assert tier_of(rows, "pa-1") == "candidate"
        assert self.reason(rows)["detail"].startswith(
            "C2H4N2 carries two or more nitrogens and fewer than two oxygens per "
            "nitrogen, which the ambient air context"
        )
        assert self.reason(rows)["detail"].endswith(
            "no 15N line of its own is committed with it"
        )

    @pytest.mark.parametrize("label", ["34S", "13C+34S", "33S"])
    def test_a_line_of_its_own_sulfur_keeps_it(self, label):
        rows = [row("pa-1", self.SULFUR), line_of("pa-1", label=label)]
        run(rows, context=presets.AMBIENT_AIR)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_CONTEXT_PRIOR not in rules_on(rows, "pa-1")

    def test_a_15n_line_keeps_an_odd_nitrogen_formula(self):
        rows = [row("pa-1", self.NITROGEN), line_of("pa-1", label="15N")]
        run(rows, context=presets.AMBIENT_AIR)
        assert tier_of(rows, "pa-1") == "assigned"

    def test_a_line_that_does_not_follow_its_owner_corroborates_nothing(self):
        rows = [
            row("pa-1", self.SULFUR),
            line_of("pa-1", label="34S", tracking=TRACKING_UNTRACKED),
        ]
        run(rows, context=presets.AMBIENT_AIR)
        assert REASON_CONTEXT_PRIOR in rules_on(rows, "pa-1")

    def test_a_merged_tof_line_names_no_element(self):
        # The M+2 peak of a TOF holds 34S, 13C2 and 18O together.
        rows = [row("pa-1", self.SULFUR), line_of("pa-1", label="M+2")]
        run(rows, context=presets.AMBIENT_AIR)
        assert REASON_CONTEXT_PRIOR in rules_on(rows, "pa-1")

    def test_each_prior_needs_its_own_element_line(self):
        rows = [row("pa-1", "C3H6N2S"), line_of("pa-1", label="34S")]
        run(rows, context=presets.AMBIENT_AIR)
        detail = self.reason(rows)["detail"]
        assert "two or more nitrogens" in detail
        assert "carries sulfur" not in detail
        assert "no 15N line" in detail

    def test_a_second_channel_keeps_it(self):
        rows = [row("pa-1", self.SULFUR, channels=SEEN_TWICE)]
        run(rows, context=presets.AMBIENT_AIR)
        assert tier_of(rows, "pa-1") == "assigned"

    def test_a_series_of_the_batch_keeps_it(self):
        rows = [
            row("pa-1", self.SULFUR, provenance={SERIES: SERIES_BLOCK}),
        ]
        run(rows, context=presets.AMBIENT_AIR)
        assert tier_of(rows, "pa-1") == "assigned"

    def test_a_series_on_a_faint_peak_still_keeps_it(self):
        # The S/N floor is the lone-peak rule's alone (MAS-1270).
        rows = [
            row(
                "pa-1",
                self.SULFUR,
                provenance={SERIES: SERIES_BLOCK, "base_snr": 3.0},
            ),
        ]
        summary = run(rows, context=presets.AMBIENT_AIR)
        assert REASON_CONTEXT_PRIOR not in rules_on(rows, "pa-1")
        assert summary["capped_by_rule"] == {REASON_LONE_PEAK: 1}

    def test_a_row_a_list_names_is_not_asked(self):
        rows = [row("pa-1", self.SULFUR, source="database", provenance=LISTED)]
        run(rows, context=presets.AMBIENT_AIR)
        assert REASON_CONTEXT_PRIOR not in rules_on(rows, "pa-1")
        assert tier_of(rows, "pa-1") == "assigned"

    @pytest.mark.parametrize(
        "named",
        [None, {"reference_identities": []}],
        ids=["no list record", "an empty list record"],
    )
    def test_a_row_only_the_target_library_names_is(self, named):
        rows = [
            row(
                "pa-1", self.SULFUR, source="database", compound="dms", provenance=named
            )
        ]
        run(rows, context=presets.AMBIENT_AIR)
        assert REASON_CONTEXT_PRIOR in rules_on(rows, "pa-1")
        assert tier_of(rows, "pa-1") == "candidate"
        assert rows[0]["assigned_formula"] == self.SULFUR

    def test_a_context_without_the_prior_asks_nothing(self):
        rows = [row("pa-1", self.NITROGEN), line_of("pa-1")]
        run(rows, context=presets.URONIUM)
        assert tier_of(rows, "pa-1") == "assigned"
        rows = [row("pa-1", self.SULFUR), line_of("pa-1")]
        run(rows, context=presets.FOOD)
        assert tier_of(rows, "pa-1") == "assigned"

    def test_no_context_asks_nothing(self):
        rows = [row("pa-1", self.SULFUR), line_of("pa-1")]
        summary = run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert summary["context_priors"] == {"context": None, "priors": []}

    def test_a_row_whose_channels_were_never_recorded_is_not_asked(self):
        rows = [row("pa-1", self.SULFUR), line_of("pa-1")]
        rows[0]["provenance"]["cross_channel"] = None
        run(rows, context=presets.AMBIENT_AIR)
        assert REASON_CONTEXT_PRIOR not in rules_on(rows, "pa-1")

    def test_the_run_records_the_priors_it_asked(self):
        summary = run([row("pa-1")], context=presets.URONIUM)
        assert summary["context_priors"] == {
            "context": "uronium",
            "priors": ["sulfur"],
        }

    @pytest.mark.parametrize(
        "label, element, named",
        [
            ("34S", "S", True),
            ("13C+34S", "S", True),
            ("13C", "S", False),
            ("32S", "S", False),
            ("15N", "N", True),
            ("13C2", "N", False),
            ("M+2", "S", False),
            (None, "S", False),
        ],
    )
    def test_which_labels_name_an_element(self, label, element, named):
        assert names_element(label, element) is named


class TestTheOrganonitrateSkeleton:
    """Step 3.6's rider: a reading only an organonitrate's skeleton admits."""

    #: A C5 dinitrate: O/C 1.6 against ambient air's 1.5, and an oxygen
    #: lattice as a formula; a C5 diol as its skeleton.
    DINITRATE = "C5H8N2O8"

    def reason(self, rows: list[dict], row_id: str = "pa-1") -> dict:
        return next(
            r for r in reasons_of(rows, row_id) if r["rule"] == REASON_NOX_SKELETON
        )

    def test_a_reading_only_the_skeleton_admits_is_a_candidate(self):
        rows = [row("pa-1", self.DINITRATE, channels=SEEN_TWICE)]
        summary = run(rows, context=presets.AMBIENT_AIR, nox_skeleton=True)
        assert tier_of(rows, "pa-1") == "candidate"
        assert summary["capped_by_rule"] == {REASON_NOX_SKELETON: 1}
        assert summary["nox_skeleton"] is True
        assert self.reason(rows) == {
            "rule": REASON_NOX_SKELETON,
            "detail": (
                "C5H8N2O8 passes the ambient air context's windows only as the "
                "carbon skeleton of its two organonitrate groups, C5H10O4, and "
                "is spared the oxygen lattice signature only on that skeleton: a "
                "reading the skeleton admits is a candidate at most"
            ),
            "caps": True,
        }

    def test_the_lattice_is_named_by_the_skeleton_rule_not_as_a_signature(self):
        rows = [row("pa-1", self.DINITRATE, channels=SEEN_TWICE)]
        run(rows, context=presets.AMBIENT_AIR, nox_skeleton=True)
        assert "oxygen_lattice" not in rules_on(rows, "pa-1")
        rows = [row("pa-1", self.DINITRATE, channels=SEEN_TWICE)]
        run(rows, context=presets.AMBIENT_AIR)
        assert "oxygen_lattice" in rules_on(rows, "pa-1")

    def test_its_isotopologue_follows_it(self):
        rows = [
            row("pa-1", self.DINITRATE, channels=SEEN_TWICE),
            line_of("pa-1", formula=self.DINITRATE),
        ]
        run(rows, context=presets.AMBIENT_AIR, nox_skeleton=True)
        assert tier_of(rows, "pa-1-13C") == "candidate"

    def test_a_formula_inside_the_windows_is_untouched(self):
        rows = [row("pa-1", "C10H17NO4", channels=SEEN_TWICE)]
        run(rows, context=presets.AMBIENT_AIR, nox_skeleton=True)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_NOX_SKELETON not in rules_on(rows, "pa-1")

    def test_a_run_that_does_not_read_the_skeleton_asks_nothing(self):
        rows = [row("pa-1", "C6H5NO3", channels=SEEN_TWICE)]
        summary = run(rows, context=presets.AMBIENT_AIR)
        assert REASON_NOX_SKELETON not in rules_on(rows, "pa-1")
        assert summary["nox_skeleton"] is False

    def test_a_row_a_list_names_is_not_asked(self):
        rows = [row("pa-1", self.DINITRATE, source="database", provenance=LISTED)]
        run(rows, context=presets.AMBIENT_AIR, nox_skeleton=True)
        assert REASON_NOX_SKELETON not in rules_on(rows, "pa-1")
        assert tier_of(rows, "pa-1") == "assigned"

    def test_a_row_only_the_target_library_names_is(self):
        rows = [row("pa-1", self.DINITRATE, source="database", compound="c-1")]
        run(rows, context=presets.AMBIENT_AIR, nox_skeleton=True)
        assert REASON_NOX_SKELETON in rules_on(rows, "pa-1")
        assert tier_of(rows, "pa-1") == "candidate"


class TestOnePeakIsNotEnough:
    """Decision 25: a row at assigned names what saw it twice."""

    def reason(self, rows: list[dict], rule: str, row_id: str = "pa-1") -> dict:
        return next(r for r in reasons_of(rows, row_id) if r["rule"] == rule)

    def test_a_lone_peak_from_the_search_loses_the_top_tier(self):
        rows = [row("pa-1")]
        summary = run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert summary["capped_by_rule"] == {REASON_LONE_PEAK: 1}

    def test_the_reason_says_what_was_not_seen(self):
        rows = [row("pa-1", "C11H11N3O11S")]
        run(rows)
        assert self.reason(rows, REASON_LONE_PEAK) == {
            "rule": REASON_LONE_PEAK,
            "detail": (
                "one peak is all that saw C11H11N3O11S: no other line of its "
                "isotope pattern is committed, no second channel of this run "
                "committed the same neutral, no series of its batch anchors it, "
                "and it was not matched from a list"
            ),
            "caps": True,
        }

    def test_a_line_of_its_own_keeps_it(self):
        rows = [row("pa-1"), line_of("pa-1")]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert self.reason(rows, REASON_SECOND_LINE)["detail"] == (
            "a second line of its isotope pattern is committed with it, "
            "13C at m/z 182.0741"
        )

    def test_several_lines_are_named(self):
        rows = [
            row("pa-1"),
            line_of("pa-1", mz=182.0741),
            line_of("pa-1", label="18O", mz=183.0750),
            line_of("pa-1", label="13C2", mz=183.0774),
            line_of("pa-1", label="13C18O", mz=184.0783),
        ]
        run(rows)
        assert self.reason(rows, REASON_SECOND_LINE)["detail"] == (
            "4 other lines of its isotope pattern are committed with it (13C at "
            "m/z 182.0741, 18O at m/z 183.0750, 13C2 at m/z 183.0774, ...)"
        )

    def test_a_second_channel_keeps_it(self):
        rows = [row("pa-1", channels=SEEN_TWICE)]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_CORROBORATED in rules_on(rows, "pa-1")
        assert REASON_LONE_PEAK not in rules_on(rows, "pa-1")

    def test_a_series_of_the_batch_keeps_it_and_names_it(self):
        rows = [row("pa-1", provenance={SERIES: SERIES_BLOCK})]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_LONE_PEAK not in rules_on(rows, "pa-1")
        assert self.reason(rows, REASON_SERIES_ANCHOR) == {
            "rule": REASON_SERIES_ANCHOR,
            "detail": (
                "a homologous series of its batch anchors it: one CH2 heavier "
                "than C5H10O6, which the batch holds at assigned"
            ),
            "caps": False,
        }

    def test_a_series_does_not_lift_a_peak_under_the_floor(self):
        # MAS-1270: under S/N 4 the rows a series lifted agreed with the
        # reference clearly worse than the engine's own.
        assert SERIES_LIFT_MIN_SNR == 4.0
        rows = [row("pa-1", provenance={SERIES: SERIES_BLOCK, "base_snr": 3.9})]
        summary = run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert summary["capped_by_rule"] == {REASON_LONE_PEAK: 1}
        assert self.reason(rows, REASON_LONE_PEAK) == {
            "rule": REASON_LONE_PEAK,
            "detail": (
                "one peak is all that saw C6H12O6: no other line of its isotope "
                "pattern is committed, no second channel of this run committed "
                "the same neutral, a series of its batch names it, but its "
                "peak's signal-to-noise of 3.9 is under the 4 a series lifts a "
                "lone peak from, and it was not matched from a list"
            ),
            "caps": True,
        }
        # It keeps its series record, so the reading still shows the series.
        assert rows[0]["provenance"][SERIES] == SERIES_BLOCK

    def test_a_series_lifts_a_peak_at_the_floor(self):
        rows = [row("pa-1", provenance={SERIES: SERIES_BLOCK, "base_snr": 4.0})]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_LONE_PEAK not in rules_on(rows, "pa-1")
        assert REASON_SERIES_ANCHOR in rules_on(rows, "pa-1")

    @pytest.mark.parametrize("snr", [None, float("nan"), "3.0", True])
    def test_a_series_lifts_a_peak_with_no_recorded_snr(self, snr):
        # The floor fails open, as the rule does on a row with no channels.
        provenance = {SERIES: SERIES_BLOCK}
        if snr is not None:
            provenance["base_snr"] = snr
        rows = [row("pa-1", provenance=provenance)]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_SERIES_ANCHOR in rules_on(rows, "pa-1")

    @pytest.mark.parametrize(
        "escape, kept_on",
        [
            ({"channels": SEEN_TWICE}, REASON_CORROBORATED),
            (
                {
                    "source": "database",
                    "compound": "compound-7",
                    "provenance": {"reference_identities": [{"name": "glucose"}]},
                },
                REASON_ON_A_LIST,
            ),
            ("line", REASON_SECOND_LINE),
        ],
    )
    def test_another_escape_under_the_floor_is_unchanged(self, escape, kept_on):
        provenance = {SERIES: SERIES_BLOCK, "base_snr": 3.0}
        if escape == "line":
            rows = [row("pa-1", provenance=provenance), line_of("pa-1")]
        else:
            escape = dict(escape)
            provenance |= escape.pop("provenance", {})
            rows = [row("pa-1", provenance=provenance, **escape)]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_LONE_PEAK not in rules_on(rows, "pa-1")
        assert kept_on in rules_on(rows, "pa-1")

    def test_a_faint_peak_with_no_series_reads_as_before(self):
        rows = [row("pa-1", provenance={"base_snr": 3.0})]
        run(rows)
        assert (
            "no series of its batch anchors it"
            in (self.reason(rows, REASON_LONE_PEAK)["detail"])
        )

    @pytest.mark.parametrize(
        "block, named",
        [
            ({"depth": 2, "step": -1}, "two CH2 lighter than C5H10O6"),
            ({"depth": 4, "step": 1}, "4 CH2 heavier than C5H10O6"),
        ],
    )
    def test_the_series_reason_counts_its_steps(self, block, named):
        rows = [row("pa-1", provenance={SERIES: {**SERIES_BLOCK, **block}})]
        run(rows)
        assert named in self.reason(rows, REASON_SERIES_ANCHOR)["detail"]

    def test_a_series_record_without_its_chain_is_still_named(self):
        rows = [row("pa-1", provenance={SERIES: {"has_anchor": True, "unit": "O"}})]
        run(rows)
        assert self.reason(rows, REASON_SERIES_ANCHOR)["detail"] == (
            "a homologous series of its batch anchors it, in O"
        )

    @pytest.mark.parametrize(
        "block", [{**SERIES_BLOCK, "has_anchor": False}, "CH2", None]
    )
    def test_a_series_that_does_not_say_it_has_an_anchor_is_none(self, block):
        rows = [row("pa-1", provenance={SERIES: block})]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_SERIES_ANCHOR not in rules_on(rows, "pa-1")

    def test_a_series_lifts_no_other_rule(self):
        # A radical in a series is still a radical.
        rows = [
            row(
                "pa-1",
                RADICAL,
                ion="C6H12O6+",
                provenance={SERIES: SERIES_BLOCK},
            )
        ]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_ODD_ELECTRON in rules_on(rows, "pa-1")

    def test_the_target_library_alone_does_not_keep_it(self):
        # A target library is the user's and can hold anything (MAS-885): a
        # row only it names is asked as a search row is (MAS-1250).
        rows = [row("pa-1", source="database", compound="compound-7")]
        summary = run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert summary["capped_by_rule"] == {REASON_LONE_PEAK: 1}
        assert REASON_ON_A_LIST not in rules_on(rows, "pa-1")
        assert self.reason(rows, REASON_LONE_PEAK)["detail"] == (
            "one peak is all that saw C6H12O6: no other line of its isotope "
            "pattern is committed, no second channel of this run committed the "
            "same neutral, no series of its batch anchors it, and only the target "
            "library names it, which is no second observation"
        )

    @pytest.mark.parametrize(
        "escape, kept_on",
        [
            ({"channels": SEEN_TWICE}, REASON_CORROBORATED),
            ({"provenance": {SERIES: SERIES_BLOCK}}, REASON_SERIES_ANCHOR),
            ("line", REASON_SECOND_LINE),
        ],
    )
    def test_a_target_library_row_escapes_as_a_search_row_does(self, escape, kept_on):
        target = {"source": "database", "compound": "compound-7"}
        if escape == "line":
            rows = [row("pa-1", **target), line_of("pa-1")]
        else:
            rows = [row("pa-1", **target, **escape)]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_LONE_PEAK not in rules_on(rows, "pa-1")
        assert kept_on in rules_on(rows, "pa-1")
        assert REASON_ON_A_LIST not in rules_on(rows, "pa-1")

    def test_a_target_library_row_a_list_names_too_is_the_list_s(self):
        provenance = {"reference_identities": [{"name": "glucose"}]}
        rows = [
            row("pa-1", source="database", compound="compound-7", provenance=provenance)
        ]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_LONE_PEAK not in rules_on(rows, "pa-1")
        assert self.reason(rows, REASON_ON_A_LIST)["detail"] == (
            "matched from a reference list, as glucose"
        )

    @pytest.mark.parametrize(
        "identities, named",
        [
            (None, ""),
            ([{"name": "Pinonic acid"}], ", as Pinonic acid"),
            (
                [{"name": "Pinonic acid"}, {"name": "Pinalic-4-acid"}],
                ", as Pinonic acid and 1 more",
            ),
        ],
    )
    def test_a_reference_list_keeps_it_and_names_its_compound(self, identities, named):
        provenance = {"reference_identities": identities} if identities else None
        rows = [row("pa-1", "C10H16O3", source="database", provenance=provenance)]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert self.reason(rows, REASON_ON_A_LIST)["detail"] == (
            f"matched from a reference list{named}"
        )

    def test_a_line_that_does_not_follow_it_saw_something_else(self):
        # The mass gate's word for such a line is that it corroborates nothing:
        # a peak inside the matching window by coincidence.
        rows = [row("pa-1"), line_of("pa-1", tracking=TRACKING_UNTRACKED)]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert self.reason(rows, REASON_LONE_PEAK)["detail"] == (
            "one peak is all that saw C6H12O6: the line of its isotope pattern "
            "committed with it does not follow its mass error, even allowing for "
            "the line's own noise and the peaks close beside it, no second "
            "channel of this run committed the same neutral, no series of its "
            "batch anchors it, and it was not matched from a list"
        )

    def test_one_line_that_follows_it_is_enough_beside_one_that_does_not(self):
        rows = [
            row("pa-1"),
            line_of("pa-1", tracking=TRACKING_UNTRACKED),
            line_of("pa-1", label="18O", mz=183.0750, tracking=TRACKING_TRACKS),
        ]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert self.reason(rows, REASON_SECOND_LINE)["detail"].endswith(
            "18O at m/z 183.0750"
        )

    def test_a_line_in_doubt_is_still_a_line(self):
        # Faint, and placed as well as its noise lets it be.
        rows = [row("pa-1"), line_of("pa-1", tracking=TRACKING_IN_DOUBT)]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_SECOND_LINE in rules_on(rows, "pa-1")

    def test_its_isotopologue_follows_it_down(self):
        rows = [row("pa-1"), line_of("pa-1", "pa-kid", tracking=TRACKING_UNTRACKED)]
        summary = run(rows)
        assert tier_of(rows, "pa-kid") == "candidate"
        assert summary["capped_isotopologues"] == 1
        assert [r["rule"] for r in reasons_of(rows, "pa-kid")] == [
            REASON_ISOTOPOLOGUE_UNTRACKED,
            REASON_INHERITED,
        ]

    def test_a_line_of_another_row_is_not_its_own(self):
        rows = [
            row("pa-1"),
            row("pa-2", mz=300.0, channels=SEEN_TWICE),
            line_of("pa-2"),
        ]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert tier_of(rows, "pa-2") == "assigned"

    def test_a_row_its_evidence_put_lower_still_says_so(self):
        rows = [row("pa-1", tier="below_assignability")]
        summary = run(rows)
        assert tier_of(rows, "pa-1") == "below_assignability"
        assert self.reason(rows, REASON_LONE_PEAK)["caps"] is True
        assert summary["capped_by_rule"] == {}

    def test_a_row_whose_channels_were_never_recorded_is_not_asked(self):
        # Without the cross-channel pass's record the rule cannot tell a lone
        # peak from one a second channel saw, so it fails open.
        rows = [row("pa-1")]
        rows[0]["provenance"]["cross_channel"] = None
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_LONE_PEAK not in rules_on(rows, "pa-1")

    @pytest.mark.parametrize("source", ["manual", "reagent", None])
    def test_only_the_search_s_rows_are_asked(self, source):
        rows = [row("pa-1", source=source)]
        run(rows)
        assert REASON_LONE_PEAK not in rules_on(rows, "pa-1")

    def test_what_saw_it_twice_is_named_first(self):
        rows = [
            row("pa-1", channels=SEEN_TWICE, provenance={SERIES: SERIES_BLOCK}),
            line_of("pa-1"),
        ]
        run(rows)
        assert [r["rule"] for r in reasons_of(rows, "pa-1")] == [
            REASON_CORROBORATED,
            REASON_SECOND_LINE,
            REASON_SERIES_ANCHOR,
            REASON_NO_CLOSE_RIVAL,
        ]


class TestTheImplausibleFormula:
    def test_an_oxygen_lattice_loses_the_top_tier(self):
        rows = [row("pa-1", "C8H10O11", ion="C8H11O11+")]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert "oxygen_lattice" in rules_on(rows, "pa-1")

    def test_a_small_organic_acid_does_not(self):
        rows = [row("pa-1", "C3H4O4", ion="C3H5O4+", channels=SEEN_TWICE)]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"

    def test_a_carbon_free_formula_off_the_list_loses_it(self):
        # Closed-shell, so the radical rule has no opinion and the cap is this
        # signature's alone.
        rows = [row("pa-1", "H2S3", ion="HS3-")]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert "carbon_free" in rules_on(rows, "pa-1")
        assert REASON_ODD_ELECTRON not in rules_on(rows, "pa-1")

    def test_a_list_named_carbon_free_compound_is_not_capped_on_its_composition(
        self,
    ):
        # Decision MAS-979: a reference list's name spares a cap on the
        # compound's composition; the target library's alone does not.
        listed = [row("pa-1", "H2S3", ion="HS3-", source="database", provenance=LISTED)]
        targeted = [row("pa-1", "H2S3", ion="HS3-", source="database", compound="c-7")]
        run(listed)
        run(targeted)
        assert tier_of(listed, "pa-1") == "assigned"
        assert rules_on(listed, "pa-1") == {REASON_ON_A_LIST, REASON_NO_CLOSE_RIVAL}
        assert tier_of(targeted, "pa-1") == "candidate"
        assert "carbon_free" in rules_on(targeted, "pa-1")
        # The target's row still shows its match.
        assert targeted[0]["assigned_formula"] == "H2S3"
        assert targeted[0]["target_compound_id"] == "c-7"

    def test_a_list_named_radical_is_capped_on_its_ion(self):
        # Trisulfur the radical: spared the carbon-free signature by its list,
        # not the radical rule.
        rows = [row("pa-1", "HS3", ion="S3-", source="database", provenance=LISTED)]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_ODD_ELECTRON in rules_on(rows, "pa-1")
        assert "carbon_free" not in rules_on(rows, "pa-1")

    def test_a_list_named_oxygen_lattice_keeps_its_tier(self):
        # Peroxyacetyl nitrate has the lattice's shape and is a species these
        # sources are built to see. The same formula found by the untargeted
        # search, or named by the target library alone, is still capped.
        listed = [
            row("pa-1", "C2H3NO5", ion="C2H2NO5-", source="database", provenance=LISTED)
        ]
        found = [row("pa-2", "C2H3NO5", ion="C2H2NO5-")]
        targeted = [
            row("pa-3", "C2H3NO5", ion="C2H2NO5-", source="database", compound="c-1")
        ]
        for rows in (listed, found, targeted):
            run(rows)
        assert tier_of(listed, "pa-1") == "assigned"
        assert "oxygen_lattice" not in rules_on(listed, "pa-1")
        assert tier_of(found, "pa-2") == "candidate"
        assert "oxygen_lattice" in rules_on(found, "pa-2")
        assert tier_of(targeted, "pa-3") == "candidate"
        assert "oxygen_lattice" in rules_on(targeted, "pa-3")

    def test_the_rule_is_the_tables(self, monkeypatch):
        # Move the radical rule to the composition half and a list spares it.
        halves = dict(formula_shape.RULE_HALF)
        halves[REASON_ODD_ELECTRON] = formula_shape.HALF_COMPOSITION
        monkeypatch.setattr(formula_shape, "RULE_HALF", halves)
        rows = [row("pa-1", "HS3", ion="S3-", source="database", provenance=LISTED)]
        run(rows)
        assert REASON_ODD_ELECTRON not in rules_on(rows, "pa-1")


class TestTheNeighboursEnvelope:
    @staticmethod
    def pair(child_intensity: float) -> list[dict]:
        """A committed row on the 13C line of another committed row.

        C6H13O6+ predicts its 13C line 6.6% up at 182.0740; the second row sits
        there with a formula of its own.
        """
        return [
            row(
                "pa-owner",
                PLAIN,
                mz=181.0707,
                intensity=1000.0,
                ion="C6H13O6+",
                channels=SEEN_TWICE,
            ),
            # A closed-shell neutral seen twice, so nothing but this rule has an
            # opinion about the second row.
            row(
                "pa-child",
                PLAIN,
                mz=182.07404,
                intensity=child_intensity,
                ion="C6H13O6+",
                channels=SEEN_TWICE,
            ),
        ]

    def test_a_peak_a_neighbour_predicts_loses_the_top_tier(self):
        rows = self.pair(child_intensity=40.0)
        run(rows)
        assert tier_of(rows, "pa-child") == "candidate"
        assert REASON_ENVELOPE_NEIGHBOUR in rules_on(rows, "pa-child")
        assert tier_of(rows, "pa-owner") == "assigned"

    def test_a_peak_far_taller_than_the_line_is_its_own_compound(self):
        # Height is what makes this a rule rather than a mass coincidence: a
        # spectrum is dense enough that some committed peak sits one 13C spacing
        # above another most of the time.
        rows = self.pair(child_intensity=1000.0)
        run(rows)
        assert tier_of(rows, "pa-child") == "assigned"

    def test_the_tolerance_is_where_the_line_stops_accounting_for_the_peak(self):
        # The owner predicts its 13C line at 6.6% of its own, so 66 counts here.
        predicted = 1000.0 * 0.066
        inside = self.pair(child_intensity=predicted * LINE_EXPLAINS_AT_MOST * 0.9)
        run(inside)
        assert tier_of(inside, "pa-child") == "candidate"

        outside = self.pair(child_intensity=predicted * LINE_EXPLAINS_AT_MOST * 1.1)
        run(outside)
        assert tier_of(outside, "pa-child") == "assigned"

    def test_a_doubly_charged_neighbour_predicts_its_line_half_a_unit_up(self):
        # C6H14O6++, glucose with two protons, puts its 13C line 0.5017 up at
        # 6.6% of its own: the peak there is its line, and the peak a whole
        # unit up is not.
        owner = row(
            "pa-owner",
            PLAIN,
            mz=91.03897,
            intensity=1000.0,
            ion="C6H14O6++",
            channels=SEEN_TWICE,
        )
        half = row("pa-half", PLAIN, mz=91.54065, intensity=40.0, channels=SEEN_TWICE)
        whole = row("pa-whole", PLAIN, mz=92.04233, intensity=40.0, channels=SEEN_TWICE)
        rows = [owner, half, whole]
        run(rows)
        assert tier_of(rows, "pa-half") == "candidate"
        assert REASON_ENVELOPE_NEIGHBOUR in rules_on(rows, "pa-half")
        assert tier_of(rows, "pa-whole") == "assigned"
        mzs, shares, labels = predicted_envelope("C6H14O6++", 0.01)
        assert mzs[labels.index("13C")] - mzs[0] == pytest.approx(
            1.003355 / 2, abs=1e-4
        )

    def test_the_halogens_of_an_ion_of_any_charge(self):
        from mascope_backend.api.new.peak_assignments.tiering import _halogens_of

        assert _halogens_of("C2H2Br2--") == ["Br"]
        assert _halogens_of("C2H3Br2-") == ["Br"]

    def test_a_lone_reading_predicts_nothing_for_anyone(self):
        rows = [row("pa-1")]
        run(rows)
        assert REASON_ENVELOPE_NEIGHBOUR not in rules_on(rows, "pa-1")

    def test_a_reading_is_never_its_own_isotope_line(self, monkeypatch):
        # Nothing in the rule makes that true - it holds because every isotope
        # substitution adds mass, so a predicted line cannot land back on the
        # peak it came from. That is a property of the predictor, so this pins
        # the rule against a predictor that returned a lighter line.
        import numpy as np

        from mascope_backend.api.new.peak_assignments import line_facts as module

        def lighter(ion_formula, charge, threshold, resolution):
            return (
                np.array([181.0707, 181.0707]),
                np.array([1.0, 1.0]),
                ["M0", "impossible"],
            )

        monkeypatch.setattr(module, "predict_resolved_isotopes", lighter)
        monkeypatch.setattr(
            module,
            "anchor_on_monoisotopic",
            lambda mzs, ints, labels: (mzs, ints, labels),
        )
        rows = [row("pa-1", PLAIN, mz=181.0707, intensity=1000.0, channels=SEEN_TWICE)]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"

    def test_two_rows_on_one_peak_are_not_each_other_s_isotope_line(self, monkeypatch):
        # And the same guard, keyed on the peak: an imported ledger may commit
        # two readings of one peak, and the second is that peak read differently
        # rather than the first one's isotope line.
        import numpy as np

        from mascope_backend.api.new.peak_assignments import line_facts as module

        def lighter(ion_formula, charge, threshold, resolution):
            return (
                np.array([181.0707, 181.0707]),
                np.array([1.0, 1.0]),
                ["M0", "impossible"],
            )

        monkeypatch.setattr(module, "predict_resolved_isotopes", lighter)
        monkeypatch.setattr(
            module,
            "anchor_on_monoisotopic",
            lambda mzs, ints, labels: (mzs, ints, labels),
        )
        rows = [
            row(
                "pa-a",
                PLAIN,
                peak="shared",
                mz=181.0707,
                intensity=1000.0,
                channels=SEEN_TWICE,
            ),
            row(
                "pa-b",
                PLAIN,
                peak="shared",
                mz=181.0707,
                intensity=1.0,
                channels=SEEN_TWICE,
            ),
        ]
        run(rows)
        assert tier_of(rows, "pa-a") == "assigned"
        assert tier_of(rows, "pa-b") == "assigned"

    def test_an_unparseable_ion_demotes_nothing(self):
        found = envelope_neighbours(
            [row("pa-1", ion="not an ion")],
            mz_tolerance_ppm=5.0,
            abundance_floor=0.01,
        )
        assert found == {}

    def test_an_envelope_is_read_relative_to_the_ion_s_own_line(self):
        # A dibromide's own line is a quarter of its envelope, and its
        # 79Br81Br line twice as tall as it: the heights the rule compares a
        # peak with are the ion's own line's multiples, not shares of the whole.
        mzs, shares, labels = predicted_envelope("C2H3Br2-", 0.01)
        assert labels[0] == "M0"
        assert shares[0] == pytest.approx(1.0)
        assert shares[labels.index("81Br")] == pytest.approx(1.95, abs=0.03)
        assert predicted_envelope("not an ion", 0.01) is None
        assert predicted_envelope("C2H3Br2", 0.01) is None


class TestWhatTheEarlierPassesDecided:
    @pytest.mark.parametrize(
        "block,expected",
        [
            ({"mass_gate": {"capped": True}}, REASON_OFF_CALIBRATION),
            (
                {
                    "cross_channel": {
                        "channels": ["[M+NH4]+"],
                        "ambiguous_nitrogen": {
                            "alternative": "C6H15NO6",
                            "via": "[M+H]+",
                        },
                    }
                },
                REASON_AMBIGUOUS_NITROGEN,
            ),
            (
                {
                    "cross_channel": {
                        "channels": ["[M+Br]-"],
                        "ambiguous_adduct": {
                            "alternative": "C6H13BrO6",
                            "via": "[M-H]-",
                        },
                    }
                },
                REASON_AMBIGUOUS_ADDUCT,
            ),
            (
                {
                    "cross_channel": {
                        "inherited_from": "pa-0",
                        "capped": "candidate",
                        "reason": "ambiguous_adduct",
                    }
                },
                REASON_AMBIGUOUS_ADDUCT,
            ),
            ({"minor_channel": {"capped": True}}, REASON_MINOR_CHANNEL),
        ],
    )
    def test_their_reasons_are_restated_in_one_vocabulary(self, block, expected):
        rows = [row("pa-1", tier="candidate", provenance=block)]
        run(rows)
        assert expected in rules_on(rows, "pa-1")

    @pytest.mark.parametrize(
        "source, isotopologue, detail",
        [
            (
                "untargeted",
                False,
                "committed through a channel this mode treats as secondary, "
                "with no second channel and no list behind it",
            ),
            (
                "untargeted",
                True,
                "committed through a channel this mode treats as secondary, "
                "with no second channel and no list behind it; its isotopologue "
                "gives the ion's carbon count, not which neutral clustered",
            ),
            (
                "database",
                False,
                "committed through a channel this mode treats as secondary, "
                "with no isotopologue and no second channel behind it",
            ),
        ],
        ids=["search", "search_with_line", "list"],
    )
    def test_the_minor_channel_cap_says_what_its_row_lacked(
        self, source, isotopologue, detail
    ):
        # Step 3.4: a search row wants a second channel or a list, and its
        # isotopologue is no answer; a list's reading wants a line or a second
        # channel, since the list already names its neutral.
        verdict = {"corroborated_by": None, "capped": True}
        if source == "untargeted":
            verdict["isotopologue"] = isotopologue
        rows = [
            row(
                "pa-1",
                tier="candidate",
                source=source,
                provenance={"minor_channel": verdict},
            )
        ]
        run(rows)
        (reason,) = [
            reason
            for reason in rows[0]["provenance"]["tier_reasons"]
            if reason["rule"] == REASON_MINOR_CHANNEL
        ]
        assert reason["detail"] == detail

    @pytest.mark.parametrize(
        "formula, alternative, via, detail",
        [
            (
                "C6H12O6",
                "C6H15NO6",
                "[M+H]+",
                "the same ion reads as C6H15NO6 through [M+H]+, which puts one more "
                "nitrogen on the analyte, and no second channel of this run "
                "settles the count",
            ),
            # Dimethylformamide through [M+H]+ is acrolein through [M+NH4]+: the doubt
            # runs the other way, and the sentence says which.
            (
                "C3H7NO",
                "C3H4O",
                "[M+NH4]+",
                "the same ion reads as C3H4O through [M+NH4]+, which puts one fewer "
                "nitrogen on the analyte, and no second channel of this run "
                "settles the count",
            ),
        ],
    )
    def test_the_nitrogen_reason_says_which_way_the_count_moves(
        self, formula, alternative, via, detail
    ):
        cross_channel = {
            "channels": ["[M+H]+"],
            "capped": True,
            "ambiguous_nitrogen": {"alternative": alternative, "via": via},
        }
        rows = [
            row(
                "pa-1",
                formula,
                tier="candidate",
                provenance={"cross_channel": cross_channel},
            )
        ]
        run(rows)
        (reason,) = [
            reason
            for reason in rows[0]["provenance"]["tier_reasons"]
            if reason["rule"] == REASON_AMBIGUOUS_NITROGEN
        ]
        assert reason["detail"] == detail

    def test_the_adduct_reason_names_the_other_molecule(self):
        cross_channel = {
            "channels": ["[M+Br]-"],
            "ambiguous_adduct": {"alternative": "CH3BrO2", "via": "[M-H]-"},
        }
        rows = [
            row(
                "pa-1",
                "CH2O2",
                tier="candidate",
                provenance={"cross_channel": cross_channel},
            )
        ]
        run(rows)
        (reason,) = [
            reason
            for reason in rows[0]["provenance"]["tier_reasons"]
            if reason["rule"] == REASON_AMBIGUOUS_ADDUCT
        ]
        assert reason["detail"] == (
            "the same ion reads as CH3BrO2 through [M-H]-, another molecule the "
            "spectrum cannot tell from this one, and no second channel of this "
            "run settles which"
        )
        assert reason["caps"] is True

    @pytest.mark.parametrize(
        "formula, ambiguity, detail",
        [
            # Its own molecule has no partner of its own to weigh.
            (
                "C7H6",
                {"alternative": "C7H8", "via": "[M-H]+", "shown": True, "ratio": None},
                "the same ion reads as C7H8 through [M-H]+, another molecule the "
                "spectrum cannot tell from this one, and the sample also commits "
                "C7H8 through one of the mode's own channels, so a second channel "
                "does not settle which",
            ),
            # Its own molecule shown more strongly, short of the margin.
            (
                "C5H8",
                {"alternative": "C5H6", "via": "[M+H]+", "shown": True, "ratio": 7.2},
                "the same ion reads as C5H6 through [M+H]+, another molecule the "
                "spectrum cannot tell from this one; the sample commits both "
                "molecules through the mode's own channels, C5H8 on a peak only "
                "7.2 times as bright as C5H6's, short of the 10 times that would "
                "settle which",
            ),
            # Rounded down, so a ratio short of the margin never reads as it.
            (
                "C5H8",
                {"alternative": "C5H6", "via": "[M+H]+", "shown": True, "ratio": 9.99},
                "the same ion reads as C5H6 through [M+H]+, another molecule the "
                "spectrum cannot tell from this one; the sample commits both "
                "molecules through the mode's own channels, C5H8 on a peak only "
                "9.9 times as bright as C5H6's, short of the 10 times that would "
                "settle which",
            ),
            # The rival's molecule shown more strongly than its own.
            (
                "C7H6",
                {"alternative": "C7H8", "via": "[M-H]+", "shown": True, "ratio": 0.03},
                "the same ion reads as C7H8 through [M-H]+, another molecule the "
                "spectrum cannot tell from this one; the sample commits both "
                "molecules through the mode's own channels, C7H8 on the brighter "
                "peak, so a second channel does not settle which",
            ),
        ],
    )
    def test_a_rival_the_sample_shows_says_so(self, formula, ambiguity, detail):
        cross_channel = {
            "channels": ["[M-H]+", "[M]+."],
            "capped": "candidate",
            "reason": "ambiguous_adduct",
            "ambiguous_adduct": ambiguity,
        }
        rows = [
            row(
                "pa-1",
                formula,
                tier="candidate",
                provenance={"cross_channel": cross_channel},
            )
        ]
        run(rows)
        (reason,) = [
            reason
            for reason in rows[0]["provenance"]["tier_reasons"]
            if reason["rule"] == REASON_AMBIGUOUS_ADDUCT
        ]
        assert reason["detail"] == detail
        assert reason["caps"] is True

    def test_an_isotopologue_says_its_m0s_rival_is_shown(self):
        cross_channel = {
            "inherited_from": "pa-owner",
            "shown": True,
            "capped": "candidate",
            "reason": "ambiguous_adduct",
        }
        rows = [
            row("pa-kid", tier="candidate", provenance={"cross_channel": cross_channel})
        ]
        run(rows)
        (reason,) = [
            reason
            for reason in rows[0]["provenance"]["tier_reasons"]
            if reason["rule"] == REASON_AMBIGUOUS_ADDUCT
        ]
        assert reason["detail"] == (
            "its monoisotopic row's ion reads as another molecule too, which the "
            "sample also commits through one of the mode's own channels, so a "
            "second channel does not settle which"
        )

    def test_a_shown_rival_that_moves_the_nitrogen_count_says_which_question(self):
        cross_channel = {
            "channels": ["[M+H3O]+", "[M+H]+"],
            "capped": "candidate",
            "reason": "ambiguous_nitrogen",
            "ambiguous_nitrogen": {
                "alternative": "C3H6O2",
                "via": "[M+NH4]+",
                "shown": True,
            },
        }
        rows = [
            row(
                "pa-1",
                "C3H7NO",
                tier="candidate",
                provenance={"cross_channel": cross_channel},
            )
        ]
        run(rows)
        (reason,) = [
            reason
            for reason in rows[0]["provenance"]["tier_reasons"]
            if reason["rule"] == REASON_AMBIGUOUS_NITROGEN
        ]
        assert reason["detail"] == (
            "the same ion reads as C3H6O2 through [M+NH4]+, which puts one fewer "
            "nitrogen on the analyte, and the sample also commits C3H6O2 through "
            "one of the mode's own channels, so a second channel does not settle "
            "the count"
        )

    def test_a_rival_on_a_row_already_lower_is_stated_all_the_same(self):
        # The pass recorded the rival without lowering anything, and the row
        # still says what it is in doubt with.
        cross_channel = {
            "channels": ["[M+NH4]+"],
            "ambiguous_nitrogen": {"alternative": "C6H15NO6", "via": "[M+H]+"},
        }
        rows = [
            row(
                "pa-1",
                tier="below_assignability",
                provenance={"cross_channel": cross_channel},
            )
        ]
        summary = run(rows)
        assert REASON_AMBIGUOUS_NITROGEN in rules_on(rows, "pa-1")
        assert summary["capped"] == 0

    def test_this_pass_does_not_count_their_caps_as_its_own(self):
        # They already took the tier. Counting it again would report the run
        # demoting a row twice.
        rows = [
            row("pa-1", tier="candidate", provenance={"mass_gate": {"capped": True}})
        ]
        summary = run(rows)
        assert summary["capped"] == 0
        assert summary["capped_by_rule"] == {}

    def test_this_pass_never_takes_a_tier_on_another_pass_s_reason(self):
        # An inconsistent ledger - an imported one, say - can carry an earlier
        # pass's cap flag on a row still at the top tier. The flag is recorded
        # because it is what that pass said; acting on it here would be this
        # pass demoting a row for a rule it does not own.
        rows = [
            row(
                "pa-1",
                tier="assigned",
                channels=SEEN_TWICE,
                provenance={"mass_gate": {"capped": True}},
            )
        ]
        summary = run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_OFF_CALIBRATION in rules_on(rows, "pa-1")
        assert summary["capped"] == 0

    def test_a_row_they_capped_gets_no_standing_reason(self):
        # A row that was capped says what took it, and nothing else. Listing why
        # it might have stood beside the reason it did not is a ledger arguing
        # with itself.
        rows = [
            row("pa-1", tier="candidate", provenance={"mass_gate": {"capped": True}})
        ]
        run(rows)
        reasons = rows[0]["provenance"]["tier_reasons"]
        assert all(reason["caps"] for reason in reasons)


class TestOnlyEverDown:
    def test_a_row_below_the_top_tier_is_not_promoted(self):
        rows = [row("pa-1", tier="candidate", channels=["[M+H]+", "[M+NH4]+"])]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"

    def test_a_capping_rule_on_an_already_capped_row_changes_nothing(self):
        rows = [row("pa-1", RADICAL, tier="below_assignability")]
        run(rows)
        assert tier_of(rows, "pa-1") == "below_assignability"

    def test_the_row_still_says_what_the_rule_found(self):
        rows = [row("pa-1", RADICAL, tier="below_assignability")]
        run(rows)
        assert REASON_ODD_ELECTRON in rules_on(rows, "pa-1")


class TestTheIsotopologueRows:
    def test_an_isotopologue_row_follows_its_owner_down(self):
        rows = [
            row("pa-owner", RADICAL),
            row("pa-kid", RADICAL, role="iso_child", owner="pa-owner"),
        ]
        summary = run(rows)
        assert tier_of(rows, "pa-kid") == "candidate"
        assert summary["capped_isotopologues"] == 1
        assert summary["capped"] == 1

    def test_an_isotopologue_of_a_standing_owner_stands(self):
        rows = [
            row("pa-owner"),
            row("pa-kid", role="iso_child", owner="pa-owner"),
        ]
        run(rows)
        assert tier_of(rows, "pa-kid") == "assigned"

    def test_an_isotopologue_row_carries_the_owner_s_answer_not_a_copy(self):
        rows = [
            row("pa-owner", RADICAL),
            row("pa-kid", RADICAL, role="iso_child", owner="pa-owner"),
        ]
        run(rows)
        assert rules_on(rows, "pa-kid") == {REASON_INHERITED}

    def test_isotopologue_rows_are_counted_apart_from_the_analytes(self):
        rows = [
            row("pa-owner", RADICAL),
            row("pa-kid", RADICAL, role="iso_child", owner="pa-owner"),
        ]
        summary = run(rows)
        assert (summary["capped"], summary["capped_isotopologues"]) == (1, 1)


class TestTheRunsRecord:
    def test_the_rule_version_is_recorded(self):
        assert run([row("pa-1")])["version"] == TIERING_RULES_VERSION

    def test_the_rule_set_is_23(self):
        # The number, not the imported constant: a tier is comparable across
        # runs only under the same rules, so the set moves on purpose and this
        # test moves with it.
        assert run([row("pa-1")])["version"] == 23

    def test_the_formula_shape_table_is_1(self):
        # The table the caps read their bands and exemptions from (MAS-979).
        assert run([row("pa-1")])["formula_shape_version"] == 1

    def test_the_thresholds_are_recorded_with_it(self):
        summary = run([row("pa-1")])
        assert summary["density_limit"] == DENSITY_LIMIT
        assert summary["envelope_height_tolerance"] == LINE_EXPLAINS_AT_MOST == 2.0

    def test_each_rule_reports_what_it_found(self):
        rows = [row("pa-1", RADICAL), row("pa-2", density=DENSITY_LIMIT, mz=200.0)]
        summary = run(rows)
        assert summary["capped_by_rule"][REASON_ODD_ELECTRON] == 1
        assert summary["capped_by_rule"][REASON_CANDIDATE_DENSITY] == 1
        assert summary["capped"] == 2

    def test_a_row_two_rules_name_is_capped_once_and_counted_twice(self):
        # The per-rule counts say what each rule found, not how many rows it
        # alone was responsible for, so they sum ABOVE the capped count.
        rows = [row("pa-1", RADICAL, density=DENSITY_LIMIT)]
        summary = run(rows)
        assert summary["capped"] == 1
        assert summary["capped_by_rule"] == {
            REASON_ODD_ELECTRON: 1,
            REASON_CANDIDATE_DENSITY: 1,
            REASON_LONE_PEAK: 1,
        }


class TestWhatAStandingRowClaims:
    def test_a_separated_winner_says_so_without_claiming_uniqueness(self):
        # A density of 1 says the evidence separated the winner from the peak's
        # other candidates. It does NOT say the run's element box held no other
        # formula for the mass - that is a wider question, and one the ledger
        # would be overstating if this reason answered it.
        rows = [row("pa-1", density=1), line_of("pa-1")]
        run(rows)
        assert REASON_NO_CLOSE_RIVAL in rules_on(rows, "pa-1")
        detail = next(
            r["detail"]
            for r in rows[0]["provenance"]["tier_reasons"]
            if r["rule"] == REASON_NO_CLOSE_RIVAL
        )
        assert "unique" not in detail.lower()

    def test_a_corroborated_row_names_its_channels(self):
        rows = [row("pa-1", channels=["[M+H]+", "[M+NH4]+", "[M-H]-"])]
        run(rows)
        detail = next(
            r["detail"]
            for r in rows[0]["provenance"]["tier_reasons"]
            if r["rule"] == REASON_CORROBORATED
        )
        assert "3" in detail

    def test_a_standing_reason_never_caps(self):
        rows = [row("pa-1", channels=["[M+H]+", "[M+NH4]+"])]
        run(rows)
        assert not any(r["caps"] for r in rows[0]["provenance"]["tier_reasons"])


BANDS = {"assigned": 0.75, "candidate": 0.45}


def banded(row_id: str, evidence: float, **kwargs) -> dict:
    """A row the bands put where its evidence says, fit and plausibility shown."""
    entry = row(row_id, **kwargs)
    entry["fit_score"] = evidence
    entry["provenance"].update(evidence=evidence, plausibility=1.0)
    return entry


class TestTheBandComesFirst:
    """A row's tier is its band's before any rule lowers it, and a row under the
    top band says so before anything else."""

    def test_a_row_under_the_candidate_band_names_it_first(self):
        rows = [banded("pa-1", 0.081, tier="below_assignability")]
        run(rows, tier_bands=BANDS)
        assert rows[0]["provenance"]["tier_reasons"][0] == {
            "rule": REASON_EVIDENCE_BAND,
            "detail": (
                "evidence 8% (fit 8% x plausibility 100%) is under the candidate "
                "band of 45%"
            ),
            # No rule took anything: a reader counting capped rows counts rules.
            "caps": False,
            "band": "below_assignability",
        }

    def test_a_row_under_the_assigned_band_names_that_one(self):
        rows = [banded("pa-1", 0.62, tier="candidate")]
        run(rows, tier_bands=BANDS)
        first = rows[0]["provenance"]["tier_reasons"][0]
        assert first["detail"] == (
            "evidence 62% (fit 62% x plausibility 100%) is under the assigned band "
            "of 75%"
        )
        assert first["band"] == "candidate"

    def test_a_row_the_top_band_holds_names_no_band(self):
        rows = [banded("pa-1", 0.91)]
        run(rows, tier_bands=BANDS)
        assert REASON_EVIDENCE_BAND not in rules_on(rows, "pa-1")

    def test_a_row_just_under_a_band_is_not_shown_at_it(self):
        # 74.96% rounds to the band it misses; the sentence is precise enough
        # not to read as "75% is under 75%".
        rows = [banded("pa-1", 0.7496, tier="candidate")]
        run(rows, tier_bands=BANDS)
        assert rows[0]["provenance"]["tier_reasons"][0]["detail"] == (
            "evidence 74.96% (fit 74.96% x plausibility 100.00%) is under the "
            "assigned band of 75.00%"
        )

    def test_it_does_not_hide_what_the_row_stands_on(self):
        # The DMF case: held below by its fit, seen through a second channel and
        # separated from every other ion. The band says why it is low; the rest
        # still say what it has.
        rows = [
            banded(
                "pa-1", 0.081, tier="below_assignability", channels=["[M+H]+", "[M+U]+"]
            )
        ]
        run(rows, tier_bands=BANDS)
        assert [r["rule"] for r in rows[0]["provenance"]["tier_reasons"]] == [
            REASON_EVIDENCE_BAND,
            REASON_CORROBORATED,
            REASON_NO_CLOSE_RIVAL,
        ]

    def test_it_is_not_a_cap_of_this_pass(self):
        rows = [banded("pa-1", 0.081, tier="below_assignability")]
        summary = run(rows, tier_bands=BANDS)
        assert (summary["capped"], summary["capped_by_rule"]) == (0, {})
        assert summary["under_band"] == 1

    def test_nor_does_it_take_an_isotopologue_down_with_its_owner(self):
        # An isotopologue carries its ion's fit and is banded on it, so the band
        # reached it already; following the owner down is for the rules.
        rows = [
            banded("pa-owner", 0.62, tier="candidate"),
            row("pa-kid", role="iso_child", owner="pa-owner"),
        ]
        run(rows, tier_bands=BANDS)
        assert tier_of(rows, "pa-kid") == "assigned"

    def test_a_run_that_states_no_bands_names_none(self):
        rows = [banded("pa-1", 0.081, tier="below_assignability")]
        summary = run(rows)
        assert REASON_EVIDENCE_BAND not in rules_on(rows, "pa-1")
        assert summary["under_band"] == 0

    def test_a_row_with_no_evidence_names_none(self):
        rows = [row("pa-1", tier="candidate")]
        run(rows, tier_bands=BANDS)
        assert REASON_EVIDENCE_BAND not in rules_on(rows, "pa-1")


def settled(by: str, **extra) -> dict:
    return {
        "channels": ["[M+H]+", "[M+CH4N2O+H]+"]
        if by == "second_channel"
        else ["[M+H]+"],
        "same_ion_settled": {
            "alternative": "C3H4O",
            "via": "[M+NH4]+",
            "by": by,
            **extra,
        },
    }


class TestAReadingOfTheSameIonThatSomethingSettled:
    def detail_of(self, rows: list[dict], rule: str) -> str:
        return next(
            reason["detail"]
            for reason in rows[0]["provenance"]["tier_reasons"]
            if reason["rule"] == rule
        )

    def test_a_second_channel_says_which(self):
        rows = [
            row(
                "pa-1",
                "C3H7NO",
                provenance={
                    "cross_channel": settled(
                        "second_channel", through=["[M+CH4N2O+H]+"]
                    )
                },
            )
        ]
        run(rows)
        assert self.detail_of(rows, REASON_SAME_ION_SETTLED) == (
            "the same ion also reads as C3H4O through [M+NH4]+; C3H7NO is also "
            "committed through [M+CH4N2O+H]+, which settles it"
        )

    def weighed_second_channel(self, ratio) -> list[dict]:
        """The mode's own reading, settled by its second channel against a
        rival the sample shows too, short of the margin."""
        rows = [
            row(
                "pa-1",
                "C3H7NO",
                provenance={
                    "cross_channel": settled(
                        "second_channel", ratio=ratio, through=["[M+CH4N2O+H]+"]
                    )
                },
            )
        ]
        run(rows)
        return rows

    def test_against_a_brighter_rival_it_says_the_rival_is_short_of_the_margin(self):
        rows = self.weighed_second_channel(0.5)
        assert self.detail_of(rows, REASON_SAME_ION_SETTLED) == (
            "the same ion also reads as C3H4O through [M+NH4]+; C3H7NO is also "
            "committed through [M+CH4N2O+H]+, which settles it: the sample commits "
            "C3H4O through one of the mode's own channels too, on a brighter peak "
            "but not one 10 times as bright as C3H7NO's, which it would take to "
            "doubt the mode's own reading"
        )
        assert tier_of(rows, "pa-1") == "assigned"

    def test_a_ratio_that_rounds_to_the_margin_is_not_inverted_into_it(self):
        # 0.1 is the row's side rounded down; the rival's side was short of 10.
        rows = self.weighed_second_channel(0.1)
        detail = self.detail_of(rows, REASON_SAME_ION_SETTLED)
        assert "on a brighter peak but not one 10 times as bright" in detail

    def test_a_second_channel_against_a_fainter_rival_says_so(self):
        rows = self.weighed_second_channel(3.0)
        assert self.detail_of(rows, REASON_SAME_ION_SETTLED) == (
            "the same ion also reads as C3H4O through [M+NH4]+; C3H7NO is also "
            "committed through [M+CH4N2O+H]+, which settles it: the sample commits "
            "C3H4O through one of the mode's own channels too, on a peak no "
            "brighter than C3H7NO's"
        )

    def test_a_second_channel_against_a_rival_it_could_not_weigh_says_so(self):
        rows = self.weighed_second_channel(None)
        assert self.detail_of(rows, REASON_SAME_ION_SETTLED) == (
            "the same ion also reads as C3H4O through [M+NH4]+; C3H7NO is also "
            "committed through [M+CH4N2O+H]+, which settles it: the sample commits "
            "C3H4O through one of the mode's own channels too, but not on a peak "
            "10 times as bright as C3H7NO's, which it would take to doubt the "
            "mode's own reading"
        )

    def test_a_radical_is_no_rival(self):
        rows = [
            row("pa-1", "C3H7NO", provenance={"cross_channel": settled("radical")}),
            line_of("pa-1"),
        ]
        run(rows)
        assert self.detail_of(rows, REASON_SAME_ION_SETTLED) == (
            "the same ion also reads as C3H4O through [M+NH4]+, a radical rather "
            "than a molecule, so it is no rival"
        )

    def test_the_stronger_partner_says_by_how_much(self):
        rows = [
            row(
                "pa-1",
                "C3H7NO",
                provenance={"cross_channel": settled("partner", ratio=30.4)},
            ),
            line_of("pa-1"),
        ]
        run(rows)
        assert self.detail_of(rows, REASON_SAME_ION_SETTLED) == (
            "the same ion also reads as C3H4O through [M+NH4]+; the sample commits "
            "C3H7NO through one of the mode's own channels on a peak 30 times as "
            "bright as C3H4O's, which settles it"
        )
        assert tier_of(rows, "pa-1") == "assigned"

    def test_no_close_rival_does_not_claim_the_readings_apart(self):
        # The density weighs the formulas the run competed for the peak, and
        # another reading of the ion is the same measurement, not one of them.
        rows = [
            row("pa-1", "C3H7NO", provenance={"cross_channel": settled("radical")}),
            line_of("pa-1"),
        ]
        run(rows)
        assert self.detail_of(rows, REASON_NO_CLOSE_RIVAL) == (
            "the evidence separates this ion from every other the run competed "
            "for the peak; which reading of the ion it is, the evidence cannot say"
        )

    def test_a_row_whose_ion_reads_one_way_keeps_the_formula_sentence(self):
        rows = [row("pa-1"), line_of("pa-1")]
        run(rows)
        assert self.detail_of(rows, REASON_NO_CLOSE_RIVAL) == (
            "the evidence separates this formula from every other candidate the "
            "run competed for the peak"
        )

    def test_it_stands_between_the_channels_and_the_rivals(self):
        rows = [
            row(
                "pa-1",
                "C3H7NO",
                provenance={
                    "cross_channel": settled(
                        "second_channel", through=["[M+CH4N2O+H]+"]
                    )
                },
            )
        ]
        run(rows)
        assert [r["rule"] for r in rows[0]["provenance"]["tier_reasons"]] == [
            REASON_CORROBORATED,
            REASON_SAME_ION_SETTLED,
            REASON_NO_CLOSE_RIVAL,
        ]

    def test_it_never_caps(self):
        rows = [
            row("pa-1", "C3H7NO", provenance={"cross_channel": settled("radical")}),
            line_of("pa-1"),
        ]
        run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        assert not any(r["caps"] for r in rows[0]["provenance"]["tier_reasons"])


class TestAnOwnerTheRunDoesNotStandBehind:
    """The envelope rule predicts the line FROM the neighbour's formula, so the
    neighbour has to be a reading the run is prepared to show."""

    @staticmethod
    def pair(owner_tier: str) -> list[dict]:
        # C6H13O6+ predicts its 13C line 6.6% up at 182.0740; the second row
        # sits there, small enough for the line to account for it.
        return [
            row("pa-owner", PLAIN, tier=owner_tier, mz=181.0707, intensity=1000.0),
            row("pa-child", PLAIN, mz=182.07404, intensity=40.0, channels=SEEN_TWICE),
        ]

    def test_a_neighbour_below_assignability_takes_nothing(self):
        rows = self.pair("below_assignability")
        run(rows)
        assert tier_of(rows, "pa-child") == "assigned"
        assert REASON_ENVELOPE_NEIGHBOUR not in rules_on(rows, "pa-child")

    @pytest.mark.parametrize("owner_tier", ["candidate", "assigned"])
    def test_a_neighbour_the_run_shows_still_does(self, owner_tier):
        rows = self.pair(owner_tier)
        run(rows)
        assert tier_of(rows, "pa-child") == "candidate"
        assert REASON_ENVELOPE_NEIGHBOUR in rules_on(rows, "pa-child")


class TestAnIsotopologueOfARowAnEarlierPassCapped:
    """An isotopologue row follows its owner down whichever pass took the
    owner's tier. The mass gate and the reagent-N rule already cap the
    isotopologues of the rows they cap; the minor-channel cap touches M0 rows
    only. This pass states the rule once."""

    @staticmethod
    def family() -> list[dict]:
        return [
            row(
                "pa-owner",
                tier="candidate",
                provenance={"mass_gate": {"capped": True}},
            ),
            row("pa-kid", role="iso_child", owner="pa-owner"),
        ]

    def test_it_follows_the_owner_down(self):
        rows = self.family()
        run(rows)
        assert tier_of(rows, "pa-kid") == "candidate"
        assert rules_on(rows, "pa-kid") == {REASON_INHERITED}

    def test_it_is_counted_apart_from_the_ones_this_pass_capped(self):
        # The owner's tier was an earlier pass's to take, so neither the owner
        # nor its isotopologue is this pass's own cap - the run says which is which.
        summary = run(self.family())
        assert summary["capped"] == 0
        assert summary["capped_isotopologues"] == 0
        assert summary["capped_isotopologues_after_earlier_pass"] == 1

    def test_an_isotopologue_already_capped_by_that_pass_is_not_counted_again(self):
        rows = self.family()
        rows[1]["tier"] = "candidate"
        summary = run(rows)
        assert summary["capped_isotopologues_after_earlier_pass"] == 0

    def test_an_isotopologue_of_this_pass_s_own_cap_is_counted_there(self):
        rows = [
            row("pa-owner", RADICAL),
            row("pa-kid", RADICAL, role="iso_child", owner="pa-owner"),
        ]
        summary = run(rows)
        assert summary["capped_isotopologues"] == 1
        assert summary["capped_isotopologues_after_earlier_pass"] == 0


def reasons_of(rows: list[dict], row_id: str) -> list[dict]:
    return next(r for r in rows if r["peak_assignment_id"] == row_id)["provenance"][
        "tier_reasons"
    ]


class TestWhatAnIsotopologueSaysOfItsOwnLine:
    """What the gate and a claim found of an isotopologue's peak, beside its
    owner's answer."""

    @staticmethod
    def family(child_provenance: dict, *, child_tier: str = "candidate") -> list[dict]:
        return [
            row("pa-owner"),
            row(
                "pa-kid",
                role="iso_child",
                owner="pa-owner",
                tier=child_tier,
                provenance=child_provenance,
            ),
        ]

    def test_a_line_in_doubt_says_so_and_still_follows_its_owner(self):
        rows = self.family(
            {
                "mass_gate": {
                    "corroborated_by": None,
                    "tracking": TRACKING_IN_DOUBT,
                    "capped": "candidate",
                    "reason": REASON_ISOTOPOLOGUE_IN_DOUBT,
                }
            }
        )
        summary = run(rows)
        reasons = reasons_of(rows, "pa-kid")
        assert [r["rule"] for r in reasons] == [
            REASON_ISOTOPOLOGUE_IN_DOUBT,
            REASON_INHERITED,
        ]
        assert [r["caps"] for r in reasons] == [True, False]
        # The gate took that tier, not this pass.
        assert summary["capped_isotopologues"] == 0

    def test_a_line_that_does_not_track_says_so_whatever_took_its_tier(self):
        # Its evidence already had it at candidate, so the gate lowered
        # nothing, and the finding is still the row's to show.
        rows = self.family(
            {"mass_gate": {"corroborated_by": None, "tracking": TRACKING_UNTRACKED}}
        )
        run(rows)
        assert [r["rule"] for r in reasons_of(rows, "pa-kid")] == [
            REASON_ISOTOPOLOGUE_UNTRACKED,
            REASON_INHERITED,
        ]

    def test_a_line_capped_for_its_distance_says_both(self):
        rows = self.family(
            {
                "mass_gate": {
                    "corroborated_by": None,
                    "tracking": TRACKING_UNTRACKED,
                    "capped": "below_assignability",
                    "reason": REASON_OFF_CALIBRATION,
                },
                "mass_z": 7.1,
            },
            child_tier="below_assignability",
        )
        run(rows)
        assert [r["rule"] for r in reasons_of(rows, "pa-kid")] == [
            REASON_OFF_CALIBRATION,
            REASON_ISOTOPOLOGUE_UNTRACKED,
            REASON_INHERITED,
        ]

    def test_a_line_that_tracks_says_only_what_its_owner_says(self):
        rows = self.family(
            {
                "mass_gate": {
                    "corroborated_by": "isotopologue",
                    "tracking": TRACKING_TRACKS,
                }
            },
            child_tier="assigned",
        )
        run(rows)
        assert rules_on(rows, "pa-kid") == {REASON_INHERITED}
        assert tier_of(rows, "pa-kid") == "assigned"

    def test_a_claimed_line_says_what_it_was_read_as_before(self):
        claim = {
            "line": "13C",
            "predicted_share": 0.0662,
            "observed_share": 0.04,
            "tracking": TRACKING_TRACKS,
            "displaced": {
                "assigned_formula": "C7H11NO4",
                "tier": "below_assignability",
            },
        }
        rows = self.family({ENVELOPE_CLAIM: claim})
        summary = run(rows)
        reasons = reasons_of(rows, "pa-kid")
        assert [r["rule"] for r in reasons] == [REASON_ENVELOPE_CLAIM, REASON_INHERITED]
        assert reasons[0]["caps"] is True
        assert "13C line of C6H12O6" in reasons[0]["detail"]
        assert "C7H11NO4" in reasons[0]["detail"]
        assert "6.62%" in reasons[0]["detail"]
        assert (summary["claimed"], summary["claimed_with_their_lines"]) == (1, 0)

    def test_a_line_carried_with_a_claim_says_whose_it_was(self):
        claim = {
            "line": "18O",
            "tracking": TRACKING_TRACKS,
            "carried_with": "pa-claimed",
            "displaced": {"assigned_formula": "C7H11NO4"},
        }
        rows = self.family({ENVELOPE_CLAIM: claim})
        summary = run(rows)
        detail = reasons_of(rows, "pa-kid")[0]["detail"]
        assert "isotopologue of C7H11NO4" in detail
        assert "18O line of C6H12O6" in detail
        assert (summary["claimed"], summary["claimed_with_their_lines"]) == (0, 1)


#: The ion the claim tests read lines of, and the floor they predict it to.
CLAIMING_ION, FLOOR = "C6H13O6+", 0.01

#: A closed-shell neutral a search could have committed on the owner's 13C line.
ELSEWHERE = "C7H11NO4"


def predicted_line(label: str) -> tuple[float, float]:
    """Where the claiming ion's envelope puts a line, and how tall."""
    mzs, shares, labels = predicted_envelope(CLAIMING_ION, FLOOR)
    index = labels.index(label)
    return float(mzs[index]), float(shares[index])


def on_the_line(
    row_id: str,
    label: str = "13C",
    *,
    ppm: float = 0.0,
    intensity: float = 40.0,
    **fields,
) -> dict:
    """A committed row on one of the owner's predicted lines, `ppm` off it."""
    line_mz, _ = predicted_line(label)
    fields.setdefault("ion", "C7H12NO4+")
    return row(
        row_id,
        fields.pop("formula", ELSEWHERE),
        mz=line_mz * (1 + ppm * 1e-6),
        intensity=intensity,
        ppm=0.1,
        **fields,
    )


def claiming_owner(**fields) -> dict:
    """The neighbour whose lines are claimed, held at assigned on a second
    channel rather than on a line of its own, which would sit where the claims
    look."""
    fields.setdefault("tier", "assigned")
    fields.setdefault("channels", SEEN_TWICE)
    return row("pa-owner", PLAIN, mz=181.0707, intensity=1000.0, ppm=0.0, **fields)


def claims_in(rows: list[dict], lines: SpectrumLines | None = None):
    run(rows, abundance_floor=FLOOR)
    return find_envelope_claims(
        rows,
        mz_tolerance_ppm=5.0,
        abundance_floor=FLOOR,
        precision_ppm=0.3,
        lines=lines,
    )


def envelope_entry(rows: list[dict], row_id: str) -> dict:
    return next(
        r for r in reasons_of(rows, row_id) if r["rule"] == REASON_ENVELOPE_NEIGHBOUR
    )


class TestReadingALineAsTheNeighbours:
    """A row on an assigned neighbour's line is read as that line."""

    def test_the_envelope_reason_names_the_neighbour_and_the_line(self):
        rows = [claiming_owner(), on_the_line("pa-child")]
        run(rows, abundance_floor=FLOOR)
        line_mz, share = predicted_line("13C")
        entry = envelope_entry(rows, "pa-child")
        assert entry["neighbour"] == "pa-owner"
        assert entry["line"] == "13C"
        assert entry["line_mz"] == pytest.approx(line_mz)
        assert entry["predicted_share"] == pytest.approx(share, abs=1e-6)

    def test_a_row_on_an_assigned_neighbour_s_line_is_read_as_it(self):
        rows = [claiming_owner(), on_the_line("pa-child", ppm=0.2)]
        claims, held = claims_in(rows)
        line_mz, share = predicted_line("13C")
        assert claims == [
            EnvelopeClaim(
                owner_id="pa-owner",
                line=ClaimedLine(
                    row_id="pa-child",
                    label="13C",
                    line_mz=pytest.approx(line_mz),
                    share=pytest.approx(share, abs=1e-6),
                    tracking=TRACKING_TRACKS,
                    # The tier the pass left the row at, which the line is read
                    # no higher than.
                    held_tier="candidate",
                ),
            )
        ]
        assert held == {}
        # Finding it changes nothing on the rows: applying it is the service's.
        assert tier_of(rows, "pa-child") == "candidate"
        assert rows[1]["role"] == "M0"

    def test_a_claim_records_the_tier_a_cap_held_the_row_at(self):
        # The run's mass gate held the row below assignability before this
        # pass; the claim reads the line no higher, so it records that tier,
        # and its isotopologue's.
        o18_mz, _ = predicted_line("18O")
        rows = [
            claiming_owner(),
            on_the_line("pa-child", tier="below_assignability"),
            row(
                "pa-child-18o",
                ELSEWHERE,
                role="iso_child",
                owner="pa-child",
                mz=o18_mz,
                intensity=10.0,
                ppm=0.0,
                tier="below_assignability",
            ),
        ]

        (claim,), _ = claims_in(rows)

        assert claim.line.held_tier == "below_assignability"
        assert [line.held_tier for line in claim.carried] == ["below_assignability"]

    def test_under_a_neighbour_at_candidate_it_stays_and_says_why(self):
        rows = [claiming_owner(tier="candidate"), on_the_line("pa-child")]
        claims, held = claims_in(rows)
        assert claims == []
        assert held == {HELD_NEIGHBOUR_NOT_ASSIGNED: 1}
        assert envelope_entry(rows, "pa-child")["detail"].endswith(
            "it is not read as that line, because that reading is not held at assigned"
        )

    def test_under_a_neighbour_held_only_for_its_one_peak_it_is_read_as_it(self):
        # The neighbour's one other line is this peak, committed as a compound
        # of its own: the claim gives it the second observation it lacked.
        rows = [
            claiming_owner(channels=["[M+H]+"]),
            on_the_line("pa-child", ppm=0.2),
        ]
        claims, held = claims_in(rows)
        assert tier_of(rows, "pa-owner") == "candidate"
        assert rules_on(rows, "pa-owner") == {REASON_LONE_PEAK}
        assert [claim.row_id for claim in claims] == ["pa-child"]
        assert held == {}

    def test_a_neighbour_its_evidence_holds_lower_as_well_is_not(self):
        rows = [
            banded("pa-owner", 0.62, tier="candidate", mz=181.0707, intensity=1000.0),
            on_the_line("pa-child"),
        ]
        run(rows, abundance_floor=FLOOR, tier_bands=BANDS)
        claims, held = find_envelope_claims(
            rows, mz_tolerance_ppm=5.0, abundance_floor=FLOOR, precision_ppm=0.3
        )
        assert rules_on(rows, "pa-owner") == {REASON_EVIDENCE_BAND, REASON_LONE_PEAK}
        assert (claims, held) == ([], {HELD_NEIGHBOUR_NOT_ASSIGNED: 1})

    def test_the_neighbour_s_tier_is_read_after_this_pass_took_what_it_took(self):
        # Assigned on its evidence, and capped here as a radical.
        rows = [
            row("pa-owner", RADICAL, mz=181.0707, intensity=1000.0, ppm=0.0),
            on_the_line("pa-child"),
        ]
        claims, held = claims_in(rows)
        assert tier_of(rows, "pa-owner") == "candidate"
        assert (claims, held) == ([], {HELD_NEIGHBOUR_NOT_ASSIGNED: 1})

    def test_a_compound_of_the_target_library_is_read_as_the_line(self):
        # A target library is the user's and can hold anything: it keeps its
        # peak against rivals, not its word against a neighbour's line
        # (MAS-1250).
        rows = [
            claiming_owner(),
            on_the_line("pa-child", source="database", compound="compound-7"),
        ]
        claims, held = claims_in(rows)
        assert [claim.row_id for claim in claims] == ["pa-child"]
        assert held == {}

    def test_a_reference_list_s_match_can_be_read_as_the_line(self):
        rows = [claiming_owner(), on_the_line("pa-child", source="database")]
        claims, _ = claims_in(rows)
        assert [claim.row_id for claim in claims] == ["pa-child"]

    def test_a_neutral_another_channel_committed_stays(self):
        rows = [
            claiming_owner(),
            on_the_line("pa-child", channels=["[M+H]+", "[M+NH4]+"]),
        ]
        assert claims_in(rows) == ([], {HELD_CORROBORATED: 1})

    def test_a_line_the_neighbour_already_holds_is_not_taken_twice(self):
        line_mz, _ = predicted_line("13C")
        rows = [
            claiming_owner(),
            row(
                "pa-owner-13c",
                PLAIN,
                role="iso_child",
                owner="pa-owner",
                mz=line_mz * (1 - 3e-6),
                intensity=60.0,
            ),
            on_the_line("pa-child", ppm=1.0),
        ]
        assert claims_in(rows) == ([], {HELD_LINE_TAKEN: 1})

    def test_a_peak_whose_error_does_not_follow_the_neighbour_s_stays(self):
        # 3 ppm from where a bright neighbour's line sits, with nothing about
        # the line to explain it.
        rows = [claiming_owner(), on_the_line("pa-child", ppm=3.0)]
        assert claims_in(rows) == ([], {HELD_UNTRACKED: 1})
        assert envelope_entry(rows, "pa-child")["detail"].endswith(
            "because its mass error does not follow that reading's, even allowing "
            "for what its line can deliver"
        )

    def test_a_faint_peak_that_misses_by_its_noise_is_read_as_the_line(self):
        line_mz, _ = predicted_line("13C")
        lines = SpectrumLines(
            ["peak-pa-owner", "peak-pa-child"],
            [181.0707, line_mz * (1 + 1.3e-6)],
            [1000.0, 40.0],
            [400.0, 3.0],
        )
        rows = [claiming_owner(), on_the_line("pa-child", ppm=1.3)]
        claims, held = claims_in(rows, lines)
        assert [(claim.row_id, claim.line.tracking) for claim in claims] == [
            ("pa-child", TRACKING_IN_DOUBT)
        ]
        assert held == {}

    def test_of_two_peaks_on_one_line_the_nearer_is_read_as_it(self):
        rows = [
            claiming_owner(),
            on_the_line("pa-far", ppm=-0.8, peak="far"),
            on_the_line("pa-near", ppm=0.3, peak="near"),
        ]
        claims, held = claims_in(rows)
        assert [claim.row_id for claim in claims] == ["pa-near"]
        assert held == {HELD_LINE_TAKEN: 1}

    def test_the_row_s_own_lines_go_with_it_where_the_neighbour_predicts_them(self):
        o18_mz, o18_share = predicted_line("18O")
        rows = [
            claiming_owner(),
            on_the_line("pa-child"),
            row(
                "pa-child-18o",
                ELSEWHERE,
                role="iso_child",
                owner="pa-child",
                mz=o18_mz,
                intensity=10.0,
                ppm=0.0,
            ),
            row(
                "pa-child-lost",
                ELSEWHERE,
                role="iso_child",
                owner="pa-child",
                mz=185.5,
                intensity=5.0,
                ppm=0.0,
            ),
        ]
        (claim,), _ = claims_in(rows)
        assert claim.carried == (
            ClaimedLine(
                row_id="pa-child-18o",
                label="18O",
                line_mz=pytest.approx(o18_mz),
                share=pytest.approx(o18_share, abs=1e-6),
                tracking=TRACKING_TRACKS,
                held_tier="candidate",
            ),
        )
        assert claim.released == ("pa-child-lost",)

    @pytest.mark.parametrize(
        "factor, carried", [(0.95, ["pa-child-18o"]), (1.05, [])], ids=["half", "less"]
    )
    def test_a_line_of_the_row_goes_with_it_up_to_the_shared_factor(
        self, factor, carried
    ):
        # The neighbour's 18O line explains a peak it is at least half of, as
        # the neighbour rule and the reagent pass read a line.
        o18_mz, o18_share = predicted_line("18O")
        rows = [
            claiming_owner(),
            on_the_line("pa-child"),
            row(
                "pa-child-18o",
                ELSEWHERE,
                role="iso_child",
                owner="pa-child",
                mz=o18_mz,
                intensity=1000.0 * o18_share * LINE_EXPLAINS_AT_MOST * factor,
                ppm=0.0,
            ),
        ]
        (claim,), _ = claims_in(rows)
        assert [line.row_id for line in claim.carried] == carried

    def test_a_line_of_the_row_the_neighbour_already_holds_is_released(self):
        o18_mz, _ = predicted_line("18O")
        rows = [
            claiming_owner(),
            row(
                "pa-owner-18o",
                PLAIN,
                role="iso_child",
                owner="pa-owner",
                mz=o18_mz * (1 - 3e-6),
                intensity=12.0,
            ),
            on_the_line("pa-child"),
            row(
                "pa-child-18o",
                ELSEWHERE,
                role="iso_child",
                owner="pa-child",
                mz=o18_mz,
                intensity=10.0,
                ppm=0.0,
            ),
        ]
        (claim,), _ = claims_in(rows)
        assert claim.carried == ()
        assert claim.released == ("pa-child-18o",)

    def test_a_line_of_the_row_that_does_not_follow_the_neighbour_is_released(self):
        # On the neighbour's 18O line within the window, and 3 ppm off it.
        o18_mz, _ = predicted_line("18O")
        rows = [
            claiming_owner(),
            on_the_line("pa-child"),
            row(
                "pa-child-18o",
                ELSEWHERE,
                role="iso_child",
                owner="pa-child",
                mz=o18_mz * (1 + 3e-6),
                intensity=10.0,
                ppm=0.0,
            ),
        ]
        (claim,), _ = claims_in(rows)
        assert claim.carried == ()
        assert claim.released == ("pa-child-18o",)

    def test_a_row_the_rule_did_not_flag_is_not_asked(self):
        rows = [claiming_owner(), on_the_line("pa-child", intensity=1000.0)]
        assert claims_in(rows) == ([], {})


def tof(mz: float) -> float:
    """A TOF's resolving power: its peak one mass unit up holds every line there."""
    return 5000.0


#: Two carbons and four nitrogens, so the 15N lines are two fifths of what its
#: M+1 peak holds on a TOF, and pull that peak 20 ppm under its 13C line.
NITROGEN_RICH, NITROGEN_RICH_ION = "C2H8N4O2", "C2H9N4O2+"


def line_at(ion: str, label: str, resolution=None) -> tuple[float, float]:
    """Where an ion's envelope puts a line, and how tall, at a resolution."""
    mzs, shares, labels = predicted_envelope(ion, FLOOR, resolution)
    index = labels.index(label)
    return float(mzs[index]), float(shares[index])


def nitrogen_rich_owner() -> dict:
    m0_mz, _ = line_at(NITROGEN_RICH_ION, "M0")
    return row(
        "pa-owner",
        NITROGEN_RICH,
        ion=NITROGEN_RICH_ION,
        mz=m0_mz,
        intensity=1000.0,
        channels=SEEN_TWICE,
    )


class TestALineIsAPeakTheFileResolves:
    """A neighbour's line is what one peak of the file holds, as in the envelope
    match: on a TOF its M+1 peak is its 13C, 15N, 2H and 17O lines together."""

    def test_a_tof_s_m1_line_is_taller_and_lighter_than_the_13c_line(self):
        c13_mz, c13_share = line_at(NITROGEN_RICH_ION, "13C")
        n15_mz, n15_share = line_at(NITROGEN_RICH_ION, "15N")
        merged_mz, merged_share = line_at(NITROGEN_RICH_ION, "13C", tof)

        assert "15N" not in predicted_envelope(NITROGEN_RICH_ION, FLOOR, tof)[2]
        assert merged_share > c13_share + n15_share
        assert n15_mz < merged_mz < c13_mz
        assert (c13_mz - merged_mz) / c13_mz * 1e6 == pytest.approx(20, abs=1)

    def test_a_peak_where_the_tof_puts_the_m1_line_is_read_as_it(self):
        # At the merged line's centre, 20 ppm from the 13C line and further
        # from the 15N one: in neither's 5 ppm window, and on the peak's.
        merged_mz, merged_share = line_at(NITROGEN_RICH_ION, "13C", tof)

        def ledger():
            return [
                nitrogen_rich_owner(),
                row("pa-child", mz=merged_mz, intensity=30.0, channels=SEEN_TWICE),
            ]

        unresolved = ledger()
        run(unresolved, abundance_floor=FLOOR)
        resolved = ledger()
        run(resolved, abundance_floor=FLOOR, resolution=tof)

        assert tier_of(unresolved, "pa-child") == "assigned"
        assert tier_of(resolved, "pa-child") == "candidate"
        entry = envelope_entry(resolved, "pa-child")
        assert (entry["neighbour"], entry["line"]) == ("pa-owner", "13C")
        assert entry["line_mz"] == pytest.approx(merged_mz, abs=1e-6)
        assert entry["predicted_share"] == pytest.approx(merged_share, abs=1e-6)

    def test_the_height_the_line_accounts_for_is_every_line_s_on_the_peak(self):
        # Between what the 13C line alone and the whole peak could make: too
        # tall for the one, inside the other.
        c13_mz, c13_share = line_at(CLAIMING_ION, "13C")
        merged_mz, merged_share = line_at(CLAIMING_ION, "13C", tof)
        height = 1000.0 * LINE_EXPLAINS_AT_MOST * (c13_share + merged_share) / 2

        def ledger():
            return [
                claiming_owner(),
                row("pa-child", mz=merged_mz, intensity=height, channels=SEEN_TWICE),
            ]

        unresolved = ledger()
        run(unresolved, abundance_floor=FLOOR)
        resolved = ledger()
        run(resolved, abundance_floor=FLOOR, resolution=tof)

        assert tier_of(unresolved, "pa-child") == "assigned"
        assert tier_of(resolved, "pa-child") == "candidate"

    @pytest.mark.parametrize("read", [True, False], ids=["read", "none"])
    def test_the_run_says_whether_the_lines_were_one_per_peak(self, read):
        summary = run([row("pa-1")], resolution=tof if read else None)
        assert summary["lines_merged_at_resolution"] is read

    def test_a_claim_carries_the_row_s_line_the_peak_s_envelope_accounts_for(self):
        # The row's own line sits on the neighbour's 18O peak, taller than its
        # 18O line alone could make it and inside what that peak holds on a TOF.
        c13_mz, _ = line_at(CLAIMING_ION, "13C", tof)
        o18_mz, o18_share = line_at(CLAIMING_ION, "18O")
        merged_mz, merged_share = line_at(CLAIMING_ION, "18O", tof)
        height = 1000.0 * LINE_EXPLAINS_AT_MOST * (o18_share + merged_share) / 2

        def claims(resolution):
            rows = [
                claiming_owner(),
                row("pa-child", ELSEWHERE, mz=c13_mz, intensity=40.0, ppm=0.1),
                row(
                    "pa-child-18o",
                    ELSEWHERE,
                    role="iso_child",
                    owner="pa-child",
                    mz=merged_mz,
                    intensity=height,
                    ppm=0.0,
                ),
            ]
            run(rows, abundance_floor=FLOOR, resolution=tof)
            (claim,), _ = find_envelope_claims(
                rows,
                mz_tolerance_ppm=5.0,
                abundance_floor=FLOOR,
                precision_ppm=0.3,
                resolution=resolution,
            )
            return claim

        resolved = claims(tof)
        assert resolved.carried == (
            ClaimedLine(
                row_id="pa-child-18o",
                label="18O",
                line_mz=pytest.approx(merged_mz),
                share=pytest.approx(merged_share, abs=1e-6),
                tracking=TRACKING_TRACKS,
                held_tier="candidate",
            ),
        )
        assert resolved.released == ()
        assert claims(None).released == ("pa-child-18o",)


def spectrum(
    *peaks: tuple, mz_range: tuple[float, float] | None = None
) -> SpectrumLines:
    """The sample's peaks, each ``(id, m/z, intensity, signal-to-noise)``, and
    the m/z range the sample records, where it records one."""
    return SpectrumLines(
        [peak[0] for peak in peaks],
        [peak[1] for peak in peaks],
        [peak[2] for peak in peaks],
        [peak[3] for peak in peaks],
        mz_range=mz_range,
    )


#: A peak above every line the tests predict, so none of them lies beyond the
#: peak list's span.
HIGHER = ("p-higher", 400.0, 30.0, 3.0)


def envelope_of(rows: list[dict], row_id: str) -> dict:
    entry = next(r for r in rows if r["peak_assignment_id"] == row_id)
    return entry["provenance"][PREDICTED_ENVELOPE]


def line_named(record: dict, label: str) -> dict:
    return next(line for line in record["lines"] if line["line"] == label)


class TestAnExpectedLineThatIsAbsent:
    """Step 3.4e: a line the spectrum should have shown and does not hold.

    C6H12O6 read through bromide is C6H12O6Br-, whose 81Br line one 2 Da up is
    97% of its own and its 13C and 13C+81Br lines 6.5 and 6.4%. At a
    signal-to-noise of 100 the default gate, an expected signal-to-noise of 3,
    asks for every line from 3% of the ion's own up: those three, and not its
    18O lines at 1.2%.
    """

    M0 = 258.98227
    C13 = 259.98563
    BR81 = 260.98023
    C13_BR81 = 261.98358
    O18 = 260.98652

    def bromide(self, **kwargs) -> dict:
        fields = {
            "mz": self.M0,
            "peak": "p-m0",
            "intensity": 1000.0,
            "ion": "C6H12O6Br-",
            "channels": SEEN_TWICE,
        } | kwargs
        return row("pa-br", PLAIN, **fields)

    def peaks(self, *, br81: bool = True, snr: float | None = 100.0, extra=()):
        found = [
            ("p-m0", self.M0, 1000.0, snr),
            ("p-13c", self.C13, 65.0, 6.5),
            ("p-13c81br", self.C13_BR81, 63.0, 6.3),
            HIGHER,
        ]
        if br81:
            found.append(("p-81br", self.BR81, 970.0, 97.0))
        return spectrum(*found, *extra)

    def test_a_bromine_row_without_its_81br_line_loses_the_top_tier(self):
        rows = [self.bromide()]
        summary = run(rows, lines=self.peaks(br81=False))
        assert tier_of(rows, "pa-br") == "candidate"
        assert REASON_ABSENT_LINE in rules_on(rows, "pa-br")
        assert summary["capped_by_rule"] == {REASON_ABSENT_LINE: 1}
        assert line_named(envelope_of(rows, "pa-br"), "81Br")["state"] == LINE_ABSENT

    def test_the_reason_names_the_line_its_share_and_the_gate(self):
        rows = [self.bromide()]
        run(rows, lines=self.peaks(br81=False))
        (reason,) = [
            r for r in reasons_of(rows, "pa-br") if r["rule"] == REASON_ABSENT_LINE
        ]
        assert reason["caps"] is True
        assert reason["line"] == "81Br"
        assert reason["line_mz"] == pytest.approx(self.BR81, abs=1e-5)
        assert reason["predicted_share"] == pytest.approx(0.9728, abs=1e-4)
        assert reason["asks_share"] == pytest.approx(0.03)
        assert reason["absent"] == 1
        assert reason["detail"] == (
            "its 81Br line, predicted at m/z 260.9802 at 97.3% of its own line, is "
            "not in the spectrum, where at this peak's signal-to-noise of 100 the "
            "gate asks for every line from 3.0% of its own up (an expected "
            "signal-to-noise of 3, the default)"
        )

    def test_the_rule_cites_the_absent_line_the_row_records_as_a_fact(self):
        # MAS-1650: what was measured is the row's fact, which the level
        # reads; the rule's reason is the fact under its name and cap.
        rows = [self.bromide()]
        run(rows, lines=self.peaks(br81=False))
        (reason,) = [
            r for r in reasons_of(rows, "pa-br") if r["rule"] == REASON_ABSENT_LINE
        ]
        assert facts_of(rows, "pa-br") == {ABSENT_LINE: cited(reason)}
        assert "caps" not in facts_of(rows, "pa-br")[ABSENT_LINE]

    def test_a_hand_row_asked_its_lines_records_them_as_facts(self):
        # Curation asks a hand assignment's lines outside the pass, on a row
        # that carries no facts record yet; asked again, the last ask stands.
        hand = self.bromide()
        gate = LineGate.at(
            mz_tolerance_ppm=5.0,
            abundance_floor=0.01,
            envelope_tolerance=None,
            instrument_type=None,
        )
        _, reason = ask_absent_line(hand, self.peaks(br81=False), gate)
        assert facts_of([hand], "pa-br") == {ABSENT_LINE: cited(reason)}
        _, reason = ask_absent_line(hand, self.peaks(), gate)
        assert reason is None
        assert facts_of([hand], "pa-br") == {}

    def test_a_row_whose_lines_are_all_found_records_no_line_fact(self):
        rows = [self.bromide()]
        run(rows, lines=self.peaks())
        assert facts_of(rows, "pa-br") == {}
        # Nor one an earlier round found, once its line is there.
        rows = [self.bromide()]
        run(rows, lines=self.peaks(br81=False))
        run(rows, lines=self.peaks())
        assert facts_of(rows, "pa-br") == {}

    def test_a_row_with_every_line_found_keeps_its_tier(self):
        rows = [self.bromide()]
        run(rows, lines=self.peaks())
        assert tier_of(rows, "pa-br") == "assigned"
        assert REASON_ABSENT_LINE not in rules_on(rows, "pa-br")
        record = envelope_of(rows, "pa-br")
        assert [line["line"] for line in record["lines"]] == ["13C", "81Br", "13C+81Br"]
        assert {line["state"] for line in record["lines"]} == {LINE_FOUND}
        br81 = line_named(record, "81Br")
        assert br81["peak_id"] == "p-81br"
        assert br81["observed_share"] == pytest.approx(0.97)
        assert br81["predicted_mz"] == pytest.approx(self.BR81, abs=1e-5)
        assert br81["expected_snr"] == pytest.approx(97.28, abs=0.01)
        assert record["snr"] == 100.0
        assert record["detect_snr"] == 3.0

    def test_no_second_channel_lifts_it(self):
        # SEEN_TWICE: the neutral is committed through a second channel, which
        # says it is in the sample and cannot put a line into the spectrum.
        rows = [self.bromide()]
        run(rows, lines=self.peaks(br81=False))
        assert REASON_CORROBORATED not in rules_on(rows, "pa-br")
        assert tier_of(rows, "pa-br") == "candidate"

    @pytest.mark.parametrize("source", ["database", "manual"])
    def test_a_curated_row_and_a_hand_assignment_are_asked(self, source):
        rows = [self.bromide(source=source, compound="tc-1")]
        run(rows, lines=self.peaks(br81=False))
        assert tier_of(rows, "pa-br") == "candidate"
        assert REASON_ABSENT_LINE in rules_on(rows, "pa-br")

    def test_a_line_under_the_gate_is_not_asked(self):
        # The 18O line at 1.2% is under the 3% the gate asks from, so the
        # spectrum not holding it is no evidence: below the noise.
        rows = [self.bromide()]
        run(rows, lines=self.peaks())
        assert "18O" not in [
            line["line"] for line in envelope_of(rows, "pa-br")["lines"]
        ]
        assert tier_of(rows, "pa-br") == "assigned"

    def test_a_dimmer_peak_asks_fewer_lines(self):
        # At a signal-to-noise of 20 the gate asks from 15%: the 13C lines are
        # under it, so their absence takes nothing, and the 81Br line is still
        # asked.
        rows = [self.bromide()]
        lines = spectrum(
            ("p-m0", self.M0, 1000.0, 20.0),
            ("p-81br", self.BR81, 970.0, 19.4),
            HIGHER,
        )
        run(rows, lines=lines)
        assert [line["line"] for line in envelope_of(rows, "pa-br")["lines"]] == [
            "81Br"
        ]
        assert tier_of(rows, "pa-br") == "assigned"

    def test_a_line_exactly_at_the_gate_is_asked(self):
        # At or above, as the fit charges an absence (`pr * snr >= k_detect`):
        # a gate set to the 13C line's own expected signal-to-noise asks it,
        # and one a hair above does not.
        mzs, shares, labels = predicted_envelope("C6H12O6Br-", 0.01, None)
        at_gate = float(shares[list(labels).index("13C")]) * 100.0

        def asked(detect_snr: float) -> list[str]:
            rows = [self.bromide()]
            run(
                rows,
                lines=self.peaks(),
                envelope_tolerance=EnvelopeTolerance(detect_snr=detect_snr),
            )
            return [line["line"] for line in envelope_of(rows, "pa-br")["lines"]]

        assert "13C" in asked(at_gate)
        assert "13C" not in asked(math.nextafter(at_gate, math.inf))

    def test_without_a_signal_to_noise_a_share_exactly_at_the_gate_is_asked(
        self, monkeypatch
    ):
        from mascope_backend.api.new.peak_assignments import line_reading as module

        mzs, shares, labels = predicted_envelope("C6H12O6Br-", 0.01, None)
        at_gate = float(shares[list(labels).index("13C")])

        def asked(rel_detect: float) -> list[str]:
            monkeypatch.setattr(module, "REL_DETECT_NO_SNR", rel_detect)
            rows = [self.bromide()]
            run(rows, lines=self.peaks(snr=None))
            return [line["line"] for line in envelope_of(rows, "pa-br")["lines"]]

        assert "13C" in asked(at_gate)
        assert "13C" not in asked(math.nextafter(at_gate, math.inf))

    def test_the_file_s_own_curve_sets_where_a_line_is_asked_from(self):
        # A file whose 13C lines are usually missing below an expected
        # signal-to-noise of 10 asks none of the 13C lines at 6.5, which the
        # default asks.
        rows = [self.bromide()]
        lines = spectrum(
            ("p-m0", self.M0, 1000.0, 100.0),
            ("p-81br", self.BR81, 970.0, 97.0),
            # A small peak near, so the list could have held the 13C lines.
            ("p-small", self.M0 - 2.0, 10.0, 1.0),
            HIGHER,
        )
        summary = run(
            rows, lines=lines, envelope_tolerance=EnvelopeTolerance(detect_snr=10.0)
        )
        assert tier_of(rows, "pa-br") == "assigned"
        assert envelope_of(rows, "pa-br")["detect_snr"] == 10.0
        assert summary["absent_line"]["detect_snr"] == 10.0
        assert summary["absent_line"]["detect_from"] == DETECT_FROM_CURVE

        rows = [self.bromide()]
        summary = run(rows, lines=lines, envelope_tolerance=EnvelopeTolerance())
        assert tier_of(rows, "pa-br") == "candidate"
        assert summary["absent_line"]["detect_from"] == DETECT_DEFAULT
        assert "the default" in next(
            r["detail"]
            for r in reasons_of(rows, "pa-br")
            if r["rule"] == REASON_ABSENT_LINE
        )

    def test_the_curve_s_reason_says_so(self):
        rows = [self.bromide()]
        run(
            rows,
            lines=self.peaks(br81=False),
            envelope_tolerance=EnvelopeTolerance(detect_snr=10.0),
        )
        detail = next(
            r["detail"]
            for r in reasons_of(rows, "pa-br")
            if r["rule"] == REASON_ABSENT_LINE
        )
        assert detail.endswith(
            "the gate asks for every line from 10.0% of its own up (an expected "
            "signal-to-noise of 10, the file's own detection curve)"
        )

    def test_without_a_signal_to_noise_the_gate_asks_by_share(self):
        # REL_DETECT_NO_SNR: from 10% of the ion's own line, the 81Br line and
        # not the 13C ones.
        rows = [self.bromide()]
        run(rows, lines=self.peaks(br81=False, snr=None))
        record = envelope_of(rows, "pa-br")
        assert record["snr"] is None
        assert record["asks_share"] == pytest.approx(0.10)
        assert [line["line"] for line in record["lines"]] == ["81Br"]
        assert tier_of(rows, "pa-br") == "candidate"
        detail = next(
            r["detail"]
            for r in reasons_of(rows, "pa-br")
            if r["rule"] == REASON_ABSENT_LINE
        )
        assert "records no signal-to-noise" in detail

    def test_several_absent_lines_are_named_tallest_first(self):
        rows = [self.bromide()]
        lines = spectrum(("p-m0", self.M0, 1000.0, 100.0), HIGHER)
        run(rows, lines=lines)
        (reason,) = [
            r for r in reasons_of(rows, "pa-br") if r["rule"] == REASON_ABSENT_LINE
        ]
        assert reason["line"] == "81Br"
        assert reason["absent"] == 3
        assert reason["detail"].endswith(
            "; nor are two more of its lines the gate asks for (13C, 13C+81Br)"
        )

    def test_a_peak_within_the_window_is_the_line(self):
        # 4 ppm off the predicted line, inside the run's 5 ppm window.
        rows = [self.bromide()]
        off = self.BR81 * (1 + 4e-6)
        run(rows, lines=self.peaks(br81=False, extra=[("p-near", off, 900.0, 90.0)]))
        assert line_named(envelope_of(rows, "pa-br"), "81Br")["peak_id"] == "p-near"
        assert tier_of(rows, "pa-br") == "assigned"

    def test_the_probe_is_the_tallest_peak_in_the_window(self):
        rows = [self.bromide()]
        near = self.BR81 * (1 + 2e-6)
        extra = [("p-small", self.BR81, 30.0, 3.0), ("p-tall", near, 950.0, 95.0)]
        run(rows, lines=self.peaks(br81=False, extra=extra))
        br81 = line_named(envelope_of(rows, "pa-br"), "81Br")
        assert br81["peak_id"] == "p-tall"
        assert br81["observed_share"] == pytest.approx(0.95)

    def test_a_row_with_no_mass_error_is_read_about_its_line(self):
        rows = [self.bromide(ppm=None)]
        run(rows, lines=self.peaks())
        assert line_named(envelope_of(rows, "pa-br"), "81Br")["state"] == LINE_FOUND
        assert tier_of(rows, "pa-br") == "assigned"

    def test_a_signal_to_noise_of_zero_is_none(self):
        # As the fit reads it: no noise estimate, so the gate asks by share.
        rows = [self.bromide()]
        run(rows, lines=self.peaks(br81=False, snr=0.0))
        record = envelope_of(rows, "pa-br")
        assert record["snr"] is None
        assert [line["line"] for line in record["lines"]] == ["81Br"]

    def test_a_row_s_own_peak_is_never_its_line(self, monkeypatch):
        # Every substitution the predictor returns adds mass, so no line lands
        # on the row's own peak; pinned against one that did.
        import numpy as np

        from mascope_backend.api.new.peak_assignments import line_facts as module

        def onto_itself(ion_formula, charge, threshold, resolution):
            return (
                np.array([self.M0, self.M0 * (1 + 1e-6)]),
                np.array([1.0, 0.5]),
                ["M0", "impossible"],
            )

        monkeypatch.setattr(module, "predict_resolved_isotopes", onto_itself)
        rows = [self.bromide()]
        run(rows, lines=self.peaks())
        line = line_named(envelope_of(rows, "pa-br"), "impossible")
        assert line["state"] == LINE_ABSENT
        assert tier_of(rows, "pa-br") == "candidate"

    def test_a_peak_outside_the_window_is_not(self):
        rows = [self.bromide()]
        off = self.BR81 * (1 + 7e-6)
        run(rows, lines=self.peaks(br81=False, extra=[("p-far", off, 900.0, 90.0)]))
        assert tier_of(rows, "pa-br") == "candidate"

    def test_the_window_follows_the_row_s_own_mass_error(self):
        # Two lines of one ion are one measurement of one axis: a row 4 ppm
        # off finds its line 8 ppm off, within the window about where its own
        # error puts it.
        rows = [self.bromide(ppm=4.0)]
        off = self.BR81 * (1 + 8e-6)
        run(rows, lines=self.peaks(br81=False, extra=[("p-moved", off, 900.0, 90.0)]))
        assert line_named(envelope_of(rows, "pa-br"), "81Br")["peak_id"] == "p-moved"
        assert tier_of(rows, "pa-br") == "assigned"

    def test_a_window_only_an_artifact_holds_is_untestable(self):
        # An artifact confirms no line and refutes none.
        rows = [self.bromide()]
        lines = self.peaks(br81=False, extra=[("p-lobe", self.BR81, 40.0, 4.0)])
        summary = run(rows, lines=lines, artifact_peak_ids={"p-lobe"})
        br81 = line_named(envelope_of(rows, "pa-br"), "81Br")
        assert br81["state"] == LINE_UNTESTABLE
        assert br81["untestable"] == UNTESTABLE_ARTIFACT
        assert "peak_id" not in br81
        assert tier_of(rows, "pa-br") == "assigned"
        assert summary["absent_line"]["untestable_lines"] == 1

    def test_the_probe_is_the_tallest_peak_no_artifact_holds(self):
        # A lobe taller than the line is not the line: the line is the peak
        # beside it that no artifact row holds.
        rows = [self.bromide()]
        near = self.BR81 * (1 + 2e-6)
        lines = self.peaks(
            br81=False,
            extra=[("p-lobe", self.BR81, 5000.0, 500.0), ("p-line", near, 900.0, 90.0)],
        )
        run(rows, lines=lines, artifact_peak_ids={"p-lobe"})
        br81 = line_named(envelope_of(rows, "pa-br"), "81Br")
        assert br81["state"] == LINE_FOUND
        assert br81["peak_id"] == "p-line"
        assert br81["observed_share"] == pytest.approx(0.9)

    def test_an_artifact_counts_as_a_line_where_nothing_says_it_is_one(self):
        # Without the artifact pre-pass's peaks the lobe is a peak like any.
        rows = [self.bromide()]
        lines = self.peaks(br81=False, extra=[("p-lobe", self.BR81, 40.0, 4.0)])
        run(rows, lines=lines)
        assert line_named(envelope_of(rows, "pa-br"), "81Br")["state"] == LINE_FOUND

    def test_a_line_beyond_the_peak_list_is_untestable(self):
        # The scan range ended before the line: the spectrum was never read
        # there.
        rows = [self.bromide()]
        lines = spectrum(
            ("p-low", 120.0, 50.0, 5.0),
            ("p-m0", self.M0, 1000.0, 100.0),
            # Under the 13C+81Br line's 64, so the list could have held it.
            ("p-13c", self.C13, 60.0, 6.0),
        )
        run(rows, lines=lines)
        record = envelope_of(rows, "pa-br")
        assert line_named(record, "81Br")["untestable"] == UNTESTABLE_RANGE
        assert line_named(record, "13C+81Br")["untestable"] == UNTESTABLE_RANGE
        assert tier_of(rows, "pa-br") == "assigned"

    def test_a_line_past_the_last_peak_inside_the_measured_range_is_absent(self):
        # The list ends before the line, the spectrum does not: weak and
        # satellite peaks are left out of the list, and the sample's recorded
        # range says the instrument read on past its last kept peak. The small
        # peak below M0 is the list's floor near the lines, low enough that
        # the faint 13C+81Br line is one the list could hold (MAS-1288).
        rows = [self.bromide()]
        lines = spectrum(
            ("p-low", 120.0, 50.0, 5.0),
            ("p-small", self.M0 - 1.5, 5.0, 0.5),
            ("p-m0", self.M0, 1000.0, 100.0),
            ("p-13c", self.C13, 65.0, 6.5),
            mz_range=(100.0, 1000.0),
        )
        run(rows, lines=lines)
        record = envelope_of(rows, "pa-br")
        assert line_named(record, "81Br")["state"] == LINE_ABSENT
        assert line_named(record, "13C+81Br")["state"] == LINE_ABSENT
        assert tier_of(rows, "pa-br") == "candidate"
        assert REASON_ABSENT_LINE in rules_on(rows, "pa-br")

    def test_a_line_beyond_the_measured_range_is_untestable(self):
        # The recorded range ends between the 13C line and the 81Br line: the
        # instrument never read where the bromine lines would sit.
        rows = [self.bromide()]
        lines = spectrum(
            ("p-low", 120.0, 50.0, 5.0),
            ("p-small", self.M0 - 1.5, 5.0, 0.5),
            ("p-m0", self.M0, 1000.0, 100.0),
            ("p-13c", self.C13, 65.0, 6.5),
            mz_range=(100.0, 260.5),
        )
        run(rows, lines=lines)
        record = envelope_of(rows, "pa-br")
        assert line_named(record, "13C")["state"] == LINE_FOUND
        assert line_named(record, "81Br")["untestable"] == UNTESTABLE_RANGE
        assert line_named(record, "13C+81Br")["untestable"] == UNTESTABLE_RANGE
        assert tier_of(rows, "pa-br") == "assigned"

    def test_a_peak_beyond_the_recorded_range_widens_it(self):
        # A peak is a reading of its m/z: the recorded range ends at 260.5,
        # but a peak at the 13C+81Br line says the spectrum was read up to it,
        # so the 81Br line below it is absent rather than out of range.
        rows = [self.bromide()]
        lines = spectrum(
            ("p-low", 120.0, 50.0, 5.0),
            ("p-m0", self.M0, 1000.0, 100.0),
            ("p-13c", self.C13, 65.0, 6.5),
            ("p-13c81br", self.C13_BR81, 63.0, 6.3),
            mz_range=(100.0, 260.5),
        )
        run(rows, lines=lines)
        record = envelope_of(rows, "pa-br")
        assert line_named(record, "81Br")["state"] == LINE_ABSENT
        assert tier_of(rows, "pa-br") == "candidate"

    def test_a_row_whose_peak_the_spectrum_does_not_hold_is_not_asked(self):
        rows = [self.bromide(peak="p-gone")]
        summary = run(rows, lines=self.peaks(br81=False))
        assert PREDICTED_ENVELOPE not in rows[0]["provenance"]
        assert tier_of(rows, "pa-br") == "assigned"
        assert summary["absent_line"]["asked"] == 0

    def test_without_the_spectrum_no_row_is_asked(self):
        rows = [self.bromide()]
        summary = run(rows)
        assert PREDICTED_ENVELOPE not in rows[0]["provenance"]
        assert tier_of(rows, "pa-br") == "assigned"
        assert summary["absent_line"]["spectrum"] is False

    def test_an_unreadable_ion_is_not_asked(self):
        rows = [self.bromide(ion="not an ion")]
        run(rows, lines=self.peaks(br81=False))
        assert PREDICTED_ENVELOPE not in rows[0]["provenance"]
        assert tier_of(rows, "pa-br") == "assigned"

    def test_its_isotopologues_follow_it_down(self):
        rows = [
            self.bromide(),
            line_of("pa-br", label="13C", mz=self.C13, peak="p-13c", ion="C6H12O6Br-"),
        ]
        summary = run(rows, lines=self.peaks(br81=False))
        assert tier_of(rows, "pa-br-13C") == "candidate"
        assert summary["capped_isotopologues"] == 1

    def test_a_row_its_evidence_put_lower_still_says_so(self):
        rows = [self.bromide(tier="below_assignability")]
        run(rows, lines=self.peaks(br81=False))
        assert tier_of(rows, "pa-br") == "below_assignability"
        assert REASON_ABSENT_LINE in rules_on(rows, "pa-br")

    def test_the_run_records_what_it_asked(self):
        rows = [self.bromide(), row("pa-2", mz=300.0, peak="p-gone")]
        summary = run(rows, lines=self.peaks(br81=False))
        assert summary["absent_line"] == {
            "spectrum": True,
            "mz_tolerance_ppm": 5.0,
            "abundance_floor": 0.01,
            "detect_snr": 3.0,
            "detect_from": DETECT_DEFAULT,
            "rel_detect_no_snr": 0.10,
            "tof_m2": False,
            "width_window": True,
            "floor_span_mz": LIST_FLOOR_SPAN_MZ,
            "bromine_m2": True,
            "asked": 1,
            "with_absent_line": 1,
            "untestable_lines": 0,
        }


class TestALineTheFileCannotShowApart:
    """MAS-1288: on a file whose peaks are wider than the match window, as a
    TOF's are, a line is found, absent, or cannot be read; only an absent one
    refutes the reading.

    The bromide row of :class:`TestAnExpectedLineThatIsAbsent` on a file of
    resolving power 3000: a peak there is 333 ppm wide, so its 13C line's
    window is 167 ppm either side and a neighbour holds the place from up to
    333 ppm. The line is predicted at 65, 6.5 % of its own line's 1000; the
    line model reads a peak up to 1.4 times that, 91, as the line.
    """

    BR = TestAnExpectedLineThatIsAbsent
    C13 = BR.C13

    @staticmethod
    def tof(mz: float) -> float:
        return 3000.0

    def peaks(self, *extra: tuple, widths: bool = True) -> SpectrumLines:
        found = [
            ("p-m0", self.BR.M0, 1000.0, 100.0),
            ("p-81br", self.BR.BR81, 970.0, 97.0),
            ("p-13c81br", self.BR.C13_BR81, 63.0, 6.3),
            # The smallest the list keeps near the lines, under all of them.
            ("p-small", self.BR.M0 - 3.0, 20.0, 2.0),
            HIGHER,
            *extra,
        ]
        return SpectrumLines(
            [peak[0] for peak in found],
            [peak[1] for peak in found],
            [peak[2] for peak in found],
            [peak[3] for peak in found],
            self.tof if widths else None,
        )

    def c13_of(self, lines: SpectrumLines) -> tuple[list[dict], dict]:
        rows = [self.BR().bromide()]
        run(rows, lines=lines)
        return rows, line_named(envelope_of(rows, "pa-br"), "13C")

    def at(self, ppm: float) -> float:
        return self.C13 * (1 + ppm * 1e-6)

    def test_a_peak_of_the_line_s_height_inside_the_peak_width_is_the_line(self):
        # 100 ppm off: outside the 5 ppm match window, inside half a width.
        near = ("p-near", self.at(100.0), 70.0, 7.0)
        rows, c13 = self.c13_of(self.peaks(near))
        assert c13["state"] == LINE_FOUND
        assert c13["peak_id"] == "p-near"
        assert tier_of(rows, "pa-br") == "assigned"
        assert REASON_UNREAD_LINE not in rules_on(rows, "pa-br")
        # Where the run cannot read the file's widths the window is the match
        # window, and the same peak is no line.
        rows, c13 = self.c13_of(self.peaks(near, widths=False))
        assert c13["state"] == LINE_ABSENT
        assert tier_of(rows, "pa-br") == "candidate"

    def test_the_nearest_peak_of_the_line_s_height_is_the_line(self):
        rows, c13 = self.c13_of(
            self.peaks(
                ("p-far", self.at(-150.0), 60.0, 6.0),
                ("p-near", self.at(80.0), 50.0, 5.0),
            )
        )
        assert c13["peak_id"] == "p-near"

    def test_past_half_a_width_a_peak_of_the_line_s_height_is_not_it(self):
        rows, c13 = self.c13_of(self.peaks(("p-off", self.at(250.0), 70.0, 7.0)))
        assert c13["state"] == LINE_ABSENT
        assert tier_of(rows, "pa-br") == "candidate"

    def test_beside_a_taller_neighbour_the_line_cannot_be_read(self):
        # Ten times the line, 120 ppm off: inside half a width, but taller
        # than the line can be, so it holds the place.
        rows, c13 = self.c13_of(self.peaks(("p-big", self.at(-120.0), 650.0, 65.0)))
        assert c13["state"] == LINE_UNTESTABLE
        assert c13["untestable"] == UNTESTABLE_NEIGHBOUR
        assert c13["peak_id"] == "p-big"
        assert c13["widths"] == pytest.approx(0.36, abs=0.005)
        # The 13C line's share is 6.54 %, so its predicted height 65.4.
        assert c13["height_ratio"] == pytest.approx(9.93)
        assert tier_of(rows, "pa-br") == "assigned"
        assert REASON_ABSENT_LINE not in rules_on(rows, "pa-br")
        (reason,) = [
            r for r in reasons_of(rows, "pa-br") if r["rule"] == REASON_UNREAD_LINE
        ]
        assert reason["caps"] is False
        assert reason["lines"] == ["13C"]
        assert reason["detail"] == (
            "its 13C line, predicted at m/z 259.9856 at 6.5% of its own line, could "
            "not be read: a peak 9.93 times its predicted height sits 0.36 peak "
            "widths from it, so it cannot stand apart"
        )
        assert facts_of(rows, "pa-br") == {UNREAD_LINE: cited(reason)}

    def test_beside_an_absent_line_an_unread_one_is_no_fact(self):
        # The absent 81Br line refutes the reading; the 13C line a taller
        # peak hides stays in the predicted envelope, and the facts name the
        # absent line alone, as the rule's one reason does (MAS-1650).
        found = [
            ("p-m0", self.BR.M0, 1000.0, 100.0),
            ("p-13c81br", self.BR.C13_BR81, 63.0, 6.3),
            ("p-small", self.BR.M0 - 3.0, 20.0, 2.0),
            HIGHER,
            ("p-big", self.at(-120.0), 650.0, 65.0),
        ]
        lines = SpectrumLines(*(list(column) for column in zip(*found)), self.tof)
        rows, c13 = self.c13_of(lines)
        assert c13["state"] == LINE_UNTESTABLE
        assert line_named(envelope_of(rows, "pa-br"), "81Br")["state"] == LINE_ABSENT
        (reason,) = [
            r
            for r in reasons_of(rows, "pa-br")
            if r["rule"] in (REASON_ABSENT_LINE, REASON_UNREAD_LINE)
        ]
        assert facts_of(rows, "pa-br") == {ABSENT_LINE: cited(reason)}

    def test_a_taller_neighbour_holds_the_place_out_to_one_width(self):
        _, c13 = self.c13_of(self.peaks(("p-big", self.at(300.0), 650.0, 65.0)))
        assert c13["untestable"] == UNTESTABLE_NEIGHBOUR
        rows, c13 = self.c13_of(self.peaks(("p-big", self.at(360.0), 650.0, 65.0)))
        assert c13["state"] == LINE_ABSENT
        assert tier_of(rows, "pa-br") == "candidate"

    def test_the_row_s_own_peak_and_an_artifact_hold_no_place(self):
        rows = [self.BR().bromide()]
        lines = self.peaks(("p-art", self.at(-120.0), 650.0, 65.0))
        run(rows, lines=lines, artifact_peak_ids=["p-art"])
        c13 = line_named(envelope_of(rows, "pa-br"), "13C")
        assert c13["untestable"] == UNTESTABLE_ARTIFACT
        # The own peak is the 13C line's lighter neighbour by a whole mass,
        # past a width; on a wider file it would be in reach and is skipped.
        assert tier_of(rows, "pa-br") == "assigned"

    def test_a_line_under_the_list_s_floor_is_not_asked(self):
        # The smallest peak the list keeps within 5 m/z is 80, over the 13C
        # lines' 65 and 64: the list could not have held them.
        lines = SpectrumLines(
            ["p-m0", "p-81br", "p-80", "p-higher"],
            [self.BR.M0, self.BR.BR81, self.BR.M0 - 3.0, 400.0],
            [1000.0, 970.0, 80.0, 30.0],
            [100.0, 97.0, 8.0, 3.0],
            self.tof,
        )
        rows = [self.BR().bromide()]
        run(rows, lines=lines)
        record = envelope_of(rows, "pa-br")
        assert [line["line"] for line in record["lines"]] == ["81Br"]
        assert record["under_list_floor"] == 2
        assert tier_of(rows, "pa-br") == "assigned"
        # MAS-1368: the record names the two the floor left, apart from the
        # lines the S/N gate left.
        floored = [
            line["line"] for line in record["not_asked"] if line.get("under_list_floor")
        ]
        assert sorted(floored) == ["13C", "13C+81Br"]
        assert all(
            line.get("under_list_floor") is None
            for line in record["not_asked"]
            if line["line"] not in floored
        )

    def test_a_list_with_no_other_peak_near_sets_no_floor(self):
        lines = SpectrumLines(
            ["p-m0", "p-81br", "p-higher"],
            [self.BR.M0, self.BR.BR81, 400.0],
            [1000.0, 970.0, 30.0],
            [100.0, 97.0, 3.0],
            self.tof,
        )
        floor_only_own = list_floor(lines, self.BR.BR81 + 10.0, 5.0, "p-m0")
        assert floor_only_own is None
        assert list_floor(lines, self.C13, 5.0, "p-m0") == 970.0

    def test_the_floor_skips_the_row_s_own_peak_and_empty_peaks(self):
        lines = SpectrumLines(
            ["p-m0", "p-81br", "p-zero"],
            [self.BR.M0, self.BR.BR81, self.BR.M0 + 1.0],
            [1000.0, 970.0, 0.0],
        )
        assert list_floor(lines, self.BR.M0, 5.0, "p-81br") == 1000.0
        assert list_floor(lines, self.BR.M0, 5.0, "p-m0") == 970.0

    def test_a_line_exactly_at_the_floor_is_asked(self):
        rows = [self.BR().bromide()]
        mzs, shares, labels = predicted_envelope("C6H12O6Br-", 0.01, None)
        at_floor = float(shares[list(labels).index("13C+81Br")]) * 1000.0
        lines = SpectrumLines(
            ["p-m0", "p-81br", "p-floor", "p-higher"],
            [self.BR.M0, self.BR.BR81, self.BR.M0 + 0.5, 400.0],
            [1000.0, 970.0, at_floor, 30.0],
            [100.0, 97.0, 6.0, 3.0],
            self.tof,
        )
        run(rows, lines=lines)
        record = envelope_of(rows, "pa-br")
        assert "13C+81Br" in [line["line"] for line in record["lines"]]
        assert record["under_list_floor"] == 0

    def test_a_row_with_no_height_sets_no_floor(self):
        lines = SpectrumLines(
            ["p-m0", "p-81br", "p-80", "p-higher"],
            [self.BR.M0, self.BR.BR81, self.BR.M0 - 3.0, 400.0],
            [1000.0, 970.0, 80.0, 30.0],
            [100.0, 97.0, 8.0, 3.0],
            self.tof,
        )
        rows = [self.BR().bromide(intensity=0.0)]
        run(rows, lines=lines)
        record = envelope_of(rows, "pa-br")
        assert record["under_list_floor"] == 0
        assert "13C" in [line["line"] for line in record["lines"]]

    def test_absent_where_nothing_holds_the_place_above_the_floor(self):
        rows, c13 = self.c13_of(self.peaks())
        assert c13["state"] == LINE_ABSENT
        assert tier_of(rows, "pa-br") == "candidate"
        (reason,) = [
            r for r in reasons_of(rows, "pa-br") if r["rule"] == REASON_ABSENT_LINE
        ]
        assert reason["line"] == "13C"

    def test_the_run_s_count_holds_only_rows_an_absent_line_caps(self):
        rows = [self.BR().bromide()]
        summary = run(rows, lines=self.peaks(("p-big", self.at(-120.0), 650.0, 65.0)))
        assert summary["absent_line"]["with_absent_line"] == 0
        assert summary["absent_line"]["untestable_lines"] == 1
        assert summary["capped_by_rule"] == {}


class TestTheUnreadLineReason:
    """`absent_line_reason` on a record with no absent line and some that
    could not be read: one reason naming them, tallest first, capping
    nothing."""

    @staticmethod
    def line(label: str, share: float, why: str, **fields) -> dict:
        return {
            "line": label,
            "predicted_mz": 200.0 + share,
            "predicted_share": share,
            "state": LINE_UNTESTABLE,
            "untestable": why,
            **fields,
        }

    def test_each_reason_is_named_and_past_three_counted(self):
        record = {
            "asks_share": 0.03,
            "lines": [
                self.line("18O", 0.02, UNTESTABLE_RANGE),
                self.line("13C", 0.11, UNTESTABLE_ARTIFACT),
                {
                    "line": "34S",
                    "predicted_mz": 201.0,
                    "predicted_share": 0.05,
                    "state": LINE_FOUND,
                },
                self.line("13C2", 0.01, UNTESTABLE_NEIGHBOUR, widths=0.5),
                self.line(
                    "15N", 0.04, UNTESTABLE_NEIGHBOUR, widths=0.25, height_ratio=12.0
                ),
            ],
        }
        reason = absent_line_reason(row("pa-1"), record)
        assert reason["rule"] == REASON_UNREAD_LINE
        assert reason["caps"] is False
        assert reason["lines"] == ["13C", "15N", "18O", "13C2"]
        assert reason["detail"] == (
            "its 13C line, predicted at m/z 200.1100 at 11.0% of its own line, "
            "could not be read: only an artifact's peak sits where it should be; "
            "its 15N line, predicted at m/z 200.0400 at 4.0% of its own line, could "
            "not be read: a peak 12 times its predicted height sits 0.25 peak "
            "widths from it, so it cannot stand apart; its 18O line, predicted at "
            "m/z 200.0200 at 2.0% of its own line, could not be read: it lies "
            "beyond the m/z the spectrum measured; and 1 more"
        )

    def test_a_neighbour_of_no_known_height_is_a_taller_peak(self):
        record = {"lines": [self.line("13C", 0.1, UNTESTABLE_NEIGHBOUR, widths=0.4)]}
        assert (
            "a taller peak sits 0.40 peak widths"
            in (absent_line_reason(row("pa-1"), record)["detail"])
        )

    def test_every_line_found_says_nothing(self):
        found = {
            "line": "13C",
            "predicted_mz": 201.0,
            "predicted_share": 0.1,
            "state": LINE_FOUND,
        }
        assert absent_line_reason(row("pa-1"), {"lines": [found]}) is None


class TestAListHitNoLineWasReadFor:
    """MAS-1288 (decision MAS-1347): a list hit none of whose isotope lines was
    read, and that nothing else corroborates, stays at candidate.

    C6H12O6 through a proton, matched from a list, on one channel. Its 13C
    line, 6.7 % of its own, is asked at a signal-to-noise of 100 and not at
    one of 10, where the default gate's 3 asks lines from 30 % up.
    """

    M0 = 181.0707
    C13 = 182.0741

    def listed(self, **kwargs) -> dict:
        return row("pa-1", source="database", mz=self.M0, peak="p-m0", **kwargs)

    def peaks(self, *, snr: float = 100.0, c13: bool = False, higher: bool = True):
        found = [("p-m0", self.M0, 1000.0, snr), ("p-small", 179.0, 5.0, 0.5)]
        if c13:
            found.append(("p-13c", self.C13, 67.0, 6.7))
        if higher:
            found.append(HIGHER)
        return spectrum(*found)

    def reason(self, rows: list[dict]) -> dict | None:
        return next(
            (r for r in reasons_of(rows, "pa-1") if r["rule"] == REASON_NO_LINE_READ),
            None,
        )

    def test_a_line_found_keeps_the_top_tier(self):
        rows = [self.listed()]
        run(rows, lines=self.peaks(c13=True))
        assert line_named(envelope_of(rows, "pa-1"), "13C")["state"] == LINE_FOUND
        assert tier_of(rows, "pa-1") == "assigned"
        assert self.reason(rows) is None
        assert REASON_ON_A_LIST in rules_on(rows, "pa-1")

    def test_no_line_asked_holds_it_at_candidate(self):
        rows = [self.listed()]
        summary = run(rows, lines=self.peaks(snr=10.0))
        assert envelope_of(rows, "pa-1")["lines"] == []
        assert tier_of(rows, "pa-1") == "candidate"
        reason = self.reason(rows)
        assert reason["caps"] is True
        assert reason["detail"] == (
            "no isotope line of C6H12O6 could be read (every line is predicted too "
            "faint for the file to show), and nothing else corroborates the "
            "reading: no second channel of this run committed the same neutral and "
            "no series of its batch anchors it. The list it was matched from says "
            "the compound is expected, not that this peak is it"
        )
        assert summary["capped_by_rule"] == {REASON_NO_LINE_READ: 1}
        # It holds the row for want of evidence: it does not say the row stands
        # on its list.
        assert REASON_ON_A_LIST not in rules_on(rows, "pa-1")

    def test_a_line_that_could_not_be_read_is_no_line_read(self):
        rows = [self.listed()]
        run(rows, lines=self.peaks(higher=False))
        assert line_named(envelope_of(rows, "pa-1"), "13C")["state"] == (
            LINE_UNTESTABLE
        )
        assert tier_of(rows, "pa-1") == "candidate"
        assert (
            "(of the lines it was asked for, one could not be read)"
            in (self.reason(rows)["detail"])
        )
        assert REASON_UNREAD_LINE in rules_on(rows, "pa-1")

    def test_an_absent_line_is_named_beside_the_absent_line_rule(self):
        rows = [self.listed()]
        run(rows, lines=self.peaks())
        assert line_named(envelope_of(rows, "pa-1"), "13C")["state"] == LINE_ABSENT
        assert (
            "(of the lines it was asked for, one absent)"
            in (self.reason(rows)["detail"])
        )
        assert REASON_ABSENT_LINE in rules_on(rows, "pa-1")

    def test_a_committed_line_that_follows_it_is_a_line_read(self):
        rows = [self.listed(), line_of("pa-1", source="database")]
        run(rows, lines=self.peaks(snr=10.0))
        assert self.reason(rows) is None
        assert tier_of(rows, "pa-1") == "assigned"

    def test_a_committed_line_that_does_not_follow_it_is_none(self):
        rows = [
            self.listed(),
            line_of("pa-1", source="database", tracking=TRACKING_UNTRACKED),
        ]
        run(rows, lines=self.peaks(snr=10.0))
        assert self.reason(rows) is not None

    def test_a_second_channel_corroborates_it(self):
        rows = [self.listed(channels=SEEN_TWICE)]
        run(rows, lines=self.peaks(snr=10.0))
        assert self.reason(rows) is None
        assert tier_of(rows, "pa-1") == "assigned"

    def test_a_series_corroborates_it_from_the_lone_peak_rule_s_floor(self):
        rows = [self.listed(provenance={SERIES: SERIES_BLOCK, "base_snr": 10.0})]
        run(rows, lines=self.peaks(snr=10.0))
        assert self.reason(rows) is None
        faint = SERIES_LIFT_MIN_SNR - 1.0
        rows = [self.listed(provenance={SERIES: SERIES_BLOCK, "base_snr": faint})]
        run(rows, lines=self.peaks(snr=10.0))
        assert self.reason(rows) is not None

    def test_the_formula_search_s_rows_are_the_lone_peak_rule_s(self):
        rows = [row("pa-1", mz=self.M0, peak="p-m0")]
        run(rows, lines=self.peaks(snr=10.0))
        assert self.reason(rows) is None
        assert REASON_LONE_PEAK in rules_on(rows, "pa-1")

    def test_an_ion_with_no_isotope_line_has_none_to_read(self):
        # Iodide: iodine has one stable isotope, so its ion predicts no line.
        rows = [
            row("pa-1", "HI", source="database", mz=126.9045, peak="p-m0", ion="I-")
        ]
        run(rows, lines=spectrum(("p-m0", 126.9045, 1000.0, 100.0), HIGHER))
        assert PREDICTED_ENVELOPE not in rows[0]["provenance"]
        assert tier_of(rows, "pa-1") == "candidate"
        assert (
            "(its ion predicts no isotope line the file could show)"
            in (self.reason(rows)["detail"])
        )

    def test_a_row_whose_lines_nobody_read_is_not_asked(self):
        # No spectrum: the rule cannot tell a row no line was read for from
        # one never looked at.
        rows = [self.listed()]
        run(rows)
        assert self.reason(rows) is None
        assert tier_of(rows, "pa-1") == "assigned"


class TestOnATofAHalogenShowsItsM2Line:
    """The rule's TOF form: a bromine or chlorine reading must show its ion's
    own M+2 line, whatever the gate says.

    C6H5Cl2O-'s 37Cl line, one peak of the file with what it cannot resolve
    beside it, is 64% of its own. At a signal-to-noise of 4 its expected
    signal-to-noise is 2.6, under the gate.
    """

    M0 = 162.97229
    CL37 = 164.96939

    @staticmethod
    def tof(mz: float) -> float:
        return 5000.0

    def chlorophenol(self) -> dict:
        return row(
            "pa-cl",
            "C6H4Cl2O",
            mz=self.M0,
            peak="p-m0",
            intensity=1000.0,
            ion="C6H5Cl2O-",
            channels=SEEN_TWICE,
        )

    def judged(self, instrument: str, *peaks: tuple) -> list[dict]:
        rows = [self.chlorophenol()]
        run(
            rows,
            lines=spectrum(("p-m0", self.M0, 1000.0, 4.0), HIGHER, *peaks),
            resolution=self.tof,
            instrument_type=instrument,
        )
        return rows

    def test_a_tof_reading_without_its_m2_line_loses_the_top_tier(self):
        rows = self.judged("tof")
        assert tier_of(rows, "pa-cl") == "candidate"
        record = envelope_of(rows, "pa-cl")
        (m2,) = record["lines"]
        assert (m2["line"], m2["tof_m2"], m2["state"]) == ("37Cl", True, LINE_ABSENT)
        detail = next(
            r["detail"]
            for r in reasons_of(rows, "pa-cl")
            if r["rule"] == REASON_ABSENT_LINE
        )
        assert detail == (
            "its 37Cl line, predicted at m/z 164.9694 at 64.4% of its own line, is "
            "not in the spectrum, and on a TOF a chlorine reading must show its own "
            "M+2 line"
        )

    def test_the_m2_line_is_the_tallest_two_mass_units_up(self):
        # Read one isotopologue per line, the 13C2 and 18O lines sit two mass
        # units up beside the 37Cl line: the M+2 line asked is the 37Cl.
        rows = [self.chlorophenol()]
        run(
            rows,
            lines=spectrum(("p-m0", self.M0, 1000.0, 4.0), HIGHER),
            abundance_floor=0.001,
            instrument_type="tof",
        )
        (m2,) = envelope_of(rows, "pa-cl")["lines"]
        assert m2["line"] == "37Cl"
        assert m2["tof_m2"] is True

    def test_with_it_the_reading_keeps_its_tier(self):
        rows = self.judged("tof", ("p-m2", self.CL37, 640.0, 2.6))
        assert tier_of(rows, "pa-cl") == "assigned"

    def test_it_is_asked_under_the_peak_list_s_floor_too(self):
        # The smallest peak listed near is 700, over the 37Cl line's 644.
        rows = self.judged("tof", ("p-big", self.M0 + 1.0, 700.0, 2.8))
        (m2,) = envelope_of(rows, "pa-cl")["lines"]
        assert (m2["line"], m2["state"]) == ("37Cl", LINE_ABSENT)
        assert tier_of(rows, "pa-cl") == "candidate"

    @pytest.mark.parametrize(
        ("ion", "mz", "named"),
        [
            # The 81Br line at 99% of its own: an expected signal-to-noise of
            # 1, under the gate, at a signal-to-noise of 1.
            ("C6H12O6Br-", 258.98227, "bromine"),
            # Both halogens, named in M2_HALOGENS' order.
            ("C6H4BrClO-", 205.91395, "bromine and chlorine"),
        ],
    )
    def test_a_bromine_reading_is_held_to_its_m2_line_too(self, ion, mz, named):
        rows = [row("pa-br", PLAIN, mz=mz, peak="p-m0", ion=ion, channels=SEEN_TWICE)]
        run(
            rows,
            lines=spectrum(("p-m0", mz, 1000.0, 1.0), HIGHER),
            resolution=self.tof,
            instrument_type="tof",
        )
        assert tier_of(rows, "pa-br") == "candidate"
        (m2,) = envelope_of(rows, "pa-br")["lines"]
        assert (m2["line"], m2["tof_m2"]) == ("81Br", True)
        detail = next(
            r["detail"]
            for r in reasons_of(rows, "pa-br")
            if r["rule"] == REASON_ABSENT_LINE
        )
        assert detail.endswith(
            f"and on a TOF a {named} reading must show its own M+2 line"
        )

    def test_an_orbitrap_reading_is_asked_only_what_the_gate_asks(self):
        rows = self.judged("orbi")
        assert envelope_of(rows, "pa-cl")["lines"] == []
        assert tier_of(rows, "pa-cl") == "assigned"

    def test_a_reading_with_no_halogen_is_asked_only_what_the_gate_asks(self):
        rows = [
            row(
                "pa-1",
                PLAIN,
                mz=181.0707,
                peak="p-m0",
                ion="C6H13O6+",
                channels=SEEN_TWICE,
            )
        ]
        summary = run(
            rows,
            lines=spectrum(("p-m0", 181.0707, 1000.0, 4.0)),
            resolution=self.tof,
            instrument_type="tof",
        )
        assert envelope_of(rows, "pa-1")["lines"] == []
        assert tier_of(rows, "pa-1") == "assigned"
        assert summary["absent_line"]["tof_m2"] is True


class TestABromineReadingShowsIts81BrLine:
    """MAS-1288: on every instrument a bromine ion's own 81Br line is asked
    whatever its expected signal-to-noise, where the peak list could hold it.

    The bromide of :class:`TestAnExpectedLineThatIsAbsent` at a
    signal-to-noise of 5 on a file whose curve asks lines from 10: its 81Br
    line, 97 % of its own, expects 4.9, and its 13C lines 0.3.
    """

    BR = TestAnExpectedLineThatIsAbsent

    def judged(self, *peaks: tuple, **kwargs) -> list[dict]:
        rows = [self.BR().bromide(channels=["[M+Br]-"], source="database")]
        run(
            rows,
            lines=spectrum(("p-m0", self.BR.M0, 1000.0, 5.0), HIGHER, *peaks),
            envelope_tolerance=EnvelopeTolerance(detect_snr=10.0),
            instrument_type="orbi",
            **kwargs,
        )
        return rows

    def test_its_81br_line_is_asked_under_the_gate_and_read(self):
        rows = self.judged(("p-81br", self.BR.BR81, 970.0, 4.9))
        (br81,) = envelope_of(rows, "pa-br")["lines"]
        assert (br81["line"], br81["state"], br81["bromine_m2"]) == (
            "81Br",
            LINE_FOUND,
            True,
        )
        assert "tof_m2" not in br81
        # A line read: the list hit stands on it.
        assert tier_of(rows, "pa-br") == "assigned"
        assert REASON_NO_LINE_READ not in rules_on(rows, "pa-br")

    def test_without_it_the_reading_is_refuted(self):
        rows = self.judged()
        (br81,) = envelope_of(rows, "pa-br")["lines"]
        assert br81["state"] == LINE_ABSENT
        assert tier_of(rows, "pa-br") == "candidate"
        detail = next(
            r["detail"]
            for r in reasons_of(rows, "pa-br")
            if r["rule"] == REASON_ABSENT_LINE
        )
        assert detail == (
            "its 81Br line, predicted at m/z 260.9802 at 97.3% of its own line, is "
            "not in the spectrum, and a bromine reading must show its own 81Br "
            "line, predicted nearly as tall as its own, wherever the peak list "
            "could hold it"
        )

    def test_not_where_the_peak_list_could_not_hold_it(self):
        # The smallest peak listed near is 990, over the 81Br line's 973.
        rows = self.judged(("p-big", self.BR.M0 + 1.5, 990.0, 5.0))
        record = envelope_of(rows, "pa-br")
        assert record["lines"] == []
        assert record["under_list_floor"] == 1

    def test_a_line_the_gate_asks_anyway_says_the_gate(self):
        rows = [self.BR().bromide()]
        run(rows, lines=self.BR().peaks(), instrument_type="orbi")
        assert "bromine_m2" not in line_named(envelope_of(rows, "pa-br"), "81Br")

    def test_a_run_whose_gate_predates_it_asks_only_what_the_gate_asks(self):
        gate = LineGate(
            mz_tolerance_ppm=5.0,
            abundance_floor=0.01,
            detect_snr=10.0,
            detect_from=DETECT_FROM_CURVE,
            rel_detect_no_snr=0.10,
            tof=False,
            width_window=True,
            floor_span_mz=LIST_FLOOR_SPAN_MZ,
        )
        expected, _ = ask_absent_line(
            self.BR().bromide(),
            spectrum(("p-m0", self.BR.M0, 1000.0, 5.0), HIGHER),
            gate,
        )
        assert expected["lines"] == []


class TestTheLinesARunDidNotAsk:
    """MAS-1368: the record names every line of the pattern the gate left, and
    the pattern's total, so the card can name them and say what share of the
    pattern the found peaks carry.

    C6H5Cl2O-'s 37Cl line is 64% of its own: at a signal-to-noise of 4 its
    expected signal-to-noise is 2.6, under the default gate of 3.
    """

    CL = TestOnATofAHalogenShowsItsM2Line

    def judged(self, instrument: str, snr: float = 4.0, floor: float = 0.01) -> dict:
        rows = [self.CL().chlorophenol()]
        run(
            rows,
            lines=spectrum(("p-m0", self.CL.M0, 1000.0, snr), HIGHER),
            resolution=self.CL.tof,
            instrument_type=instrument,
            abundance_floor=floor,
        )
        return envelope_of(rows, "pa-cl")

    def pattern(self, floor: float = 0.01) -> tuple[list[str], list[float]]:
        _, shares, labels = predicted_envelope("C6H5Cl2O-", floor, self.CL.tof)
        return [str(label) for label in labels], [float(s) for s in shares]

    def test_a_faint_row_names_the_line_under_the_gate(self):
        record = self.judged("orbi")
        assert record["lines"] == []
        cl37 = next(line for line in record["not_asked"] if line["line"] == "37Cl")
        assert cl37["predicted_mz"] == pytest.approx(self.CL.CL37, abs=1e-4)
        assert cl37["predicted_share"] == pytest.approx(0.644, abs=1e-3)
        assert cl37["expected_snr"] == pytest.approx(0.644 * 4.0, abs=0.01)
        assert "state" not in cl37
        assert "under_list_floor" not in cl37

    def test_every_line_beyond_m0_is_in_one_list_in_the_pattern_s_order(self):
        labels, _ = self.pattern()
        for instrument in ("orbi", "tof"):
            record = self.judged(instrument)
            asked = [line["line"] for line in record["lines"]]
            left = [line["line"] for line in record["not_asked"]]
            assert not set(asked) & set(left)
            assert sorted(asked + left) == sorted(labels[1:])
            assert left == [label for label in labels[1:] if label in left]

    def test_the_total_is_the_sum_of_the_pattern_s_shares(self):
        _, shares = self.pattern()
        record = self.judged("orbi")
        assert record["pattern_share_total"] == pytest.approx(sum(shares), abs=1e-6)
        assert record["pattern_share_total"] == pytest.approx(
            1.0 + sum(line["predicted_share"] for line in record["not_asked"]),
            abs=1e-5,
        )
        # A dichloride's M0 is about half of its pattern.
        assert 1.0 / record["pattern_share_total"] == pytest.approx(0.55, abs=0.05)

    def test_on_a_tof_the_m2_line_is_asked_and_not_listed_as_left(self):
        record = self.judged("tof")
        (m2,) = record["lines"]
        assert (m2["line"], m2["tof_m2"]) == ("37Cl", True)
        assert "37Cl" not in [line["line"] for line in record["not_asked"]]
        assert record["not_asked"]

    def test_a_deep_pattern_lists_lines_from_a_thousandth_and_counts_the_rest(self):
        """Predicted to the default floor of 1e-5, most of the lines not asked
        lie under 0.1 % of the row's own line: the record counts them and does
        not list them. The total is still the whole pattern's."""
        labels, shares = self.pattern(1e-5)
        for instrument in ("orbi", "tof"):
            record = self.judged(instrument, floor=1e-5)
            asked = {line["line"] for line in record["lines"]}
            left = [(label, share) for label, share in zip(labels[1:], shares[1:])]
            left = [(label, share) for label, share in left if label not in asked]
            listed = [line["line"] for line in record["not_asked"]]
            assert listed == [label for label, share in left if share >= 1e-3]
            assert all(line["predicted_share"] >= 1e-3 for line in record["not_asked"])
            small = [label for label, share in left if share < 1e-3]
            assert small
            assert record["not_asked_left_out"] == len(small)
            assert record["pattern_share_total"] == pytest.approx(sum(shares), abs=1e-6)

    def test_a_shallow_pattern_leaves_none_out(self):
        record = self.judged("orbi")
        assert record["not_asked"]
        assert record["not_asked_left_out"] == 0

    def test_a_row_whose_every_line_is_asked_leaves_none(self):
        record = self.judged("orbi", snr=1e6)
        labels, _ = self.pattern()
        assert [line["line"] for line in record["lines"]] == labels[1:]
        assert record["not_asked"] == []

    def test_a_peak_with_no_signal_to_noise_records_no_expected_one(self):
        rows = [TestAnExpectedLineThatIsAbsent().bromide()]
        run(rows, lines=TestAnExpectedLineThatIsAbsent().peaks(snr=None))
        record = envelope_of(rows, "pa-br")
        assert [line["line"] for line in record["lines"]] == ["81Br"]
        assert record["not_asked"]
        assert all("expected_snr" not in line for line in record["not_asked"])


class TestTheGateARunAskedAt:
    """`LineGate`: what the run records it asked lines at, which a hand
    assignment on the run is asked at."""

    BR = TestAnExpectedLineThatIsAbsent

    def test_the_run_s_record_reads_back_as_its_gate(self):
        summary = run([row("pa-1")], lines=spectrum(("p-1", 181.07, 10.0, 1.0)))
        assert LineGate.from_record(summary) == LineGate(
            mz_tolerance_ppm=5.0,
            abundance_floor=0.01,
            detect_snr=3.0,
            detect_from=DETECT_DEFAULT,
            rel_detect_no_snr=0.10,
            tof=False,
            width_window=True,
            floor_span_mz=LIST_FLOOR_SPAN_MZ,
            bromine_m2=True,
        )

    def test_a_run_before_rule_set_18_reads_back_with_no_bromine_rule(self):
        summary = run([row("pa-1")], lines=spectrum(("p-1", 181.07, 10.0, 1.0)))
        summary["absent_line"].pop("bromine_m2")
        assert LineGate.from_record(summary).bromine_m2 is False

    def test_a_run_of_rule_set_16_reads_back_as_its_match_window_alone(self):
        summary = run([row("pa-1")], lines=spectrum(("p-1", 181.07, 10.0, 1.0)))
        for key in ("width_window", "floor_span_mz"):
            summary["absent_line"].pop(key)
        gate = LineGate.from_record(summary)
        assert (gate.width_window, gate.floor_span_mz) == (False, None)

    def test_a_curve_and_a_tof_read_back_too(self):
        summary = run(
            [row("pa-1")],
            lines=spectrum(("p-1", 181.07, 10.0, 1.0)),
            mz_tolerance_ppm=15.0,
            abundance_floor=0.02,
            envelope_tolerance=EnvelopeTolerance(detect_snr=7.5),
            instrument_type="tof",
        )
        assert LineGate.from_record(summary) == LineGate(
            mz_tolerance_ppm=15.0,
            abundance_floor=0.02,
            detect_snr=7.5,
            detect_from=DETECT_FROM_CURVE,
            rel_detect_no_snr=0.10,
            tof=True,
            width_window=True,
            floor_span_mz=LIST_FLOOR_SPAN_MZ,
            bromine_m2=True,
        )

    def test_the_share_asked_with_no_signal_to_noise_is_the_run_s(self, monkeypatch):
        # The run recorded the fit's constant as it stood; a hand row on the
        # run is asked at that share, not at what the constant reads today.
        from mascope_backend.api.new.peak_assignments import line_reading as module

        monkeypatch.setattr(module, "REL_DETECT_NO_SNR", 0.05)
        summary = run([row("pa-1")], lines=spectrum(("p-1", 181.07, 10.0, 1.0)))
        assert summary["absent_line"]["rel_detect_no_snr"] == 0.05
        monkeypatch.setattr(module, "REL_DETECT_NO_SNR", 0.10)

        gate = LineGate.from_record(summary)
        assert gate.rel_detect_no_snr == 0.05
        # From 5% the 13C lines at 6.5 and 6.4% are asked beside the 81Br line,
        # which a share of 10% would ask alone.
        case = self.BR()
        expected, _ = ask_absent_line(case.bromide(), case.peaks(snr=None), gate)
        assert expected["asks_share"] == 0.05
        assert [line["line"] for line in expected["lines"]] == [
            "13C",
            "81Br",
            "13C+81Br",
        ]

    def test_a_run_that_read_no_spectrum_asked_no_line(self):
        assert LineGate.from_record(run([row("pa-1")])) is None

    @pytest.mark.parametrize(
        "tiering",
        [
            None,
            "a string",
            {},
            {"absent_line": None},
            {"absent_line": {"spectrum": True}},
        ],
    )
    def test_a_run_from_before_the_rule_asked_none(self, tiering):
        assert LineGate.from_record(tiering) is None

    @pytest.mark.parametrize(
        "broken",
        [
            {"mz_tolerance_ppm": None},
            {"abundance_floor": "0.01"},
            {"detect_snr": True},
            {"detect_snr": float("nan")},
            {"mz_tolerance_ppm": float("inf")},
            {"mz_tolerance_ppm": 0.0},
            {"abundance_floor": -0.01},
            {"rel_detect_no_snr": None},
            {"rel_detect_no_snr": 0.0},
        ],
    )
    def test_a_record_that_does_not_say_what_it_asked_at_asks_nothing(self, broken):
        summary = run([row("pa-1")], lines=spectrum(("p-1", 181.07, 10.0, 1.0)))
        summary["absent_line"].update(broken)
        assert LineGate.from_record(summary) is None

    def test_asking_one_row_records_its_lines_and_leaves_its_tier(self):
        # The tiering pass and the curation path each decide what the reason
        # does to the row: this only reads.
        case = self.BR()
        bromide = case.bromide()
        expected, reason = ask_absent_line(
            bromide,
            case.peaks(br81=False),
            LineGate.from_record(
                run([row("pa-1")], lines=spectrum(("p-1", 181.07, 10.0, 1.0)))
            ),
        )
        assert bromide["provenance"][PREDICTED_ENVELOPE] is expected
        assert line_named(expected, "81Br")["state"] == LINE_ABSENT
        assert reason["rule"] == REASON_ABSENT_LINE
        assert reason["line"] == "81Br"
        assert bromide["tier"] == "assigned"
        assert "tier_reasons" not in bromide["provenance"]

    def test_the_gate_s_window_floor_and_instrument_reach_the_lines(self):
        # A 15 ppm window reads a peak 10 ppm off as the line; a TOF gate
        # asks a bromine reading's M+2 line at a signal-to-noise the default
        # gate would not; a floor above the 13C lines predicts none of them.
        case = self.BR()
        off = case.BR81 * (1 + 10e-6)
        lines = case.peaks(br81=False, extra=[("p-off", off, 900.0, 90.0)])
        wide = LineGate(15.0, 0.01, 3.0, DETECT_DEFAULT, 0.1, False)
        expected, reason = ask_absent_line(case.bromide(), lines, wide)
        assert line_named(expected, "81Br")["peak_id"] == "p-off"
        assert reason is None

        dim = spectrum(("p-m0", case.M0, 1000.0, 1.0), HIGHER)
        expected, _ = ask_absent_line(
            case.bromide(), dim, LineGate(5.0, 0.01, 3.0, DETECT_DEFAULT, 0.1, True)
        )
        assert [line["line"] for line in expected["lines"]] == ["81Br"]
        expected, _ = ask_absent_line(
            case.bromide(), dim, LineGate(5.0, 0.01, 3.0, DETECT_DEFAULT, 0.1, False)
        )
        assert expected["lines"] == []

        expected, _ = ask_absent_line(
            case.bromide(),
            case.peaks(),
            LineGate(5.0, 0.1, 3.0, DETECT_DEFAULT, 0.1, False),
        )
        assert [line["line"] for line in expected["lines"]] == ["81Br"]

    def test_the_curve_s_word_reaches_the_reason(self):
        case = self.BR()
        _, reason = ask_absent_line(
            case.bromide(),
            case.peaks(br81=False),
            LineGate(5.0, 0.01, 3.0, DETECT_FROM_CURVE, 0.1, False),
        )
        assert reason["detail"].endswith("the file's own detection curve)")


def tof_widths(mz: float) -> float:
    """A TOF whose lines are 200 ppm wide at every m/z."""
    return 5000.0


def orbitrap_widths(mz: float) -> float:
    """An Orbitrap at 120,000 at m/z 200, its resolving power falling as 1/sqrt(m)."""
    return 120000.0 * math.sqrt(200.0 / mz)


def widths_spectrum(*peaks: tuple, resolution=tof_widths) -> SpectrumLines:
    """The sample's peaks, each ``(id, m/z, intensity)``, at a resolving power.

    No signal-to-noise, so the absent-line rule asks only lines of a tenth of
    the ion's own and up, which C6H13O6+ has none of.
    """
    return SpectrumLines(
        [peak[0] for peak in peaks],
        [peak[1] for peak in peaks],
        [peak[2] for peak in peaks],
        None,
        resolution,
    )


def count_maxima(sigmas: float, ratio: float) -> int:
    """The maxima of two unit Gaussians ``sigmas`` apart, one ``ratio`` as tall."""
    x = np.linspace(-6.0, sigmas + 6.0, 200001)
    curve = np.exp(-(x**2) / 2.0) + ratio * np.exp(-((x - sigmas) ** 2) / 2.0)
    rise = np.diff(curve)
    return int(np.sum((rise[:-1] > 0) & (rise[1:] <= 0)))


class TestTheBimodalityCriterion:
    """Two lines of one width show as two peaks only once their sum has two
    maxima, and how far apart that takes depends on their heights."""

    def test_equal_heights_turn_bimodal_at_two_standard_deviations(self):
        assert critical_separation(1.0) == pytest.approx(2.0 / FWHM_IN_SIGMA, rel=1e-9)
        assert critical_separation(1.0) == pytest.approx(0.849, abs=5e-4)
        # In half widths, the number the reference engine's table read 2.36.
        assert 2.0 * critical_separation(1.0) == pytest.approx(1.699, abs=5e-4)

    def test_a_pair_at_one_to_fifty_needs_1_65_widths(self):
        assert critical_separation(1 / 50) == pytest.approx(1.651, abs=5e-4)

    def test_it_reads_the_heights_either_way_round(self):
        assert critical_separation(50.0) == critical_separation(1 / 50)
        assert separated(1.64, 50.0) is False
        assert separated(1.66, 1 / 50) is True

    @pytest.mark.parametrize("ratio", [1.0, 0.5, 0.1, 1 / 50, 1e-3])
    def test_it_is_where_the_sum_of_two_gaussians_has_two_maxima(self, ratio):
        critical = critical_separation(ratio) * FWHM_IN_SIGMA
        assert count_maxima(critical * 0.99, ratio) == 1
        assert count_maxima(critical * 1.01, ratio) == 2

    def test_at_the_criterion_itself_the_pair_is_one_peak(self):
        assert separated(0.849, 1.0) is False
        assert separated(0.85, 1.0) is True

    def test_the_reach_is_the_criterion_at_the_most_lopsided_pair(self):
        lines = widths_spectrum(("a", 100.0, 1.0), ("b", 200.0, 1000.0))
        assert separation_reach(lines) == critical_separation(1e-3)
        assert separation_reach(widths_spectrum(("a", 100.0, 0.0))) == 0.0


class TestAPeakThatIsNotSeparated:
    """Step 3.4f: the instrument did not separate the row's peak from a
    neighbour's, so the peak's centroid and height are not the ion's own.

    C6H12O6 read as C6H13O6+ on a TOF whose lines are 200 ppm wide: 36.2 mDa
    at its m/z of 181.0707.
    """

    M = 181.0707
    WIDTH = M / 5000.0

    def own(self, **kwargs) -> dict:
        fields = {"mz": self.M, "peak": "p-own", "channels": SEEN_TWICE} | kwargs
        return row("pa-1", **fields)

    def beside(self, widths: float, intensity: float = 800.0, peak: str = "p-nb"):
        return (peak, self.M + widths * self.WIDTH, intensity)

    def lines(
        self, *others: tuple, resolution=tof_widths, height: float = 1000.0
    ) -> SpectrumLines:
        return widths_spectrum(
            ("p-own", self.M, height), *others, resolution=resolution
        )

    def reason(self, rows: list[dict], row_id: str = "pa-1") -> dict:
        (found,) = [
            r for r in reasons_of(rows, row_id) if r["rule"] == REASON_UNRESOLVED_PEAK
        ]
        return found

    def test_an_overlapped_peak_loses_the_top_tier(self):
        rows = [self.own()]
        summary = run(rows, lines=self.lines(self.beside(0.6)))
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_UNRESOLVED_PEAK in rules_on(rows, "pa-1")
        assert summary["capped_by_rule"] == {REASON_UNRESOLVED_PEAK: 1}

    def test_the_reason_names_the_neighbour_its_distance_and_its_height(self):
        rows = [self.own()]
        run(rows, lines=self.lines(self.beside(0.6)))
        reason = self.reason(rows)
        assert reason["caps"] is True
        assert reason["neighbour_peak_id"] == "p-nb"
        assert reason["neighbour_mz"] == pytest.approx(self.M + 0.6 * self.WIDTH)
        assert reason["widths"] == pytest.approx(0.6)
        assert reason["height_ratio"] == pytest.approx(0.8)
        assert reason["critical_widths"] == pytest.approx(0.976)
        assert reason["unseparated"] == 1
        assert reason["detail"] == (
            "its peak sits 0.60 widths from a peak at m/z 181.0924 at 80.0% of its "
            "height, short of the 0.98 widths two lines of these heights need to "
            "show as two peaks: the instrument did not separate them, so neither "
            "the peak's mass nor its height is the ion's own"
        )

    def test_a_taller_neighbour_is_named_by_how_much_taller(self):
        rows = [self.own()]
        run(rows, lines=self.lines(self.beside(-0.9, 2500.0)))
        reason = self.reason(rows)
        assert reason["height_ratio"] == pytest.approx(2.5)
        assert "a peak at m/z 181.0381 2.5 times as tall," in reason["detail"]

    def test_the_heights_decide_how_far_apart_is_apart(self):
        # 1.2 widths parts two lines of equal height, and not a line fifty
        # times smaller from the taller one: a shoulder on its flank.
        equal = [self.own()]
        run(equal, lines=self.lines(self.beside(1.2, 1000.0)))
        assert tier_of(equal, "pa-1") == "assigned"
        assert envelope_of_separation(equal)["separated"] is True

        shoulder = [self.own(intensity=20.0)]
        run(shoulder, lines=self.lines(self.beside(1.2, 1000.0), height=20.0))
        assert tier_of(shoulder, "pa-1") == "candidate"

    def test_a_small_line_on_the_flank_is_found_as_far_as_the_criterion_reaches(
        self,
    ):
        # At a thousandth of the tall line's height the row's line merges with
        # it out to 1.99 widths.
        near = [self.own(intensity=1.0)]
        run(near, lines=self.lines(self.beside(1.95, 1000.0), height=1.0))
        assert tier_of(near, "pa-1") == "candidate"
        clear = [self.own(intensity=1.0)]
        run(clear, lines=self.lines(self.beside(2.0, 1000.0), height=1.0))
        assert tier_of(clear, "pa-1") == "assigned"

    def test_the_record_names_the_nearest_and_counts_the_rest(self):
        # The shoulder nearest of all is under 0.3 of the peak's height, so it
        # is neither named nor counted.
        rows = [self.own()]
        run(
            rows,
            lines=self.lines(
                self.beside(0.7, 900.0),
                self.beside(-0.4, 600.0, peak="p-near"),
                self.beside(0.2, 250.0, peak="p-shoulder"),
            ),
        )
        record = envelope_of_separation(rows)
        assert record["fwhm_ppm"] == pytest.approx(200.0)
        assert record["separated"] is False
        assert record["unseparated"] == 2
        assert record["neighbour"]["peak_id"] == "p-near"
        assert record["neighbour"]["widths"] == pytest.approx(0.4)
        assert self.reason(rows)["detail"].endswith(
            "is the ion's own; nor is one more peak beside it"
        )

    def test_a_peak_with_no_height_is_no_neighbour(self):
        rows = [self.own()]
        run(rows, lines=self.lines(self.beside(0.3, 0.0)))
        assert tier_of(rows, "pa-1") == "assigned"
        assert envelope_of_separation(rows) == {
            "fwhm_ppm": 200.0,
            "separated": True,
            "unseparated": 0,
        }

    def test_a_list_naming_the_compound_is_no_escape(self):
        rows = [self.own(source="database", compound="tc-1")]
        run(rows, lines=self.lines(self.beside(0.6)))
        assert tier_of(rows, "pa-1") == "candidate"

    def test_a_series_of_the_batch_is_no_escape(self):
        # A homologue vouches for the formula, not for the peak's mass.
        rows = [self.own(provenance={SERIES: SERIES_BLOCK})]
        run(rows, lines=self.lines(self.beside(0.6)))
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_UNRESOLVED_PEAK in rules_on(rows, "pa-1")

    def test_a_line_of_its_own_envelope_is_no_neighbour(self):
        # C6H12O6 through bromide: at a resolving power of 100 a line is 2.6
        # Da wide, so the ion's 81Br line 2 Da up sits 0.77 widths from it at
        # 97% of its height, inside the 0.88 widths such a pair needs. A peak
        # as far below is a neighbour; the one on the 81Br line is the ion's
        # own.
        def low(mz: float) -> float:
            return 100.0

        ion = "C6H12O6Br-"
        m0_mz, _ = line_at(ion, "M0")
        br81_mz, br81_share = line_at(ion, "81Br")
        # 2 ppm off the predicted line, inside the run's 5 ppm match window.
        br81 = ("p-81br", br81_mz * (1 + 2e-6), 1000.0 * br81_share)

        def bromide() -> dict:
            return self.own(mz=m0_mz, ion=ion)

        def spectrum_of(*others: tuple) -> SpectrumLines:
            return widths_spectrum(
                ("p-own", m0_mz, 1000.0), br81, *others, resolution=low
            )

        own_line = [bromide()]
        run(own_line, lines=spectrum_of())
        assert tier_of(own_line, "pa-1") == "assigned"
        assert envelope_of_separation(own_line)["separated"] is True

        below = [bromide()]
        run(below, lines=spectrum_of(("p-below", 2 * m0_mz - br81_mz, br81[2])))
        assert tier_of(below, "pa-1") == "candidate"
        assert REASON_UNRESOLVED_PEAK in rules_on(below, "pa-1")
        assert envelope_of_separation(below)["neighbour"]["peak_id"] == "p-below"

    def test_a_peak_inside_its_own_match_window_is_a_neighbour(self):
        # 4 ppm from the row's peak, a fiftieth of a width: no line of its own
        # envelope, which starts a mass unit up.
        rows = [self.own()]
        run(rows, lines=self.lines(("p-twin", self.M * (1 + 4e-6), 800.0)))
        assert tier_of(rows, "pa-1") == "candidate"

    def test_a_row_whose_own_peak_has_no_height_is_not_asked(self):
        rows = [self.own()]
        run(rows, lines=widths_spectrum(("p-own", self.M, 0.0), self.beside(0.6)))
        assert tier_of(rows, "pa-1") == "assigned"
        assert PEAK_SEPARATION not in rows[0]["provenance"]

    def test_a_row_whose_ion_predicts_no_envelope_is_still_read(self):
        rows = [self.own(ion=None)]
        run(rows, lines=self.lines(self.beside(0.6)))
        assert tier_of(rows, "pa-1") == "candidate"

    def test_a_resolved_orbitrap_pair_is_untouched(self):
        # 10 ppm apart: 1.26 widths on an Orbitrap, where a line here is 7.9
        # ppm wide, and a twentieth of one on the TOF.
        other = ("p-nb", self.M * (1 + 10e-6), 1000.0)
        orbitrap = [self.own()]
        run(orbitrap, lines=self.lines(other, resolution=orbitrap_widths))
        assert tier_of(orbitrap, "pa-1") == "assigned"
        assert envelope_of_separation(orbitrap)["fwhm_ppm"] == pytest.approx(7.929)
        tof = [self.own()]
        run(tof, lines=self.lines(other))
        assert tier_of(tof, "pa-1") == "candidate"

    def pair(self, ratio: float) -> list[dict]:
        """The row's peak and a committed shorter one 0.6 widths up."""
        shorter = row(
            "pa-2",
            "C9H10O3",
            mz=self.M + 0.6 * self.WIDTH,
            peak="p-nb",
            intensity=1000.0 * ratio,
            ion=None,
            channels=SEEN_TWICE,
        )
        return [self.own(), shorter]

    def test_in_a_lopsided_pair_the_shorter_is_capped_and_the_taller_is_not(self):
        # Two committed rows 0.6 widths apart at 1:5, inside the 1.31 widths
        # such a pair needs. The shorter is asked against the taller; the
        # taller has no neighbour of 0.3 of its height.
        rows = self.pair(1 / 5)
        summary = run(rows, lines=self.lines(self.beside(0.6, 1000.0 / 5)))
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_UNRESOLVED_PEAK not in rules_on(rows, "pa-1")
        assert envelope_of_separation(rows)["separated"] is True
        assert tier_of(rows, "pa-2") == "candidate"
        reason = self.reason(rows, "pa-2")
        assert reason["neighbour_peak_id"] == "p-own"
        assert reason["height_ratio"] == pytest.approx(5.0)
        assert summary["unresolved_peak"]["unseparated"] == 1

    def test_in_a_pair_at_1_3_both_are_capped(self):
        # A third of the taller one's height is over the floor, so the taller
        # is asked too, inside the 1.21 widths a pair at 1:3 needs.
        rows = self.pair(1 / 3)
        summary = run(rows, lines=self.lines(self.beside(0.6, 1000.0 / 3)))
        assert tier_of(rows, "pa-1") == "candidate"
        taller = self.reason(rows)
        assert taller["neighbour_peak_id"] == "p-nb"
        assert taller["height_ratio"] == 0.3333
        assert taller["critical_widths"] == pytest.approx(1.208, abs=1e-3)
        assert tier_of(rows, "pa-2") == "candidate"
        assert self.reason(rows, "pa-2")["height_ratio"] == pytest.approx(3.0)
        assert summary["unresolved_peak"]["unseparated"] == 2

    def test_the_taller_is_capped_beside_a_neighbour_at_0_6_of_its_height(self):
        rows = [self.own()]
        run(rows, lines=self.lines(self.beside(0.6, 600.0)))
        assert tier_of(rows, "pa-1") == "candidate"
        assert self.reason(rows)["height_ratio"] == pytest.approx(0.6)

    def test_a_shorter_neighbour_counts_from_0_3_of_the_peak_s_height(self):
        assert NEIGHBOUR_HEIGHT_FLOOR == 0.3
        at_floor = [self.own()]
        run(at_floor, lines=self.lines(self.beside(0.6, 300.0)))
        assert tier_of(at_floor, "pa-1") == "candidate"
        assert self.reason(at_floor)["height_ratio"] == pytest.approx(0.3)

        under = [self.own()]
        run(under, lines=self.lines(self.beside(0.6, 299.0)))
        assert tier_of(under, "pa-1") == "assigned"
        assert envelope_of_separation(under) == {
            "fwhm_ppm": 200.0,
            "separated": True,
            "unseparated": 0,
        }

    def test_a_spectrum_without_widths_asks_nothing(self):
        rows = [self.own()]
        lines = widths_spectrum(
            ("p-own", self.M, 1000.0), self.beside(0.1), resolution=None
        )
        summary = run(rows, lines=lines)
        assert tier_of(rows, "pa-1") == "assigned"
        assert PEAK_SEPARATION not in rows[0]["provenance"]
        assert summary["unresolved_peak"] == {
            "widths": False,
            "asked": 0,
            "unseparated": 0,
            "lifted_by_partner": 0,
        }

    def test_a_row_whose_peak_the_spectrum_lacks_is_not_asked(self):
        rows = [self.own(peak="p-elsewhere")]
        summary = run(rows, lines=self.lines(self.beside(0.1)))
        assert PEAK_SEPARATION not in rows[0]["provenance"]
        assert summary["unresolved_peak"]["asked"] == 0

    def test_its_isotopologues_go_with_it(self):
        rows = [self.own(), line_of("pa-1")]
        summary = run(rows, lines=self.lines(self.beside(0.6)))
        assert tier_of(rows, "pa-1-13C") == "candidate"
        assert summary["capped_isotopologues"] == 1

    def test_the_run_records_what_the_rule_read(self):
        rows = [
            self.own(),
            row("pa-2", mz=300.0, peak="p-far"),
            row("pa-3", mz=350.0, peak="p-further"),
        ]
        far = (("p-far", 300.0, 500.0), ("p-further", 350.0, 500.0))
        summary = run(rows, lines=self.lines(self.beside(0.6), *far))
        assert summary["unresolved_peak"] == {
            "widths": True,
            "asked": 3,
            "unseparated": 1,
            "lifted_by_partner": 0,
        }


def envelope_of_separation(rows: list[dict], row_id: str = "pa-1") -> dict:
    entry = next(r for r in rows if r["peak_assignment_id"] == row_id)
    return entry["provenance"][PEAK_SEPARATION]


class TestASecondChannelOnASeparatedPeak:
    """The one escape: the neutral committed through another channel on a peak
    the instrument separated, read by the same test. A partner it did not
    separate either corroborates a mass it did not measure."""

    M = TestAPeakThatIsNotSeparated.M
    WIDTH = TestAPeakThatIsNotSeparated.WIDTH
    #: C6H12O6 through ammonium, C6H16NO6+.
    PARTNER_MZ = 198.0972
    NOTATION = {"im-h": "[M+H]+", "im-nh4": "[M+NH4]+"}

    def reading(self, row_id: str, mz: float, peak: str, mechanism: str) -> dict:
        entry = row(row_id, mz=mz, peak=peak, channels=SEEN_TWICE)
        entry["ionization_mechanism_id"] = mechanism
        return entry

    def rows(self, *extra: dict) -> list[dict]:
        return [
            self.reading("pa-1", self.M, "p-own", "im-h"),
            self.reading("pa-2", self.PARTNER_MZ, "p-partner", "im-nh4"),
            *extra,
        ]

    def lines(self, *, partner_overlapped: bool, extra=()) -> SpectrumLines:
        width = self.PARTNER_MZ / 5000.0
        peaks = [
            ("p-own", self.M, 1000.0),
            ("p-nb", self.M + 0.6 * self.WIDTH, 800.0),
            ("p-partner", self.PARTNER_MZ, 400.0),
            *extra,
        ]
        if partner_overlapped:
            peaks.append(("p-partner-nb", self.PARTNER_MZ - 0.5 * width, 400.0))
        return widths_spectrum(*peaks)

    def test_a_separated_partner_lifts_it(self):
        rows = self.rows()
        summary = run(
            rows,
            lines=self.lines(partner_overlapped=False),
            notation_by_id=self.NOTATION,
        )
        assert tier_of(rows, "pa-1") == "assigned"
        assert REASON_UNRESOLVED_PEAK not in rules_on(rows, "pa-1")
        assert rows[0]["provenance"]["cross_channel"][SEPARATED_THROUGH] == ["[M+NH4]+"]
        assert rows[1]["provenance"]["cross_channel"][SEPARATED_THROUGH] == []
        assert summary["unresolved_peak"]["lifted_by_partner"] == 1

    def test_the_facts_record_the_partner_and_no_unseparated_peak(self):
        # MAS-1650: the unseparated peak is a fact where its rule's reason
        # would be, so the level reads the escape as the rule does.
        rows = self.rows()
        run(
            rows,
            lines=self.lines(partner_overlapped=False),
            notation_by_id=self.NOTATION,
        )
        assert facts_of(rows, "pa-1") == {SEPARATED_THROUGH: ["[M+NH4]+"]}

    def test_an_overlapped_partner_leaves_the_unseparated_peak_a_fact(self):
        rows = self.rows()
        run(
            rows,
            lines=self.lines(partner_overlapped=True),
            notation_by_id=self.NOTATION,
        )
        (reason,) = [
            r for r in reasons_of(rows, "pa-1") if r["rule"] == REASON_UNRESOLVED_PEAK
        ]
        assert facts_of(rows, "pa-1") == {
            SEPARATED_THROUGH: [],
            UNRESOLVED_PEAK: cited(reason),
        }

    def test_a_round_drops_the_facts_an_earlier_round_found(self):
        # The judging loop tiers the ledger again each round.
        rows = self.rows()
        notation = self.NOTATION
        run(rows, lines=self.lines(partner_overlapped=True), notation_by_id=notation)
        assert UNRESOLVED_PEAK in facts_of(rows, "pa-1")
        run(rows, lines=self.lines(partner_overlapped=False), notation_by_id=notation)
        assert facts_of(rows, "pa-1") == {SEPARATED_THROUGH: ["[M+NH4]+"]}

    def test_a_partner_that_is_the_taller_of_a_lopsided_pair_lifts_it(self):
        # The partner's peak has a shoulder 0.5 widths off at a quarter of its
        # height, which the same test does not count against it.
        width = self.PARTNER_MZ / 5000.0
        shoulder = ("p-partner-shoulder", self.PARTNER_MZ - 0.5 * width, 100.0)
        rows = self.rows()
        summary = run(
            rows,
            lines=self.lines(partner_overlapped=False, extra=[shoulder]),
            notation_by_id=self.NOTATION,
        )
        assert envelope_of_separation(rows, "pa-2")["separated"] is True
        assert tier_of(rows, "pa-1") == "assigned"
        assert rows[0]["provenance"]["cross_channel"][SEPARATED_THROUGH] == ["[M+NH4]+"]
        assert summary["unresolved_peak"]["lifted_by_partner"] == 1

    def test_a_separated_row_with_a_separated_partner_lifts_nothing(self):
        rows = self.rows()
        lines = widths_spectrum(
            ("p-own", self.M, 1000.0), ("p-partner", self.PARTNER_MZ, 400.0)
        )
        summary = run(rows, lines=lines, notation_by_id=self.NOTATION)
        assert rows[0]["provenance"]["cross_channel"][SEPARATED_THROUGH] == ["[M+NH4]+"]
        assert summary["unresolved_peak"]["lifted_by_partner"] == 0

    def test_an_overlapped_partner_does_not(self):
        rows = self.rows()
        summary = run(
            rows,
            lines=self.lines(partner_overlapped=True),
            notation_by_id=self.NOTATION,
        )
        assert tier_of(rows, "pa-1") == "candidate"
        assert tier_of(rows, "pa-2") == "candidate"
        assert rows[0]["provenance"]["cross_channel"][SEPARATED_THROUGH] == []
        assert summary["unresolved_peak"]["lifted_by_partner"] == 0
        (reason,) = [
            r for r in reasons_of(rows, "pa-1") if r["rule"] == REASON_UNRESOLVED_PEAK
        ]
        assert reason["detail"].endswith(
            "; C6H12O6 is also committed through [M+NH4]+, on a peak the instrument "
            "did not separate either"
        )

    def test_a_given_channel_is_no_escape_for_the_samples_own_reading(self):
        # MAS-1039: a batch decision read through a channel the sample's
        # spectrum did not open is no partner of the sample's own reading, as
        # a run of the sample never reads it. The given reading itself still
        # reads the sample's own reading as its partner.
        rows = self.rows()
        run(
            rows,
            lines=self.lines(partner_overlapped=False),
            notation_by_id=self.NOTATION,
            given_channels=frozenset({"[M+NH4]+"}),
        )
        assert tier_of(rows, "pa-1") == "candidate"
        assert SEPARATED_THROUGH not in rows[0]["provenance"]["cross_channel"]
        assert rows[1]["provenance"]["cross_channel"][SEPARATED_THROUGH] == []

    def test_a_reading_through_its_own_channel_is_no_escape(self):
        again = self.reading("pa-3", 250.0, "p-again", "im-h")
        rows = [self.reading("pa-1", self.M, "p-own", "im-h"), again]
        run(
            rows,
            lines=self.lines(
                partner_overlapped=False, extra=[("p-again", 250.0, 500.0)]
            ),
            notation_by_id=self.NOTATION,
        )
        assert tier_of(rows, "pa-1") == "candidate"
        assert SEPARATED_THROUGH not in rows[0]["provenance"]["cross_channel"]

    def test_a_partner_whose_peak_was_not_read_is_no_escape(self):
        rows = self.rows()
        rows[1]["sample_peak_id"] = "p-gone"
        run(
            rows,
            lines=self.lines(partner_overlapped=False),
            notation_by_id=self.NOTATION,
        )
        assert tier_of(rows, "pa-1") == "candidate"
        assert SEPARATED_THROUGH not in rows[0]["provenance"]["cross_channel"]
        (reason,) = [
            r for r in reasons_of(rows, "pa-1") if r["rule"] == REASON_UNRESOLVED_PEAK
        ]
        assert "also committed" not in reason["detail"]

    def test_one_separated_reading_through_a_channel_is_enough(self):
        # The partner channel holds two readings of the neutral, one on a peak
        # the instrument did not separate and one on a peak it did.
        overlapped = self.reading("pa-3", 260.0, "p-third", "im-nh4")
        rows = self.rows(overlapped)
        width = 260.0 / 5000.0
        extra = [("p-third", 260.0, 300.0), ("p-third-nb", 260.0 + 0.3 * width, 300.0)]
        run(
            rows,
            lines=self.lines(partner_overlapped=False, extra=extra),
            notation_by_id=self.NOTATION,
        )
        assert tier_of(rows, "pa-1") == "assigned"
        assert rows[0]["provenance"]["cross_channel"][SEPARATED_THROUGH] == ["[M+NH4]+"]


def fragment_of(*parents: tuple[str, str, float]) -> dict:
    """A cross-channel record naming the heavier ions a row's ion may be the
    in-source fragment of, as ``(parent, loss, height ratio)``."""
    return {
        "channels": SEEN_TWICE,
        "in_source_fragment_of": [
            {
                "parent": parent,
                "loss": loss,
                "via": "[M+H]+",
                "parent_peak_assignment_id": f"pa-{parent}",
                "height_ratio": ratio,
            }
            for parent, loss, ratio in parents
        ],
    }


class TestAPossibleInSourceFragment:
    def test_it_is_named_and_caps_nothing(self):
        rows = [
            row(
                "pa-1",
                provenance={"cross_channel": fragment_of(("C6H14O7", "H2O", 0.25))},
            )
        ]
        summary = run(rows)
        assert tier_of(rows, "pa-1") == "assigned"
        (reason,) = [
            reason
            for reason in rows[0]["provenance"]["tier_reasons"]
            if reason["rule"] == REASON_IN_SOURCE_FRAGMENT
        ]
        assert reason["caps"] is False
        assert reason["detail"] == (
            "the run also commits C6H14O7 through [M+H]+, whose ion less H2O is "
            "this row's ion, so this peak may be that ion's in-source fragment "
            "rather than a compound of its own; its peak is 0.25 times as tall "
            "as that one. Recorded as a grouping, not weighed as evidence"
        )
        assert summary[REASON_IN_SOURCE_FRAGMENT] == 1
        # It is not what the row stands on: the row still names that.
        assert REASON_CORROBORATED in rules_on(rows, "pa-1")

    def test_a_small_height_ratio_reads_in_significant_figures(self):
        rows = [
            row(
                "pa-1",
                provenance={"cross_channel": fragment_of(("C6H14O7", "H2O", 3.333e-5))},
            )
        ]
        run(rows)
        (reason,) = [
            reason
            for reason in rows[0]["provenance"]["tier_reasons"]
            if reason["rule"] == REASON_IN_SOURCE_FRAGMENT
        ]
        assert "; its peak is 3.3e-05 times as tall as that one." in reason["detail"]

    def test_it_is_named_on_a_capped_row_too(self):
        rows = [
            row(
                "pa-1",
                RADICAL,
                provenance={"cross_channel": fragment_of(("C6H13O7", "H2O", 0.5))},
            )
        ]
        run(rows)
        assert tier_of(rows, "pa-1") == "candidate"
        assert REASON_IN_SOURCE_FRAGMENT in rules_on(rows, "pa-1")

    def test_the_brightest_heavier_ion_is_named_and_the_rest_counted(self):
        rows = [
            row(
                "pa-1",
                provenance={
                    "cross_channel": fragment_of(
                        ("C7H12O8", "CO2", 0.1), ("C6H14O7", "H2O", 0.3)
                    )
                },
            )
        ]
        run(rows)
        (reason,) = [
            reason
            for reason in rows[0]["provenance"]["tier_reasons"]
            if reason["rule"] == REASON_IN_SOURCE_FRAGMENT
        ]
        assert reason["detail"].startswith("the run also commits C7H12O8")
        assert "less CO2" in reason["detail"]
        assert "; 1 more such ion." in reason["detail"]

    def test_a_row_in_no_pair_is_not_named(self):
        rows = [row("pa-1", channels=SEEN_TWICE)]
        summary = run(rows)
        assert REASON_IN_SOURCE_FRAGMENT not in rules_on(rows, "pa-1")
        assert summary[REASON_IN_SOURCE_FRAGMENT] == 0
