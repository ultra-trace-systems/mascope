"""Fluorine, its CF2 ladder and the lowconf pair fact (``fluorine_facts``).

The facts behind two 5a ceilings of the level on peaky's scale (MAS-1708):
recorded with no verdict on each committed row, and pooled over a batch
peak's members. The peaks are stated, not predicted, so each test's geometry
is exactly what it says.
"""

from __future__ import annotations

import pytest

from mascope_backend.api.new.peak_assignments.batch_level import (
    MemberLevel,
    pooled_facts,
)
from mascope_backend.api.new.peak_assignments.engine import SampleMassAccuracy
from mascope_backend.api.new.peak_assignments.fluorine_facts import (
    CF2_LADDER,
    D_13C,
    D_15N,
    D_CF2,
    FLUORINE,
    LOWCONF_EVIDENCE,
    REFUTED_BY_13C,
    REFUTED_BY_ALIAS,
    lowconf_fact,
    pair_facts,
    record_fluorine_facts,
)
from mascope_backend.api.new.peak_assignments.judging_loop import judge_commits
from mascope_backend.api.new.peak_assignments.mass_gate import (
    TRACKING_UNTRACKED,
    SpectrumLines,
)
from mascope_backend.api.new.peak_assignments.peak_facts import PEAK_FACTS
from mascope_tools.composition.measurement_model import MeasurementModel


#: PFOA's [M-H]- ion, and where its peak sits.
PFOA = "C8HF15O2"
PFOA_ION = "C8F15O2-"
MZ = 412.966
HEIGHT = 1.0e5

#: The ladder's members by step: the neutral and its [M-H]- ion.
MEMBERS = {
    -2: ("C6HF11O2", "C6F11O2-"),
    -1: ("C7HF13O2", "C7F13O2-"),
    1: ("C9HF17O2", "C9F17O2-"),
    2: ("C10HF19O2", "C10F19O2-"),
}


def row(
    row_id: str,
    formula: str,
    ion: str,
    *,
    role: str = "M0",
    owner: str | None = None,
    label: str = "M0",
    mechanism: str = "im-1",
    evidence: float = 0.95,
) -> dict:
    """A committed row on the peak ``peak-<row_id>``."""
    return {
        "peak_assignment_id": row_id,
        "sample_peak_id": f"peak-{row_id}",
        "sample_peak_intensity": HEIGHT,
        "role": role,
        "assigned_formula": formula,
        "ion_formula": ion,
        "ionization_mechanism_id": mechanism,
        "isotope_label": label,
        "owner_peak_assignment_id": owner,
        "provenance": {"evidence": evidence},
    }


def spectrum(*peaks: tuple) -> SpectrumLines:
    """Peaks as (id, m/z, height[, S/N])."""
    snr = [peak[3] if len(peak) > 3 else None for peak in peaks]
    return SpectrumLines(
        [peak[0] for peak in peaks],
        [peak[1] for peak in peaks],
        [peak[2] for peak in peaks],
        None if all(value is None for value in snr) else snr,
    )


def ladder_peaks(steps=(-2, -1, 1, 2), height: float = HEIGHT / 2) -> list[tuple]:
    return [(f"peak-m{k}", MZ + k * D_CF2, height) for k in steps]


def ladder_rows(steps=(-2, -1, 1, 2)) -> list[dict]:
    """The ladder's members committed on their peaks."""
    rows = []
    for k in steps:
        member = row(f"m{k}", *MEMBERS[k])
        rows.append(member)
    return rows


def facts(rows: list[dict], lines: SpectrumLines | None, **kwargs) -> dict:
    """Record the facts and return the PFOA row's."""
    record_fluorine_facts(
        rows,
        lines=lines,
        mz_tolerance_ppm=kwargs.pop("mz_tolerance_ppm", 1.0),
        instrument_type=kwargs.pop("instrument_type", None),
        notation_by_id=kwargs.pop("notation_by_id", {"im-1": "[M-H]-"}),
    )
    return rows[0]["provenance"][PEAK_FACTS]


