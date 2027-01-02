"""The batch's level: each batch peak's reading one pooled pair (MAS-1634).

``batch_level`` reads a batch peak's records into peaky's rules: its window
record's competitors and chains, its batch checks' vetoes, its route fact,
its TOF test set, and the pair facts pooled over its members (the line tests,
the series line test, lowconf and fluorine, the split, the amine facts); it
iterates the series exclusion with the anchors the pass reads to a fixed
point, and lays the urea cluster-partner rule over the converged levels.
"""

from __future__ import annotations

import copy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from mascope_backend.api.new.peak_assignments import level_competitors
from mascope_backend.api.new.peak_assignments import level_scale as scale
from mascope_backend.api.new.peak_assignments.batch_level import (
    BatchContext,
    MemberLevel,
    batch_context,
    batch_level_fields,
    batch_level_record_of,
    batch_pair,
    fact_records,
    level_columns,
    levels_outcome,
    read_levels,
    row_batch_level,
    series_out,
    standing_batch_level_record,
)
from mascope_backend.api.new.peak_assignments.level_rules import (
    FINAL_RUN,
    Options,
    decide,
)
from mascope_backend.api.new.peak_assignments.split_facts import record_splits
from mascope_tools.composition import amine_gate, profiles
from mascope_tools.composition.level_space import _ion_of, counts_of
from mascope_tools.composition.utils import parse_ionization


ORBITRAP = BatchContext(instrument={"class": "orbitrap", "assessed": True})


def reading_entry(formula, mechanism, *, committed=False, plausible=True, **more):
    out = {"mechanism": mechanism, "formula": formula, "plausible": plausible}
    if committed:
        out["committed"] = True
    out.update(more)
    return out


def anchor(
    peak_id="bp-1",
    formula="C10H16O4",
    ion="C10H16NO7-",
    mechanism="m-no3",
    *,
    competitors=None,
    chains=None,
    vetoes=None,
    route=None,
    tof=None,
    mode="mode-neg",
) -> SimpleNamespace:
    reads = {
        "formula": formula,
        "ion_formula": ion,
        "ionization_mechanism_id": mechanism,
    }
    provenance = {
        "calibrated_window": {
            **reads,
            "pooled_mz": 262.08,
            "z": 0.4,
            "inside": True,
            "competitors": {
                "competitors": competitors or [],
                "competitors_total": len(competitors or []),
                "not_counted": [],
                "kept_out": [],
            },
            "series_chains": chains or {"chains": [], "competitors": []},
        }
    }
    if vetoes is not None:
        provenance["batch_checks"] = {**reads, "vetoes": vetoes}
    if route is not None:
        provenance["route_fact"] = {
            "formula": formula,
            "ionization_mechanism_id": mechanism,
            **route,
        }
    if tof is not None:
        provenance["tof_test_set"] = {**reads, "pooled_mz": 262.08, **tof}
    return SimpleNamespace(
        batch_peak_id=peak_id,
        consensus_formula=formula,
        consensus_ion_formula=ion,
        ionization_mechanism_id=mechanism,
        ionization_mode_id=mode,
        consensus_role=None,
        isotopologue_of=None,
        provenance=provenance,
    )


def record(channel="[M+NO3]-", readings=None, **pooled) -> dict:
    split = {
        "ion": "C10H16NO7-",
        "channel": channel,
        "grid": ["[M+NO3]-", "[M-H]-"],
        "readings": readings
        or [
            reading_entry("C10H16O4", channel, committed=True),
            reading_entry("C10H17NO7", "[M-H]-", plausible=False, fails="senior_cap"),
        ],
        "locked": [],
        "space": {"profile": "NO3"},
    }
    base_pooled = {
        "isotope_lines": {
            "nmin": 3,
            "a": [],
            "b": [],
            "matched": {"neutral": [], "adduct": [], "lines": []},
            "excluded": [],
            "contradicted": False,
        },
    }
    base_pooled.update(pooled)
    return {"split_facts": split, "pair_facts": base_pooled}


def members(n=3, **changes) -> list[MemberLevel]:
    out = []
    for k in range(n):
        values = dict(
            sample_item_id=f"s-{k}",
            level="4b",
            record=None,
            ion_formula="C10H16NO7-",
            intensity=1000.0 * (k + 1),
            facts={"formula_structures": {"count": None}},
            evidence=0.9,
            plausibility=0.9,
            mass_z=0.5,
        )
        values.update(changes)
        out.append(MemberLevel(**values))
    return out


def level(peak, rec, ctx=ORBITRAP, held=None):
    pair, _ = batch_pair(peak, held or members(), rec, ctx)
    return decide(pair)


# --- the pooled pair ----------------------------------------------------------------


def test_a_batch_peak_with_its_facts_reads_by_peakys_rules():
    assert level(anchor(), record()).level == scale.LEVEL_4B


def test_a_batch_not_assessed_reads_na():
    ctx = BatchContext(
        instrument={"class": "tof", "assessed": False, "reason": "no_tof_axis"}
    )
    result = level(anchor(), record(), ctx)
    assert result.level == scale.NOT_ASSESSED
    assert "no fitted mass axis" in result.evidence


def test_a_mode_with_no_run_window_states_no_level_on_its_own_pairs():
    # The windows are stated per ionization mode (MAS-1736): a pair of the
    # mode with none states no level, the other mode's pairs read theirs.
    ctx = BatchContext(
        instrument={"class": "orbitrap", "assessed": True},
        no_window_modes=frozenset({"mode-pos"}),
    )
    result = level(anchor(mode="mode-pos"), record(), ctx)
    assert result.level is None
    assert "ionization mode" in result.evidence
    assert level(anchor(mode="mode-neg"), record(), ctx).level == scale.LEVEL_4B


def test_a_batch_veto_rejects_the_pair():
    vetoes = {"iso_veto": [{"check": "REQ", "record": "required_line"}]}
    result = level(anchor(vetoes=vetoes), record())
    assert result.level == scale.LEVEL_5B
    assert result.rejected_by == ("contradicted_required_line_absent",)


def test_a_label_veto_rejects_the_pair():
    vetoes = {"label_veto": [{"state": "excess", "record": "label_line"}]}
    result = level(anchor(vetoes=vetoes), record())
    assert result.rejected_by == ("contradicted_label_twin",)


def test_any_members_mass_z_past_six_rejects_the_pair():
    held = members() + members(1, sample_item_id="s-9", mass_z=-6.8)
    assert level(anchor(), record(), held=held).level == scale.LEVEL_5B