# --- fluorine ----------------------------------------------------------------


def test_pfoa_with_no_ladder_records_unconfirmed_fluorine():
    recorded = facts([row("pfoa", PFOA, PFOA_ION)], spectrum(("peak-pfoa", MZ, HEIGHT)))
    assert recorded[FLUORINE] == {"f": 15, "confirmed_by": [], "unconfirmed": True}
    ladder = recorded[CF2_LADDER]
    assert (ladder["lines"], ladder["committed"], ladder["members"]) == (1, 1, [])
    assert (ladder["lifts"], ladder["full"], ladder["refuted_by"]) == (
        False,
        False,
        None,
    )


def test_three_fluorines_are_recorded_but_not_flagged():
    recorded = facts([row("tfa", "C2HF3O2", "C2F3O2-")], None)
    assert recorded[FLUORINE] == {"f": 3, "confirmed_by": [], "unconfirmed": False}
    # No spectrum, no ladder read.
    assert CF2_LADDER not in recorded


def test_four_fluorines_are_flagged():
    recorded = facts([row("f4", "C3H2F4O2", "C3HF4O2-")], None)
    assert recorded[FLUORINE] == {"f": 4, "confirmed_by": [], "unconfirmed": True}


def test_a_reading_without_fluorine_records_neither_and_drops_an_old_one():
    reading = row("x", "C6H12O6", "C6H11O6-")
    reading["provenance"][PEAK_FACTS] = {FLUORINE: {"f": 9}, CF2_LADDER: {"lines": 1}}
    assert facts([reading], spectrum(("peak-x", 179.06, HEIGHT))) == {}


def test_a_34s_line_of_its_own_confirms_a_sulfur_reading():
    reading = row("pfos", "C8HF17O3S", "C8F17O3S-")
    line = row("pfos-34s", "C8HF17O3S", "C8F17O3S-", role="iso_child", owner="pfos")
    line["isotope_label"] = "34S"
    recorded = facts([reading, line], None)
    assert recorded[FLUORINE] == {
        "f": 17,
        "confirmed_by": ["34S"],
        "unconfirmed": False,
    }


def test_a_line_that_does_not_follow_its_owner_confirms_nothing():
    reading = row("pfos", "C8HF17O3S", "C8F17O3S-")
    line = row("pfos-34s", "C8HF17O3S", "C8F17O3S-", role="iso_child", owner="pfos")
    line["isotope_label"] = "13C+34S"
    assert facts([reading, line], None)[FLUORINE]["confirmed_by"] == ["34S"]
    line["provenance"]["mass_gate"] = {"tracking": TRACKING_UNTRACKED}
    assert facts([reading, line], None)[FLUORINE]["unconfirmed"] is True


def test_an_81br_line_the_adduct_makes_confirms_the_adduct_not_the_neutral():
    reading = row("brf", "C4BrF7O2", "C4Br2F7O2-")
    line = row("brf-81", "C4BrF7O2", "C4Br2F7O2-", role="iso_child", owner="brf")
    line["isotope_label"] = "81Br"
    on_bromide = facts([reading, line], None, notation_by_id={"im-1": "[M+Br]-"})
    assert on_bromide[FLUORINE]["unconfirmed"] is True
    own = facts([reading, line], None, notation_by_id={"im-1": "[M-H]-"})
    assert own[FLUORINE]["confirmed_by"] == ["81Br"]


# --- the CF2 ladder ----------------------------------------------------------


def test_its_cf2_neighbours_at_one_and_two_steps_committed_make_a_full_ladder():
    rows = [row("pfoa", PFOA, PFOA_ION), *ladder_rows()]
    lines = spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks())
    ladder = facts(rows, lines)[CF2_LADDER]
    assert [(m["k"], m["committed"]) for m in ladder["members"]] == [
        (-2, True),
        (-1, True),
        (1, True),
        (2, True),
    ]
    assert (ladder["lines"], ladder["committed"]) == (5, 5)
    assert (ladder["lifts"], ladder["full"]) == (True, True)


def test_uncommitted_members_lift_the_refusal_but_leave_the_ladder_short():
    rows = [row("pfoa", PFOA, PFOA_ION)]
    lines = spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks((-1, 1)))
    ladder = facts(rows, lines)[CF2_LADDER]
    assert (ladder["committed"], ladder["lifts"], ladder["full"]) == (1, True, False)
    # One committed member besides the row: still short of three.
    rows.append(row("m-1", *MEMBERS[-1]))
    ladder = facts(rows, lines)[CF2_LADDER]
    assert (ladder["committed"], ladder["full"]) == (2, False)


def test_a_member_committed_as_another_ion_is_a_line_not_a_member():
    rows = [row("pfoa", PFOA, PFOA_ION), *ladder_rows()]
    rows[1]["ion_formula"] = "C9H5O9-"
    ladder = facts(rows, spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks()))[
        CF2_LADDER
    ]
    assert [m["committed"] for m in ladder["members"]] == [False, True, True, True]
    assert (ladder["committed"], ladder["full"]) == (4, True)


def test_two_far_members_do_not_lift_without_a_neighbour():
    lines = spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks((-3, 2)))
    ladder = facts([row("pfoa", PFOA, PFOA_ION)], lines)[CF2_LADDER]
    assert ladder["lines"] == 3
    assert ladder["lifts"] is False


def test_one_neighbour_alone_does_not_lift():
    lines = spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks((1,)))
    ladder = facts([row("pfoa", PFOA, PFOA_ION)], lines)[CF2_LADDER]
    assert (ladder["lines"], ladder["lifts"]) == (2, False)


def test_a_member_too_faint_or_too_tall_is_no_line():
    lines = spectrum(
        ("peak-pfoa", MZ, HEIGHT),
        ("peak-m-1", MZ - D_CF2, HEIGHT / 40),
        ("peak-m1", MZ + D_CF2, HEIGHT * 40),
        ("peak-m2", MZ + 2 * D_CF2, HEIGHT * 29),
    )
    ladder = facts([row("pfoa", PFOA, PFOA_ION)], lines)[CF2_LADDER]
    assert [m["k"] for m in ladder["members"]] == [2]


def test_every_member_is_itself_fluorinated():
    # C2F3O2- one CF2 down is CF1O2: fluorinated; two down would carry none.
    lines = spectrum(
        ("peak-tfa", 112.985, HEIGHT),
        ("peak-m-1", 112.985 - D_CF2, HEIGHT),
        ("peak-m-2", 112.985 - 2 * D_CF2, HEIGHT),
    )
    ladder = facts([row("tfa", "C2HF3O2", "C2F3O2-")], lines)[CF2_LADDER]
    assert [m["k"] for m in ladder["members"]] == [-1]


def test_a_member_that_would_lose_its_last_fluorine_is_not_looked_for():
    # One fluorine: a CF2 down holds none.
    mz = 131.04
    lines = spectrum(
        ("peak-f1", mz, HEIGHT),
        ("peak-m-1", mz - D_CF2, HEIGHT),
        ("peak-m1", mz + D_CF2, HEIGHT),
    )
    ladder = facts([row("f1", "C5H9FO2", "C5H8FO2-")], lines)[CF2_LADDER]
    assert [m["k"] for m in ladder["members"]] == [1]


def test_a_member_that_would_lose_its_last_carbon_is_not_looked_for():
    # Triflate, CF3SO3-: a CF2 down would be FSO3-, with no carbon left.
    mz = 148.952
    lines = spectrum(
        ("peak-tf", mz, HEIGHT),
        ("peak-m-1", mz - D_CF2, HEIGHT),
        ("peak-m1", mz + D_CF2, HEIGHT),
    )
    ladder = facts([row("tf", "CHF3O3S", "CF3O3S-")], lines)[CF2_LADDER]
    assert [m["k"] for m in ladder["members"]] == [1]