def test_evidence_under_the_bar_in_every_sample_caps_at_5a():
    result = level(anchor(), record(), held=members(evidence=0.79))
    assert result.level == scale.LEVEL_5A
    assert result.ceilings == ("low_confidence",)


def test_one_sample_at_the_bar_lifts_the_pair():
    held = members(evidence=0.79) + members(1, sample_item_id="s-9", evidence=0.80)
    assert level(anchor(), record(), held=held).level == scale.LEVEL_4B


def test_a_samples_best_member_answers_for_it():
    # Two members of one sample: the one with the more evidence stands.
    held = members(1, evidence=0.85) + members(1, evidence=0.3)
    assert level(anchor(), record(), held=held).level == scale.LEVEL_4B


def test_a_lowconf_fact_stored_at_another_bar_is_not_read():
    # A record made at 0.45 has a pair at 0.6 lifted: the level asks the
    # members' evidence again, against this build's bar.
    at_045 = {"under": 0.45, "every_sample_under": False, "lifted_by": ["s-0"]}
    held = members(evidence=0.6)
    assert level(anchor(), record(lowconf=at_045), held=held).level == scale.LEVEL_5A
    at_090 = {"under": 0.90, "every_sample_under": True, "lifted_by": []}
    held = members(evidence=0.85)
    assert level(anchor(), record(lowconf=at_090), held=held).level == scale.LEVEL_4B


def fluorinated(formula, *facts_by_sample) -> tuple[SimpleNamespace, dict, list]:
    """A deprotonated fluorine neutral's batch peak, its members' rows with
    these facts, and the record the batch pools of them."""
    ion = _ion_of(counts_of(formula), parse_ionization("[M-H]-"))[0]
    peak = anchor(formula=formula, ion=ion, mechanism="m-h")
    held = [
        member
        for k, found in enumerate(facts_by_sample)
        for member in members(1, sample_item_id=f"s-{k}", ion_formula=ion, facts=found)
    ]
    rec = record(
        channel="[M-H]-", readings=[reading_entry(formula, "[M-H]-", committed=True)]
    )
    pooled = fact_records([peak], {peak.batch_peak_id: held})[peak.batch_peak_id]
    rec["pair_facts"].update(pooled["pair_facts"])
    return peak, rec, held


def fluorine_facts(*, unconfirmed=True, lifts=False, full=False, refuted=None) -> dict:
    return {
        "fluorine": {"f": 4, "confirmed_by": [], "unconfirmed": unconfirmed},
        "cf2_ladder": {
            "lifts": lifts,
            "full": full,
            "refuted_by": {"by": refuted} if refuted else None,
        },
    }


def fluorine_level(formula, *facts_by_sample):
    peak, rec, held = fluorinated(formula, *facts_by_sample)
    return level(peak, rec, held=held)


NO_LADDER = fluorine_facts()
PARTIAL = fluorine_facts(lifts=True)
FULL = fluorine_facts(lifts=True, full=True)
REFUTED = fluorine_facts(refuted="13c_line")


def test_unconfirmed_fluorine_in_a_sample_its_ladder_does_not_lift_caps_at_5a():
    assert fluorine_level("C6H8F4O2", FULL, FULL).level == scale.LEVEL_4B
    for other in (NO_LADDER, PARTIAL):
        result = fluorine_level("C6H8F4O2", FULL, other)
        assert result.level == scale.LEVEL_5A
        assert result.ceilings == ("fluorine_ladder_incomplete",)


def test_a_line_that_refutes_an_unconfirmed_counts_ladder_rejects_the_pair():
    result = fluorine_level("C6H8F4O2", FULL, REFUTED)
    assert result.level == scale.LEVEL_5B
    assert result.rejected_by == ("chemistry_rule",)
    # The sample whose ladder a line refutes is the one whose count is in
    # doubt: a line that confirms the count there leaves the ladder nothing to
    # say, and the other sample's count is unconfirmed.
    confirmed = fluorine_facts(unconfirmed=False, refuted="13c_line")
    assert fluorine_level("C6H8F4O2", NO_LADDER, confirmed).level == scale.LEVEL_5A


@pytest.mark.parametrize("found", [NO_LADDER, PARTIAL, FULL, REFUTED])
def test_a_perfluoro_acids_batch_peak_has_no_fluorine_ceiling(found):
    assert fluorine_level("C4HF7O2", found, found).level == scale.LEVEL_4B


def test_the_series_line_test_gives_the_elements_on_an_orbitrap():
    rec = record(
        series_lines={
            "read": True,
            "matched": {"neutral": ["C"], "adduct": [], "lines": ["13C"]},
            "c13": {"in_band": True, "resolved": False, "range": "9-11"},
        }
    )
    result = level(anchor(), rec)
    assert result.level == scale.LEVEL_4A
    assert result.fact_kind == f"ion: {scale.FACT_C13_OPEN}"


def test_without_the_series_the_vote_gives_no_carbon():
    rec = record(
        isotope_lines={
            "matched": {"neutral": ["C"], "adduct": [], "lines": ["13C"]},
            "excluded": [],
            "contradicted": False,
        },
        series_lines={"read": False, "why": "no_snr"},
    )
    assert level(anchor(), rec).level == scale.LEVEL_4B


def test_rule_cs_batch_reading_is_a_13c_fact():
    vetoes = {"carbon_count": {"fact": True, "carbon_range": "10", "n_used": 12}}
    result = level(anchor(vetoes=vetoes), record())
    assert result.level == scale.LEVEL_4A
    assert result.fact_kind == "ion: 13C"


def test_a_route_fact_is_a_split_fact():
    route = {
        "fact": True,
        "two_routes": True,
        "routes": [
            {
                "adduct": "[M+NO3]-",
                "partner_adduct": "[M-H]-",
                "r": 0.93,
                "n_spectra": 40,
                "bar": 0.8,
                "clears": True,
            }
        ],
        "exclusions": [],
    }
    result = level(anchor(route=route), record())
    assert result.level == scale.LEVEL_4A
    assert result.fact_kind == "split: route"


def test_a_competitor_the_pooled_tests_exclude_is_out():
    competitors = [
        {
            "ion": "C9H12NO8-",
            "sources": ["window"],
            "readings": [{"formula": "C9H12O5", "mechanism": "[M+NO3]-"}],
        }
    ]
    assert level(anchor(competitors=competitors), record()).level == scale.LEVEL_5A
    rec = record(
        isotope_lines={
            "matched": {"neutral": [], "adduct": [], "lines": []},
            "excluded": [{"ion": "C9H12NO8-", "b": [{"line": "13C"}]}],
            "contradicted": False,
        }
    )
    assert level(anchor(competitors=competitors), rec).level == scale.LEVEL_4B