def test_the_step_window_is_twice_the_runs_match_window():
    # Members 6 ppm off their step: outside 2 ppm, inside twice 5.
    off = 6e-6
    lines = spectrum(
        ("peak-pfoa", MZ, HEIGHT),
        ("peak-m-1", (MZ - D_CF2) * (1 + off), HEIGHT),
        ("peak-m1", (MZ + D_CF2) * (1 + off), HEIGHT),
    )
    tight = facts([row("pfoa", PFOA, PFOA_ION)], lines, mz_tolerance_ppm=1.0)
    assert tight[CF2_LADDER]["lines"] == 1
    wide = facts([row("pfoa", PFOA, PFOA_ION)], lines, mz_tolerance_ppm=5.0)
    assert wide[CF2_LADDER]["lines"] == 3


def test_a_doubly_charged_ion_steps_half_a_cf2():
    lines = spectrum(
        ("peak-pfoa", MZ / 2, HEIGHT),
        ("peak-m-1", (MZ - D_CF2) / 2, HEIGHT),
        ("peak-m1", (MZ + D_CF2) / 2, HEIGHT),
    )
    ladder = facts([row("pfoa", PFOA, "C8F15O2--")], lines)[CF2_LADDER]
    assert ladder["lines"] == 3


# --- what refutes a ladder ---------------------------------------------------


def c13_peak(carbons: float) -> tuple:
    """A peak one 13C step up that reads this many carbons."""
    return ("peak-13c", MZ + D_13C, HEIGHT * 0.0107 * carbons)


def test_a_ladder_member_whose_13c_line_refutes_it_records_the_refutation():
    rows = [row("pfoa", PFOA, PFOA_ION), *ladder_rows()]
    lines = spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks(), c13_peak(20))
    ladder = facts(rows, lines)[CF2_LADDER]
    assert ladder["refuted_by"]["by"] == REFUTED_BY_13C
    assert ladder["refuted_by"]["carbons_read"] == pytest.approx(20.0)
    assert "its 13C line reads ~C20 for C8" in ladder["refuted_by"]["detail"]
    assert (ladder["lifts"], ladder["full"]) == (False, False)


def test_a_13c_line_that_reads_its_carbons_refutes_nothing():
    lines = spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks(), c13_peak(9.5))
    ladder = facts([row("pfoa", PFOA, PFOA_ION), *ladder_rows()], lines)[CF2_LADDER]
    assert ladder["refuted_by"] is None
    assert ladder["full"] is True


def test_its_own_committed_13c_line_is_read_and_a_claimed_peak_is_not():
    pfoa = row("pfoa", PFOA, PFOA_ION)
    child = row("pfoa-13c", PFOA, PFOA_ION, role="iso_child", owner="pfoa")
    child["isotope_label"] = "13C"
    lines = spectrum(
        ("peak-pfoa", MZ, HEIGHT),
        *ladder_peaks(),
        ("peak-pfoa-13c", MZ + D_13C, HEIGHT * 0.0107 * 2),
    )
    refuted = facts([pfoa, child, *ladder_rows()], lines)[CF2_LADDER]
    assert refuted["refuted_by"]["carbons_read"] == pytest.approx(2.0)
    # The same peak committed as another row's: not the row's line.
    other = row("other", "C10H5O10", "C10H4O10-")
    other["sample_peak_id"] = "peak-pfoa-13c"
    kept = facts([row("pfoa", PFOA, PFOA_ION), other, *ladder_rows()], lines)
    assert kept[CF2_LADDER]["refuted_by"] is None


def test_the_carbon_counts_tolerance_widens_with_the_count():
    # C8: max(2.5, 0.35 x 8) = 2.8, so a line reading 10.7 carbons stands.
    lines = spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks(), c13_peak(10.7))
    ladder = facts([row("pfoa", PFOA, PFOA_ION), *ladder_rows()], lines)[CF2_LADDER]
    assert ladder["refuted_by"] is None
    lines = spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks(), c13_peak(10.9))
    ladder = facts([row("pfoa", PFOA, PFOA_ION), *ladder_rows()], lines)[CF2_LADDER]
    assert ladder["refuted_by"]["by"] == REFUTED_BY_13C


def test_on_an_orbitrap_a_13c_line_under_its_snr_gate_is_left_open():
    def ladder_at(snr, instrument):
        lines = spectrum(
            ("peak-pfoa", MZ, HEIGHT, snr),
            *[(*peak, 50.0) for peak in ladder_peaks()],
            (*c13_peak(20), 5.0),
        )
        rows = [row("pfoa", PFOA, PFOA_ION), *ladder_rows()]
        return facts(rows, lines, instrument_type=instrument)[CF2_LADDER]

    # Predicted 13C S/N 50 x 0.0107 x 8 = 4.3: under 10, no carbon count.
    dim = ladder_at(50.0, "orbi")
    assert dim["refuted_by"] is None
    assert "predicted 13C S/N 4.3 < 10" in dim["c13_open"]
    assert (dim["lifts"], dim["full"]) == (True, True)
    bright = ladder_at(500.0, "orbi")
    assert bright["refuted_by"]["by"] == REFUTED_BY_13C
    # Off an Orbitrap the line is not gated.
    assert ladder_at(50.0, None)["refuted_by"]["by"] == REFUTED_BY_13C


def test_on_a_tof_only_a_line_reading_too_few_carbons_refutes():
    def ladder_at(carbons):
        lines = spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks(), c13_peak(carbons))
        rows = [row("pfoa", PFOA, PFOA_ION), *ladder_rows()]
        return facts(rows, lines, instrument_type="tof")[CF2_LADDER]

    assert ladder_at(20)["refuted_by"] is None
    assert ladder_at(2)["refuted_by"]["by"] == REFUTED_BY_13C


def test_a_ladder_too_short_to_lift_is_not_asked():
    lines = spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks((1,)), c13_peak(20))
    ladder = facts([row("pfoa", PFOA, PFOA_ION)], lines)[CF2_LADDER]
    assert ladder["refuted_by"] is None


LABELLED = {"im-1": "[M-H]-", "im-2": "[M+^NO3]-"}


def labelled_rows(*rows: dict) -> list[dict]:
    """A labelled-nitrate run: one row through the labelled cluster."""
    return [*rows, row("cluster", "C6H12O6", "C6H12O9^N-", mechanism="im-2")]


def test_the_14n_twin_of_its_15n_alias_refutes_a_ladder_on_a_labelled_run():
    share = 0.02 / 0.98
    twin = ("peak-twin", MZ - D_15N, HEIGHT * share)
    lines = spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks(), twin)
    rows = labelled_rows(row("pfoa", PFOA, PFOA_ION), *ladder_rows())
    ladder = facts(rows, lines, notation_by_id=LABELLED)[CF2_LADDER]
    assert ladder["refuted_by"]["by"] == REFUTED_BY_ALIAS
    assert ladder["refuted_by"]["peak"] == "peak-twin"
    assert ladder["lifts"] is False
    # Off a labelled run the line is no one's twin.
    unlabelled = facts(
        [row("pfoa", PFOA, PFOA_ION), *ladder_rows()],
        lines,
        notation_by_id=LABELLED,
    )
    assert unlabelled[CF2_LADDER]["refuted_by"] is None


def test_an_alias_twin_too_faint_to_list_leaves_the_alias_open():
    # The list keeps nothing under a tenth of the row near the twin's place.
    lines = spectrum(
        ("peak-pfoa", MZ, HEIGHT),
        *ladder_peaks(),
        ("peak-near", MZ - 2.0, HEIGHT / 10),
    )
    rows = labelled_rows(row("pfoa", PFOA, PFOA_ION), *ladder_rows())
    ladder = facts(rows, lines, notation_by_id=LABELLED)[CF2_LADDER]
    assert ladder["refuted_by"] is None
    assert "under what the peak list keeps there" in ladder["alias_open"]
    assert (ladder["lifts"], ladder["full"]) == (True, False)