def test_a_tof_reading_off_its_window_caps_at_5a():
    ctx = BatchContext(instrument={"class": "tof", "assessed": True})
    result = level(anchor(tof={"tof_off_window": True}), record(), ctx)
    assert result.level == scale.LEVEL_5A
    assert result.ceilings == ("off_axis_window",)


def test_a_tof_test_set_record_of_another_reading_is_not_read():
    ctx = BatchContext(instrument={"class": "tof", "assessed": True})
    peak = anchor(tof={"tof_off_window": True})
    peak.provenance["tof_test_set"]["formula"] = "C9H14O4"
    assert level(peak, record(), ctx).level == scale.LEVEL_4B


def test_a_tof_acid_cluster_reads_the_ion_formula_only():
    ctx = BatchContext(instrument={"class": "tof", "assessed": True})
    result = level(anchor(tof={"acid_cluster": True}), record(), ctx)
    assert result.level == scale.LEVEL_4C
    assert result.ion_only_why.startswith("acid cluster")


# --- the split, in the ionization mode's level space ----------------------------------

#: A mode's level space as the pass's window step records it
#: (``level_competitors.batch_level_spaces``): a chamber nitrate batch's, no
#: family open.
SPACE = {
    "ionization_mode_id": "mode-neg",
    "base": "C0-40 H0-60 N0-3 O0-25 S0-2",
    "context": "chamber",
    "open": [],
    "shadow": [],
    "nox_skeleton": False,
    "positive": False,
    "curated_formulas": [],
}


def ctx_of(instrument="orbitrap", **space) -> BatchContext:
    """A batch's context with its one mode's level space."""
    return batch_context(
        {"class": instrument, "assessed": True}, (), {}, [{**SPACE, **space}]
    )


def test_a_batch_peaks_split_is_judged_in_its_own_modes_space():
    # X as its bromide cluster, and X + HBr deprotonated, which the search
    # grid refused: the mode's level space holds its reagent's bromine.
    rec = record(
        "[M+Br]-",
        [
            reading_entry("C10H16O4", "[M+Br]-", committed=True),
            reading_entry(
                "C10H17BrO4", "[M-H]-", plausible=False, fails="element_space"
            ),
        ],
    )
    bromine = {"open": ["Br"], "shadow": ["Br"]}
    result = level(anchor(), rec, ctx_of(**bromine))
    assert result.level == scale.LEVEL_4C
    assert "C10H17BrO4 [M-H]-" in result.ion_only_why
    # Another mode's space is not its own.
    other = ctx_of(ionization_mode_id="mode-pos", **bromine)
    assert level(anchor(), rec, other).level == scale.LEVEL_4B
    assert level(anchor(), rec, ctx_of()).level == scale.LEVEL_4B


def test_a_batch_neutral_outside_its_windows_leaves_its_split_open():
    rec = record(readings=[reading_entry("C8H6O4", "[M+NO3]-", committed=True)])
    result = level(anchor(formula="C8H6O4", ion="C8H6NO7-"), rec, ctx_of())
    assert result.level == scale.LEVEL_4C
    assert "outside the context's H/C, DBE/C" in result.ion_only_why


@pytest.mark.parametrize(
    "formula, listed, searched, evidence, ceilings",
    [
        ("HO2", ["HO2"], False, 0.97, ()),
        ("HO2", ["HO2"], False, 0.65, ("low_confidence",)),
        # One the formula search chose in every sample: 5a at most (MAS-1987),
        # unless a list of a sample's names it, or one sample's row is no
        # search's.
        ("C10H17O5", [], True, 0.97, ("searched_radical",)),
        ("C10H17O5", [], True, 0.65, ("low_confidence", "searched_radical")),
        ("C10H17O5", ["C10H17O5"], True, 0.97, ()),
        ("C10H17O5", [], None, 0.97, ()),
    ],
)
def test_a_radical_batch_peak_reads_4c_and_5a_under_a_ceiling(
    formula, listed, searched, evidence, ceilings
):
    # A radical's bromide cluster: the pass's own competitors and its split
    # over the batch's grid.
    bromide = profiles.BR
    air = profiles.get_chemistry_context("ambient-air")
    resolved = SimpleNamespace(
        profile=bromide,
        context=air,
        element_ranges=profiles.resolve_element_ranges(bromide, air),
        nox_skeleton=False,
    )
    ion, mz = _ion_of(counts_of(formula), parse_ionization("[M+Br]-"))
    one = {
        "role": "M0",
        "assigned_formula": formula,
        "ion_formula": ion,
        "ionization_mechanism_id": "m-br",
        "sample_peak_id": "p1",
        "sample_peak_mz": mz,
        "provenance": {"peak_facts": {}},
    }
    window = {"mu_ppm": 0.0, "sigma_ppm": 0.3}
    by_id = {"m-br": "[M+Br]-"}
    sample = level_competitors.record_level_space(
        [one],
        notation_by_id=by_id,
        resolved=resolved,
        window=window,
        listed_formulas=listed,
    )
    record_splits([one], notation_by_id=by_id, resolved=resolved)
    space = level_competitors.batch_level_space({"s-0": sample, "s-1": sample})
    peak = anchor(formula=formula, ion=ion, mechanism="m-br")
    asked = {
        "batch_peak_id": "bp-1",
        "formula": formula,
        "ion_formula": ion,
        "channel": "[M+Br]-",
        "pooled_mz": mz,
        "member_mz": {},
    }
    fact = level_competitors.batch_peak_competitors(
        [asked], {"run_window": window, "windows": {}}, space
    )["bp-1"]
    peak.provenance["calibrated_window"]["competitors"] = fact
    assert fact["space"] == "level" and "widened" not in fact
    held = members(
        ion_formula=ion,
        split=one["provenance"]["peak_facts"]["split"],
        evidence=evidence,
        named=formula == "HO2",
        searched=searched is not False,
    )
    if searched is None:
        held[0] = replace(held[0], searched=False)
    rec = fact_records([peak], {"bp-1": held})["bp-1"]
    ctx = batch_context(
        {"class": "orbitrap", "assessed": True},
        (),
        {"bp-1": rec},
        [{**space, "ionization_mode_id": "mode-neg"}],
    )
    result = level(peak, rec, ctx, held)
    assert result.level == (scale.LEVEL_5A if ceilings else scale.LEVEL_4C)
    assert result.ceilings == ceilings
    if not ceilings:
        assert "committed neutral not plausible (odd_electron)" in result.ion_only_why


NITRATE = {"formula": "C10H17NO7", "ion": "C10H17N2O10-"}