def test_an_alias_the_list_could_show_and_does_not_is_tested():
    lines = spectrum(
        ("peak-pfoa", MZ, HEIGHT),
        *ladder_peaks(),
        ("peak-near", MZ - 2.0, HEIGHT / 1e4),
    )
    rows = labelled_rows(row("pfoa", PFOA, PFOA_ION), *ladder_rows())
    ladder = facts(rows, lines, notation_by_id=LABELLED)[CF2_LADDER]
    assert (ladder["alias_open"], ladder["full"]) == (None, True)


def test_a_reading_that_carries_the_label_leaves_its_alias_open():
    reading = row("lab", "C8HF15O2", "C8HF15O5^N-", mechanism="im-2")
    lines = spectrum(
        ("peak-lab", MZ, HEIGHT),
        ("peak-m-1", MZ - D_CF2, HEIGHT),
        ("peak-m1", MZ + D_CF2, HEIGHT),
    )
    ladder = facts([reading], lines, notation_by_id=LABELLED)[CF2_LADDER]
    assert "carries ^N1" in ladder["alias_open"]


def test_a_line_outside_the_twins_band_is_not_the_twin():
    # Half the row's height: another ion's line, far over the alias's share.
    lines = spectrum(
        ("peak-pfoa", MZ, HEIGHT),
        *ladder_peaks(),
        ("peak-twin", MZ - D_15N, HEIGHT / 2),
    )
    rows = labelled_rows(row("pfoa", PFOA, PFOA_ION), *ladder_rows())
    ladder = facts(rows, lines, notation_by_id=LABELLED)[CF2_LADDER]
    assert (ladder["refuted_by"], ladder["lifts"]) == (None, True)


def test_a_doubly_charged_ions_twin_sits_half_a_step_down():
    share = 0.02 / 0.98
    lines = spectrum(
        ("peak-pfoa", MZ / 2, HEIGHT),
        ("peak-m-1", (MZ - D_CF2) / 2, HEIGHT),
        ("peak-m1", (MZ + D_CF2) / 2, HEIGHT),
        ("peak-twin", (MZ - D_15N) / 2, HEIGHT * share),
    )
    rows = labelled_rows(row("pfoa", PFOA, "C8F15O2--"))
    ladder = facts(rows, lines, notation_by_id=LABELLED)[CF2_LADDER]
    assert ladder["refuted_by"]["peak"] == "peak-twin"


def test_a_labelled_ammonium_run_has_no_nitrate_alias():
    twin = ("peak-twin", MZ - D_15N, HEIGHT * 0.02 / 0.98)
    lines = spectrum(("peak-pfoa", MZ, HEIGHT), *ladder_peaks(), twin)
    rows = [
        row("pfoa", PFOA, PFOA_ION),
        *ladder_rows(),
        row("cluster", "C6H12O6", "C6H16O6^N+", mechanism="im-2"),
    ]
    notation = {"im-1": "[M-H]-", "im-2": "[M+^NH4]+"}
    ladder = facts(rows, lines, notation_by_id=notation)[CF2_LADDER]
    assert ladder["refuted_by"] is None


def test_a_saturated_reading_has_no_alias():
    # C8HF17: no double-bond equivalent for the swap to take.
    reading = row("sat", "C8HF17", "C8F17-")
    lines = spectrum(
        ("peak-sat", MZ, HEIGHT),
        *ladder_peaks(),
        ("peak-twin", MZ - D_15N, HEIGHT * 0.02 / 0.98),
    )
    ladder = facts(labelled_rows(reading), lines, notation_by_id=LABELLED)[CF2_LADDER]
    assert (ladder["refuted_by"], ladder["alias_open"]) == (None, None)


# --- the run records them ----------------------------------------------------


def test_the_judging_loop_records_them_from_the_runs_peaks_window_and_class():
    off = 6e-6
    lines = spectrum(
        ("peak-pfoa", MZ, HEIGHT, 50.0),
        ("peak-m-1", (MZ - D_CF2) * (1 + off), HEIGHT, 50.0),
        ("peak-m1", (MZ + D_CF2) * (1 + off), HEIGHT, 50.0),
        (*c13_peak(20), 5.0),
    )

    def judged(**kwargs):
        rows = judge_commits(
            [row("pfoa", PFOA, PFOA_ION)],
            model=MeasurementModel.v1(SampleMassAccuracy(), 0.3),
            fallback_sigma_ppm=0.3,
            notation_by_id={"im-1": "[M-H]-"},
            mz_tolerance_ppm=5.0,
            abundance_floor=0.01,
            max_alternatives=5,
            **kwargs,
        ).rows
        return next(r for r in rows if r["peak_assignment_id"] == "pfoa")

    pfoa = judged(lines=lines, instrument_type="orbi")
    recorded = pfoa["provenance"][PEAK_FACTS]
    assert recorded[FLUORINE]["unconfirmed"] is True
    ladder = recorded[CF2_LADDER]
    assert ladder["lines"] == 3
    assert ladder["c13_open"] is not None
    assert ladder["lifts"] is True
    # The class reaches the 13C gate: off an Orbitrap the line refutes.
    assert judged(lines=lines)["provenance"][PEAK_FACTS][CF2_LADDER]["refuted_by"]
    # No peaks, no ladder.
    assert CF2_LADDER not in judged()["provenance"][PEAK_FACTS]


def test_the_judging_loop_reads_the_runs_mechanisms():
    twin = ("peak-twin", MZ - D_15N, HEIGHT * 0.02 / 0.98)
    lines = spectrum(
        ("peak-pfoa", MZ, HEIGHT),
        ("peak-m-1", MZ - D_CF2, HEIGHT),
        ("peak-m1", MZ + D_CF2, HEIGHT),
        twin,
        ("peak-cluster", 300.0, HEIGHT),
    )
    cluster = row("cluster", "C6H12O6", "C6H12O9^N-", mechanism="im-2")
    rows = judge_commits(
        [row("pfoa", PFOA, PFOA_ION), cluster],
        model=MeasurementModel.v1(SampleMassAccuracy(), 0.3),
        fallback_sigma_ppm=0.3,
        notation_by_id=LABELLED,
        mz_tolerance_ppm=1.0,
        abundance_floor=0.01,
        max_alternatives=5,
        lines=lines,
    ).rows
    pfoa = next(r for r in rows if r["peak_assignment_id"] == "pfoa")
    refuted = pfoa["provenance"][PEAK_FACTS][CF2_LADDER]["refuted_by"]
    assert refuted["by"] == REFUTED_BY_ALIAS


# --- a pair over its samples -------------------------------------------------


def test_a_pair_under_the_bar_in_both_samples_records_the_lowconf_fact():
    fact = lowconf_fact({"s1": 0.3, "s2": 0.79})
    assert fact == {
        "under": LOWCONF_EVIDENCE,
        "samples": 2,
        "every_sample_under": True,
        "lifted_by": [],
        "without_evidence": [],
    }
    lifted = lowconf_fact({"s1": 0.3, "s2": 0.79, "s3": 0.80})
    assert (lifted["every_sample_under"], lifted["lifted_by"]) == (False, ["s3"])


def test_the_bar_is_where_peakys_grade_turns_good():
    # Peaky's ``PassConfig.tau_good`` at v0.11.0b1 (decision MAS-1937), not the
    # tier's candidate band: a sample at the bar lifts the pair, one under it
    # does not.
    assert LOWCONF_EVIDENCE == 0.80
    assert lowconf_fact({"s1": 0.80})["lifted_by"] == ["s1"]
    assert lowconf_fact({"s1": 0.79})["every_sample_under"] is True