def test_a_tofs_split_holds_its_hno3_twins():
    # C10H16O4 clustered with HNO3 and nitrate is C10H17NO7's nitrate
    # cluster: the TOF test set lists it, and the split reads it.
    own = reading_entry("C10H17NO7", "[M+NO3]-", committed=True)
    twins = {
        "channels": ["[M+HNO3+NO3]-"],
        "readings": [reading_entry("C10H16O4", "[M+HNO3+NO3]-")],
    }
    ctx = ctx_of("tof")
    result = level(anchor(**NITRATE, tof={"twins": twins}), record(readings=[own]), ctx)
    assert result.level == scale.LEVEL_4C
    assert "C10H16O4 [M+HNO3+NO3]-" in result.ion_only_why
    alone = level(anchor(**NITRATE, tof={}), record(readings=[own]), ctx)
    assert alone.level == scale.LEVEL_4B


def test_a_tof_keeps_x_plus_hno3_though_its_space_refuses_it():
    # Four nitrogens, past the grid's three: no reading on an Orbitrap, and
    # on a TOF the isobar of the cluster all the same.
    rec = record(
        readings=[
            reading_entry("C10H15N3O4", "[M+NO3]-", committed=True),
            reading_entry(
                "C10H16N4O7", "[M-H]-", plausible=False, fails="element_space"
            ),
        ]
    )
    peak = anchor(formula="C10H15N3O4", ion="C10H15N4O7-")
    result = level(peak, rec, ctx_of("tof"))
    assert result.level == scale.LEVEL_4C
    assert "X+reagent isobar admitted over the space" in result.ion_only_why
    assert level(peak, rec, ctx_of()).level == scale.LEVEL_4B


CHLORO = ("C10H15ClO4", "C10H16ClO4+")


def chloro(lines=(), matched=(), profile="UR", formula=CHLORO[0], **changes) -> dict:
    """A chlorinated neutral protonated on a uronium batch whose space holds
    no chlorine, with its isotope lines over the batch's files."""
    rec = record(
        "[M+H]+",
        [
            reading_entry(
                formula,
                "[M+H]+",
                committed=True,
                plausible=False,
                fails="element_space",
            )
        ],
        isotope_lines={
            "nmin": 3,
            "lines": [{"label": k, "tested_at_gate": n} for k, n in lines],
            "matched": {
                "neutral": ["Cl"] if matched else [],
                "adduct": [],
                "lines": list(matched),
            },
            "excluded": [],
            "contradicted": False,
        },
        **changes,
    )
    rec["split_facts"]["space"] = {"profile": profile}
    return rec


def test_a_batch_peaks_own_line_over_its_files_opens_its_halogen():
    peak = anchor(formula=CHLORO[0], ion=CHLORO[1])
    opened = level(peak, chloro([("37Cl", 5)], ["37Cl"]), ctx_of(context="uronium"))
    assert opened.level == scale.LEVEL_4A
    assert opened.split.how == (
        "only decomposition [element opened by its own line: Cl1 (own 37Cl line "
        "in band)]"
    )


def test_a_line_out_of_band_or_untested_keeps_the_halogen_shut():
    peak = anchor(formula=CHLORO[0], ion=CHLORO[1])
    ctx = ctx_of(context="uronium")
    # Enough files could show the line and it does not match.
    out = level(peak, chloro([("37Cl", 3)]), ctx)
    assert out.level == scale.LEVEL_4C
    assert "[own line: Cl: own 37Cl line not in band]" in out.ion_only_why
    # Two files could, of the three a pooled pair needs.
    few = level(peak, chloro([("37Cl", 2)]), ctx)
    assert "[own line: Cl: own 37Cl line not testable]" in few.ion_only_why


def test_a_batchs_own_line_is_the_series_where_it_was_read():
    # The series line test replaces the vote's matched lines (§5.3).
    def read(*lines, done=True):
        matched = {"neutral": ["Cl"] * bool(lines), "adduct": [], "lines": [*lines]}
        return {"read": done, "matched": matched}

    def of_lines(vote, series):
        peak = anchor(formula=CHLORO[0], ion=CHLORO[1])
        rec = chloro([("37Cl", 5)], vote, series_lines=series)
        return level(peak, rec, ctx_of(context="uronium"))

    shut = of_lines(["37Cl"], read())
    assert shut.level == scale.LEVEL_4C
    assert "[own line: Cl: own 37Cl line not in band]" in shut.ion_only_why
    assert of_lines([], read("37Cl")).level == scale.LEVEL_4A
    # A series nobody read says nothing of the lines.
    assert of_lines(["37Cl"], read(done=False)).level == scale.LEVEL_4A


def test_no_own_line_is_asked_off_a_urea_or_charge_transfer_orbitrap():
    peak = anchor(formula=CHLORO[0], ion=CHLORO[1])
    seen = [("37Cl", 5)], ["37Cl"]
    nitrate = level(peak, chloro(*seen, profile="NO3"), ctx_of(context="uronium"))
    assert nitrate.level == scale.LEVEL_4C and "own line" not in nitrate.ion_only_why
    on_tof = level(peak, chloro(*seen), ctx_of("tof", context="uronium"))
    assert on_tof.level == scale.LEVEL_4C and "own line" not in on_tof.ion_only_why


def test_a_batchs_listed_y_is_protected_only_where_the_grid_cannot_make_it():
    # A list names C6H10O3, read on [M+NH4]+ on a uronium batch: the grid's own
    # reading of it is open, and one the grid refuses is the list's alone.
    def nh4(**judged):
        rec = record(
            "[M+NH4]+",
            [reading_entry("C6H10O3", "[M+NH4]+", committed=True, **judged)],
        )
        rec["split_facts"]["space"] = {"profile": "UR"}
        rec["amine_facts"] = {
            "readings": [
                {
                    "formula": "C6H10O3",
                    "class": "multifunctional",
                    "amine": {"formula": "C6H13NO3", "possible": True},
                    "protected": [{"by": "reference_list", "mechanism": "[M+H]+"}],
                }
            ]
        }
        peak = anchor(formula="C6H10O3", ion="C6H14NO3+")
        listed = ctx_of(context="uronium", curated_formulas=["C6H10O3"])
        return level(peak, rec, listed)

    assert nh4().level == scale.LEVEL_4C
    assert nh4(plausible=False, fails="element_space").level == scale.LEVEL_4B