def test_a_sample_without_evidence_lifts_nothing():
    fact = lowconf_fact({"s1": None, "s2": float("nan")})
    assert fact["every_sample_under"] is True
    assert fact["without_evidence"] == ["s1"]
    assert lowconf_fact({}) is None


def member_facts(*, unconfirmed=True, lifts=False, full=False, refuted=None, lines=()):
    return {
        FLUORINE: {"f": 15, "confirmed_by": [], "unconfirmed": unconfirmed},
        CF2_LADDER: {"lifts": lifts, "full": full, "refuted_by": refuted},
        "isotope_lines": {"source": {"matched": {"lines": list(lines)}}},
    }


#: A fluorine neutral whose count is in doubt: PFOA's hydroxyl for a hydrogen.
IN_DOUBT = "C8H2F14O3"


def test_a_pair_pools_its_fluorine_over_its_samples():
    pooled = pair_facts(
        {
            "s1": {"facts": member_facts(lifts=True), "evidence": 0.3},
            "s2": {"facts": member_facts(lifts=True, full=True), "evidence": 0.9},
            "s3": {"facts": member_facts(refuted={"by": "13c_line"}), "evidence": 0.2},
            "s4": {"facts": None, "evidence": 0.2},
        },
        IN_DOUBT,
    )
    assert pooled["lowconf"]["lifted_by"] == ["s2"]
    assert pooled[FLUORINE] == {
        "f": 15,
        "unconfirmed_in": ["s1", "s2", "s3"],
        "ladder_lifts_in": ["s1", "s2"],
        "ladder_full_in": ["s2"],
        "ladder_refuted_in": ["s3"],
        "not_recorded_in": ["s4"],
        "f_ladder_lift": True,
    }


def test_a_ladder_full_wherever_it_lifts_is_no_f_ladder_lift():
    pooled = pair_facts(
        {"s1": {"facts": member_facts(lifts=True, full=True), "evidence": 0.9}},
        IN_DOUBT,
    )
    assert pooled[FLUORINE]["f_ladder_lift"] is False


def test_a_perfluoro_acids_ladder_is_no_f_ladder_lift():
    # Its facts pool as they are; its count was never in doubt.
    pooled = pair_facts(
        {"s1": {"facts": member_facts(lifts=True), "evidence": 0.9}}, PFOA
    )
    assert pooled[FLUORINE]["unconfirmed_in"] == ["s1"]
    assert pooled[FLUORINE]["ladder_lifts_in"] == ["s1"]
    assert pooled[FLUORINE]["f_ladder_lift"] is False


def test_a_partly_fluorinated_pair_is_held_by_a_sample_without_its_own_line():
    def pooled(*lines_by_sample):
        members = {
            f"s{k}": {
                "facts": member_facts(unconfirmed=False, lifts=True, lines=lines),
                "evidence": 0.9,
            }
            for k, lines in enumerate(lines_by_sample)
        }
        return pair_facts(members, "C6H10F2O2")[FLUORINE]["f_ladder_lift"]

    assert pooled(["13C"], ["13C"]) is False
    assert pooled(["13C"], []) is True


def test_a_pair_without_fluorine_records_the_lowconf_fact_alone():
    pooled = pair_facts({"s1": {"facts": {}, "evidence": 0.9}}, "C10H16O4")
    assert set(pooled) == {"lowconf"}
    assert pair_facts({}, "C10H16O4") is None


def test_a_batch_peak_pools_the_best_member_of_each_sample():
    members = [
        MemberLevel("s1", "4b", None, PFOA_ION, facts=member_facts(), evidence=0.85),
        MemberLevel("s1", "5a", None, PFOA_ION, facts=member_facts(), evidence=0.6),
        MemberLevel("s2", "5a", None, PFOA_ION, facts=None, evidence=0.1),
    ]
    pooled = pooled_facts(members, PFOA)
    assert pooled["lowconf"]["samples"] == 2
    assert pooled["lowconf"]["lifted_by"] == ["s1"]
    assert pooled[FLUORINE]["not_recorded_in"] == ["s2"]