def test_an_ammonium_reading_that_follows_a_steady_parent_leaves_the_split_open():
    # C10H16O's urea cluster is C11H17NO2's ammonium adduct too, and no row
    # commits C11H17NO2 under a uronium parent. Its protonated ion's trace may
    # be steady: the ammonium reading that follows it stands beside ours.
    steady = [10, 11, 9, 12, 10, 8, 11, 9, 10, 12, 9, 11, 8, 10]

    def urea_cluster(parent):
        rec = record(
            "[M+CH4N2O+H]+",
            [
                reading_entry("C10H16O", "[M+CH4N2O+H]+", committed=True),
                reading_entry("C11H17NO2", "[M+NH4]+"),
            ],
        )
        rec["split_facts"]["space"] = {"profile": "UR"}
        rec["amine_facts"] = {
            "readings": [
                {
                    "formula": "C11H17NO2",
                    "class": "multifunctional",
                    "carbon": 11,
                    "oxygen": 2,
                    "amine": {"formula": "C11H20N2O2", "possible": True},
                    "tracking": amine_gate.tracking(
                        dict(enumerate(steady)), {amine_gate.PROTONATED: parent}
                    ),
                }
            ]
        }
        peak = anchor(formula="C10H16O", ion="C11H21N2O2+")
        return level(peak, rec, ctx_of(context="uronium"))

    assert urea_cluster(dict(enumerate(steady))).level == scale.LEVEL_4C
    assert urea_cluster(None).level == scale.LEVEL_4B


# --- the series exclusion ------------------------------------------------------------


def chains(members_, tests, unit="CH2") -> dict:
    return {"chains": [{"unit": unit, "members": members_}], "competitors": tests}


def member(k, pair_id, *, anchor_by="two_routes", two_routes=True):
    return {
        "k": k,
        "pair_id": pair_id,
        "two_routes": two_routes,
        "spacing_ok": True,
        "anchor_by": anchor_by,
    }


TESTED = {
    "ion": "C9H12NO8-",
    "tested": True,
    "unit": "CH2",
    "committed_at": {"CH2": []},
}
NAMES = {"C9H12NO8-": "C9H12O5 [M+NO3]-"}


def test_a_competitor_whose_shift_no_anchor_commits_is_out():
    record_ = chains([member(1, "a"), member(2, "b")], [TESTED])
    out = series_out(
        record_, NAMES, frozenset({"a", "b"}), frozenset({"a", "b"}), frozenset()
    )
    assert out == {"C9H12O5 [M+NO3]-"}


def test_a_competitor_an_anchor_commits_the_shift_of_stays():
    held = {**TESTED, "committed_at": {"CH2": [{"k": 1, "ion": "C10H14NO8-"}]}}
    record_ = chains([member(1, "a"), member(2, "b")], [held])
    out = series_out(
        record_,
        NAMES,
        frozenset({"a", "b"}),
        frozenset({"a", "b"}),
        frozenset({"C10H14NO8-"}),
    )
    assert out == set()


def test_a_shift_committed_only_by_a_rejected_pair_does_not_hold():
    held = {**TESTED, "committed_at": {"CH2": [{"k": 1, "ion": "C10H14NO8-"}]}}
    record_ = chains([member(1, "a"), member(2, "b")], [held])
    out = series_out(
        record_, NAMES, frozenset({"a", "b"}), frozenset({"a", "b"}), frozenset()
    )
    assert out == {"C9H12O5 [M+NO3]-"}


def test_a_member_the_pass_reads_at_5a_anchors_nothing():
    record_ = chains([member(1, "a"), member(2, "b")], [TESTED])
    out = series_out(
        record_, NAMES, frozenset({"a"}), frozenset({"a", "b"}), frozenset()
    )
    assert out == set()


def test_a_chain_does_not_run_over_a_rejected_member():
    record_ = chains([member(1, "a"), member(2, "b"), member(3, "c")], [TESTED])
    out = series_out(
        record_, NAMES, frozenset({"a", "b", "c"}), frozenset({"b", "c"}), frozenset()
    )
    assert out == set()
    out = series_out(
        record_, NAMES, frozenset({"a", "b", "c"}), frozenset({"a", "b"}), frozenset()
    )
    assert out == {"C9H12O5 [M+NO3]-"}


def test_an_untested_competitor_is_never_put_out():
    untested = {"ion": "13C line of C9H13O4-", "tested": False, "why": "isotope_line"}
    record_ = chains([member(1, "a"), member(2, "b")], [untested])
    assert (
        series_out(
            record_,
            {"13C line of C9H13O4-": "x"},
            frozenset({"a", "b"}),
            frozenset({"a", "b"}),
            frozenset(),
        )
        == set()
    )


# --- the source: the fixed point and the partner overlay --------------------------------


COMPETITOR = {
    "ion": "C9H12NO8-",
    "sources": ["window"],
    "readings": [{"formula": "C9H12O5", "mechanism": "[M+NO3]-"}],
}


def seen_through(partner_id, **changes) -> dict:
    """A route record: the reading seen through a second of the reagent's own
    routes, the batch peak ``partner_id``."""
    route = {"partner_id": partner_id, "two_routes": True, **changes}
    return {"fact": False, "two_routes": True, "routes": [route], "exclusions": []}


def own_split(formula, channel="[M+NO3]-", **pooled) -> dict:
    """A record whose split is its committed reading alone."""
    return record(channel, [reading_entry(formula, channel, committed=True)], **pooled)


def a_series(tests=(TESTED,), extra=()):
    """A batch peak with one competitor, and the two others of its CH2 chain,
    each seen as its nitrate cluster and deprotonated: the anchors that put
    the competitor out."""
    anchors = [
        anchor(
            "bp-x",
            competitors=[COMPETITOR],
            chains=chains([member(1, "bp-a"), member(2, "bp-b")], list(tests)),
        )
    ]
    records = {"bp-x": record()}
    for key, formula, ion, deprotonated in (
        ("bp-a", "C11H18O4", "C11H18NO7-", "C11H17O4-"),
        ("bp-b", "C12H20O4", "C12H20NO7-", "C12H19O4-"),
    ):
        other = f"{key}-h"
        anchors += [
            anchor(key, formula=formula, ion=ion, route=seen_through(other)),
            anchor(other, formula=formula, ion=deprotonated, mechanism="m-h"),
        ]
        records[key] = own_split(formula)
        records[other] = own_split(formula, "[M-H]-")
    anchors += extra
    held = {peak.batch_peak_id: members() for peak in anchors}
    return anchors, held, records


def of(anchors, peak_id):
    return next(peak for peak in anchors if peak.batch_peak_id == peak_id)


def test_the_series_exclusion_anchors_read_the_pass_to_a_fixed_point():
    anchors, held, records = a_series()
    summary = read_levels(anchors, held, records, ORBITRAP)
    assert records["bp-x"]["level"] == scale.LEVEL_4B
    assert summary["series_anchors"] == 2
    # Without the anchors' route tag the competitor stands.
    anchors, held, records = a_series()
    for key in ("bp-a", "bp-b"):
        of(anchors, key).provenance["route_fact"].update(
            seen_through(f"{key}-h", two_routes=False)
        )
    read_levels(anchors, held, records, ORBITRAP)
    assert records["bp-x"]["level"] == scale.LEVEL_5A


def test_a_partner_the_pass_does_not_hold_makes_no_route():
    # The other route's ion refuted by its mass (5b), held under a ceiling,
    # or not levelled at all: one anchor short, the competitor stands.
    for changes in ({"mass_z": 7.0}, {"evidence": 0.5}):
        anchors, held, records = a_series()
        held["bp-a-h"] = members(**changes)
        read_levels(anchors, held, records, ORBITRAP)
        assert records["bp-x"]["level"] == scale.LEVEL_5A, changes
    anchors, held, records = a_series()
    del records["bp-a-h"]
    read_levels(anchors, held, records, ORBITRAP)
    assert records["bp-x"]["level"] == scale.LEVEL_5A
    # A partner at 5a by a competitor of its own is a seen ion all the same.
    anchors, held, records = a_series()
    window = of(anchors, "bp-a-h").provenance["calibrated_window"]
    window["competitors"]["competitors"] = [COMPETITOR]
    read_levels(anchors, held, records, ORBITRAP)
    assert records["bp-a-h"]["level"] == scale.LEVEL_5A
    assert records["bp-x"]["level"] == scale.LEVEL_4B


def test_a_formate_alias_takes_the_fact_and_leaves_the_anchor():
    anchors, held, records = a_series()
    for key in ("bp-a", "bp-b"):
        route = of(anchors, key).provenance["route_fact"]
        route["exclusions"] = [{"kind": "formate_alias"}]
    read_levels(anchors, held, records, ORBITRAP)
    assert records["bp-x"]["level"] == scale.LEVEL_4B
    assert records["bp-a"]["fact_kind"] == ""


def test_a_chain_stops_at_a_member_under_a_ceiling():
    # The anchors sit at k 2 and 3, past a member no sample grades Good.
    def three():
        anchors, held, records = a_series()
        near = anchor("bp-n", formula="C13H22O4", ion="C13H22NO7-")
        target = of(anchors, "bp-x")
        target.provenance["calibrated_window"]["series_chains"] = chains(
            [
                member(1, "bp-n", anchor_by=None, two_routes=False),
                member(2, "bp-a"),
                member(3, "bp-b"),
            ],
            [TESTED],
        )
        records["bp-n"] = own_split("C13H22O4")
        held["bp-n"] = members()
        return [*anchors, near], held, records

    anchors, held, records = three()
    read_levels(anchors, held, records, ORBITRAP)
    assert records["bp-x"]["level"] == scale.LEVEL_4B
    anchors, held, records = three()
    held["bp-n"] = members(evidence=0.5)
    read_levels(anchors, held, records, ORBITRAP)
    assert records["bp-n"]["ceilings"] == ["low_confidence"]
    assert records["bp-x"]["level"] == scale.LEVEL_5A


def test_a_shift_committed_under_a_ceiling_does_not_hold():
    # The competitor's own next homologue is committed at the anchor's step:
    # it holds where the pair that commits it stands, not under a ceiling.
    shifted = {**TESTED, "committed_at": {"CH2": [{"k": 1, "ion": "C10H14NO8-"}]}}
    homologue = anchor("bp-s", formula="C10H14O5", ion="C10H14NO8-")
    anchors, held, records = a_series((shifted,), [homologue])
    records["bp-s"] = own_split("C10H14O5")
    read_levels(anchors, held, records, ORBITRAP)
    assert records["bp-x"]["level"] == scale.LEVEL_5A
    anchors, held, records = a_series((shifted,), [homologue])
    records["bp-s"] = own_split("C10H14O5")
    held["bp-s"] = members(evidence=0.5)
    read_levels(anchors, held, records, ORBITRAP)
    assert records["bp-x"]["level"] == scale.LEVEL_4B


def test_a_tie_of_anchors_goes_to_the_ch2_chain():
    # Two chains of three members and two anchors each. The CF2 chain's third
    # member is seen through two routes and is no anchor: it ranks nothing.
    held_on_ch2 = {
        **TESTED,
        "committed_at": {"CH2": [{"k": 1, "ion": "C10H14NO8-"}], "CF2": []},
    }
    tied = {
        "chains": [
            {
                "unit": "CF2",
                "members": [
                    member(1, "a"),
                    member(2, "b"),
                    member(3, "c", anchor_by=None),
                ],
            },
            {
                "unit": "CH2",
                "members": [
                    member(1, "a"),
                    member(2, "b"),
                    member(3, "d", anchor_by=None, two_routes=False),
                ],
            },
        ],
        "competitors": [held_on_ch2],
    }
    every = frozenset({"a", "b", "c", "d"})
    out = series_out(
        tied, NAMES, frozenset({"a", "b"}), every, frozenset({"C10H14NO8-"})
    )
    assert out == set()
    # As an anchor at no clean spacing it counts, and the CF2 chain is best.
    out = series_out(
        tied, NAMES, frozenset({"a", "b", "c"}), every, frozenset({"C10H14NO8-"})
    )
    assert out == {"C9H12O5 [M+NO3]-"}


def test_a_pair_its_own_space_does_not_hold_anchors_nothing():
    # The anchors' neutral outside the context's windows.
    def wide(space):
        anchors, held, records = a_series()
        target = of(anchors, "bp-x")
        target.provenance["calibrated_window"]["series_chains"] = chains(
            [member(1, "bp-w"), member(2, "bp-b")], [TESTED]
        )
        anchors += [
            anchor(
                "bp-w",
                formula="C8H6O4",
                ion="C8H6NO7-",
                route=seen_through("bp-w-h"),
            ),
            anchor("bp-w-h", formula="C8H6O4", ion="C8H5O4-", mechanism="m-h"),
        ]
        records["bp-w"] = own_split("C8H6O4")
        records["bp-w-h"] = own_split("C8H6O4", "[M-H]-")
        held |= {"bp-w": members(), "bp-w-h": members()}
        read_levels(anchors, held, records, space)
        return records

    records = wide(ctx_of())
    assert records["bp-w"]["level"] == scale.LEVEL_4C
    assert records["bp-x"]["level"] == scale.LEVEL_5A
    listed = wide(ctx_of(curated_formulas=["C8H6O4"]))
    assert listed["bp-w"]["level"] == scale.LEVEL_4B
    assert listed["bp-x"]["level"] == scale.LEVEL_4B


def test_a_pair_with_no_plausible_neutral_or_no_split_anchors_nothing():
    for split in (
        {
            "readings": [
                reading_entry(
                    "C11H18O4",
                    "[M+NO3]-",
                    committed=True,
                    plausible=False,
                    fails="senior_cap",
                )
            ]
        },
        {},
    ):
        anchors, held, records = a_series()
        records["bp-a"]["split_facts"] = split
        read_levels(anchors, held, records, ORBITRAP)
        assert records["bp-a"]["level"] == scale.LEVEL_4C
        assert records["bp-x"]["level"] == scale.LEVEL_5A, split


def chlorinated_homologues(urea=None, **space) -> dict:
    """The records of a batch peak with one competitor whose CH2 chain holds
    two chlorinated homologues, each seen protonated and as its urea cluster.
    Their 37Cl lines open chlorine for each alone. ``urea``: the homologues
    are read on the cluster, against its covalent X + urea reading."""
    target = anchor(
        "bp-x",
        competitors=[COMPETITOR],
        chains=chains([member(1, "bp-a"), member(2, "bp-b")], [TESTED]),
    )
    anchors, records = [target], {"bp-x": own_split("C10H16O4")}
    for key, formula, covalent in (
        ("bp-a", "C11H17ClO4", "C12H21ClN2O5"),
        ("bp-b", "C12H19ClO4", "C13H23ClN2O5"),
    ):
        other = f"{key}-u"
        anchors += [
            anchor(key, formula=formula, ion=key, route=seen_through(other)),
            anchor(other, formula=formula, ion=other, mechanism="m-u"),
        ]
        records[key] = chloro([("37Cl", 5)], ["37Cl"], formula=formula)
        records[other] = own_split(formula, "[M+CH4N2O+H]+")
        if urea:
            shut = {"plausible": False, "fails": "element_space"}
            records[key]["split_facts"].update(
                channel=urea,
                readings=[
                    reading_entry(formula, urea, committed=True, **shut),
                    reading_entry(covalent, "[M+H]+", **shut),
                ],
            )
            records[other] = own_split(formula, "[M+H]+")
    held = {peak.batch_peak_id: members() for peak in anchors}
    read_levels(anchors, held, records, ctx_of(context="uronium", **space))
    return records


def test_a_pair_its_own_line_opened_anchors_nothing():
    # A 4a of its own, and no anchor of another reading's series.
    records = chlorinated_homologues()
    assert records["bp-a"]["level"] == scale.LEVEL_4A
    assert "opened by its own line" in records["bp-a"]["split"]["how"]
    assert records["bp-x"]["level"] == scale.LEVEL_5A
    # Nor with its split open: its space holds no chlorine without its line.
    clusters = chlorinated_homologues(urea="[M+CH4N2O+H]+")
    assert clusters["bp-a"]["level"] == scale.LEVEL_4C
    assert "opened by its own line" in clusters["bp-a"]["split"]["how"]
    assert clusters["bp-x"]["level"] == scale.LEVEL_5A
    # Listed, both are in the space as they are, and anchor it.
    listed = chlorinated_homologues(curated_formulas=["C11H17ClO4", "C12H19ClO4"])
    assert listed["bp-a"]["level"] == scale.LEVEL_4A
    assert listed["bp-x"]["level"] == scale.LEVEL_4B


# --- the name hold of a CH2 series (§7.0) ----------------------------------------------


NAMED = {"evaluable": True, "n": 1, "lift": True, "name": "pinonic acid"}


def a_named_series(unit="CH2", options=FINAL_RUN, **rejected):
    """A batch peak one compound is named for, in a chain with three others."""
    chain = chains(
        [member(k, f"bp-{k}", two_routes=False, anchor_by=None) for k in (1, 2, 3)],
        [],
        unit,
    )
    target = anchor("bp-x", chains=chain)
    others = [
        anchor(f"bp-{k}", formula=f"C{10 + k}H{16 + 2 * k}O4", ion=f"ion-{k}")
        for k in (1, 2, 3)
    ]
    anchors = [target, *others]
    records = {
        peak.batch_peak_id: own_split(peak.consensus_formula) for peak in anchors
    }
    held = {peak.batch_peak_id: members() for peak in others}
    held["bp-x"] = members(facts={"name_universe": NAMED})
    held |= {f"bp-{k[1:]}": members(**changes) for k, changes in rejected.items()}
    read_levels(anchors, held, records, ORBITRAP, options=options)
    return records["bp-x"]


def test_one_named_compound_of_a_ch2_series_of_four_is_no_3c():
    held = a_named_series()
    assert held["level"] == scale.LEVEL_4B
    assert held["rule_3c_why"].startswith("CH2 series member (4 members")
    # A CF2 chain names no homologue, and the option takes the hold off.
    assert a_named_series("CF2")["level"] == scale.LEVEL_3C
    off = a_named_series(options=Options(series_name_hold=False))
    assert off["level"] == scale.LEVEL_3C


def test_a_member_the_pass_does_not_hold_is_none_of_the_series():
    # Refuted by its mass, or under a ceiling: three are left.
    assert a_named_series(k3={"mass_z": 7.0})["level"] == scale.LEVEL_3C
    assert a_named_series(k3={"evidence": 0.5})["level"] == scale.LEVEL_3C
    # And the chain does not run over it.
    assert a_named_series(k1={"mass_z": 7.0})["level"] == scale.LEVEL_3C


def test_the_record_carries_the_level_beside_the_members_own():
    peak = anchor()
    records = {"bp-1": record()}
    read_levels([peak], {"bp-1": members()}, records, ORBITRAP)
    saved = records["bp-1"]
    assert saved["level"] == scale.LEVEL_4B
    assert saved["members"] == {"4b": 3}
    assert saved["members_level"] == "4b"
    assert saved["fact_kind"] == "" and saved["ion_only_why"] == ""
    assert "pair_facts" in saved and "split_facts" in saved


# --- the urea cluster-partner rule, over the pass -----------------------------------


def a_urea_cluster(*, two_routes=True, by_a_series=False, ions=9):
    """A uronium batch: C5H8O3 protonated and as its urea cluster, the two
    co-varying, beside ``ions`` more that set the common trend. With
    ``by_a_series``, the protonated ion's one competitor went out by its CH2
    chain's two anchors."""

    def route(adduct, partner, partner_id):
        return seen_through(
            partner_id,
            adduct=adduct,
            partner_adduct=partner,
            r=0.95,
            n_spectra=40,
            bar=0.7,
            clears=True,
            two_routes=two_routes,
        )

    anchors = [
        anchor(
            "bp-u",
            formula="C5H8O3",
            ion="C6H13N2O4+",
            mechanism="m-u",
            route=route("[M+CH4N2O+H]+", "[M+H]+", "bp-mh"),
        ),
        anchor(
            "bp-mh",
            formula="C5H8O3",
            ion="C5H9O3+",
            mechanism="m-mh",
            route=route("[M+H]+", "[M+CH4N2O+H]+", "bp-u"),
            competitors=[COMPETITOR] if by_a_series else None,
            chains=chains([member(1, "bp-a"), member(2, "bp-b")], [TESTED])
            if by_a_series
            else None,
        ),
    ]
    records = {
        "bp-u": record(
            "[M+CH4N2O+H]+",
            [
                reading_entry("C5H8O3", "[M+CH4N2O+H]+", committed=True),
                reading_entry("C6H12N2O4", "[M+H]+"),
            ],
        ),
        "bp-mh": own_split("C5H8O3", "[M+H]+"),
    }
    for key, carbons in (("bp-a", 6), ("bp-b", 7)):
        formula = f"C{carbons}H{2 * carbons - 2}O3"
        for peak_id, channel, mechanism, other in (
            (key, "[M+H]+", "m-mh", f"{key}-u"),
            (f"{key}-u", "[M+CH4N2O+H]+", "m-u", key),
        ):
            anchors.append(
                anchor(
                    peak_id,
                    formula=formula,
                    ion=f"{formula}-{channel}",
                    mechanism=mechanism,
                    route=seen_through(other),
                )
            )
            records[peak_id] = own_split(formula, channel)
    for n in range(ions - 4):
        formula = f"C{n + 8}H10O4"
        anchors.append(
            anchor(f"bp-{n}", formula=formula, ion=f"{formula}+", mechanism="m-mh")
        )
        records[f"bp-{n}"] = own_split(formula, "[M+H]+")
    for found in records.values():
        found["split_facts"]["space"] = {"profile": "UR"}
    return anchors, records


def read_urea_cluster(anchors, records) -> tuple[str, dict]:
    held = {peak.batch_peak_id: members() for peak in anchors}
    ctx = batch_context({"class": "orbitrap", "assessed": True}, (), records)
    summary = read_levels(anchors, held, records, ctx)
    assert records["bp-mh"]["level"] in (scale.LEVEL_4A, scale.LEVEL_4B)
    return records["bp-u"]["level"], summary


def test_a_urea_cluster_its_protonated_partner_settles_reads_4b():
    level_of_it, summary = read_urea_cluster(*a_urea_cluster())
    assert level_of_it == scale.LEVEL_4B
    assert summary["settled_by_cluster_partner"] == 1


def test_a_common_trend_over_few_ions_settles_no_urea_cluster():
    # Two routes of the pair and the chain's four make six, and ten are asked.
    assert read_urea_cluster(*a_urea_cluster(ions=7))[0] == scale.LEVEL_4C
    assert read_urea_cluster(*a_urea_cluster(ions=8))[0] == scale.LEVEL_4B


def test_a_partner_read_at_4b_by_a_series_the_pair_anchors_settles_nothing():
    assert read_urea_cluster(*a_urea_cluster(by_a_series=True))[0] == scale.LEVEL_4C
    # The pair is no anchor of its own: others put the competitor out.
    alone = a_urea_cluster(by_a_series=True, two_routes=False)
    assert read_urea_cluster(*alone)[0] == scale.LEVEL_4B


@pytest.mark.parametrize(
    ("lines", "settled"),
    [
        ({"lines": [{"label": "13C", "tested_at_gate": 3}]}, False),
        ({"lines": [{"label": "13C", "tested_at_gate": 2}]}, True),
        (
            {
                "lines": [{"label": "13C", "tested_at_gate": 3}],
                "matched": {"neutral": [], "lines": ["13C"]},
            },
            True,
        ),
    ],
)
def test_a_urea_cluster_missing_a_line_its_files_could_show_is_not_settled(
    lines, settled
):
    anchors, records = a_urea_cluster()
    records["bp-u"]["pair_facts"]["isotope_lines"].update(lines)
    found, _ = read_urea_cluster(anchors, records)
    assert found == (scale.LEVEL_4B if settled else scale.LEVEL_4C)


def test_a_urea_clusters_lines_in_band_are_the_series_where_it_was_read():
    anchors, records = a_urea_cluster()
    records["bp-u"]["pair_facts"]["isotope_lines"].update(
        lines=[{"label": "13C", "tested_at_gate": 3}],
        matched={"neutral": [], "lines": ["13C"]},
    )
    records["bp-u"]["pair_facts"]["series_lines"] = {
        "read": True,
        "matched": {"neutral": [], "lines": []},
    }
    assert read_urea_cluster(anchors, records)[0] == scale.LEVEL_4C


# --- what the ledger and the export serve -------------------------------------------


def test_the_served_record_and_columns_stand_while_the_consensus_names_them():
    peak = anchor()
    records = {"bp-1": record()}
    read_levels([peak], {"bp-1": members()}, records, ORBITRAP)
    peak.provenance["identification_level"] = records["bp-1"]
    assert batch_level_record_of(peak)["level"] == scale.LEVEL_4B
    assert standing_batch_level_record(peak)["level"] == scale.LEVEL_4B
    columns = level_columns(standing_batch_level_record(peak))
    assert columns["level"] == scale.LEVEL_4B
    assert "pair_facts" not in columns["identification_level"]
    fields = batch_level_fields(peak)
    assert fields["batch_level"] == scale.LEVEL_4B
    assert fields["batch_fact_kind"] is None
    moved = copy.copy(peak)
    moved.consensus_formula = "C9H14O4"
    assert standing_batch_level_record(moved) is None


def test_a_samples_row_shows_the_batch_level_where_it_differs():
    peak = anchor()
    records = {"bp-1": record()}
    read_levels([peak], {"bp-1": members()}, records, ORBITRAP)
    peak.provenance["identification_level"] = records["bp-1"]
    row = {"role": "M0", "assigned_formula": "C10H16O4", "level": "5a"}
    shown = row_batch_level(row, peak)
    assert shown["level"] == scale.LEVEL_4B and shown["borrowed"] is True
    assert row_batch_level({**row, "level": "4b"}, peak) is None
    assert row_batch_level({**row, "assigned_formula": "C9H14O4"}, peak) is None


def test_the_outcome_names_the_counts():
    outcome = levels_outcome({"anchors_read": 2, "levels": {"4b": 2}}, "sb-1")
    assert outcome["message"].startswith(
        "Read the identification level of 2 batch peaks"
    )
    assert "2 at 4b" in outcome["message"]
