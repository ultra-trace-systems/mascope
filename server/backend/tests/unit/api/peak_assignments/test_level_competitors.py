"""The level space and the competitors, recorded as facts (MAS-1698).

A sample's families and space (``level_competitors.record_level_space``, the
run's ``level_space`` record), each committed row's competitors in its
calibrated window (``peak_facts.COMPETITORS``) and own-line opening
(``peak_facts.OWN_LINE_OPEN``), and a batch peak's competitors in the batch's
space (``level_competitors.batch_peak_competitors``). Nothing reads them yet;
no level moves.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from mascope_backend.api.new.peak_assignments import level_competitors as LC
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.peak_facts import (
    COMPETITORS,
    OWN_LINE_OPEN,
    PEAK_FACTS,
    PREDICTED_ENVELOPE,
)
from mascope_backend.api.new.peak_assignments.rival_tests import Rival
from mascope_backend.api.new.peak_assignments.row_terms import LEVEL_SPACE_KEY
from mascope_backend.api.new.peak_assignments.run_config import _stored_run_config
from mascope_tools.composition import profiles as P
from mascope_tools.composition.level_space import (
    Probe,
    Reading,
    _ion_of,
    build_spaces,
    counts_of,
    file_families,
)
from mascope_tools.composition.utils import parse_ionization


AIR = P.get_chemistry_context("ambient-air")
URONIUM = P.get_chemistry_context("uronium")
BASE = P.resolve_element_ranges(P.NO3, AIR)
NOTATIONS = {
    "m-no3": "[M+NO3]-",
    "m-h": "[M-H]-",
    "m-h+": "[M+H]+",
    "m-br": "[M+Br]-",
}
#: A window of mu 1.0 +- 3 x 0.1 ppm.
WINDOW = {"calibrated_alone": True, "mu_ppm": 1.0, "sigma_ppm": 0.1}


def resolved(profile=P.NO3, context=AIR) -> SimpleNamespace:
    return SimpleNamespace(
        profile=profile,
        context=context,
        element_ranges=P.resolve_element_ranges(profile, context),
        nox_skeleton=False,
    )


def ion(formula: str, channel: str) -> tuple[str, float]:
    return _ion_of(counts_of(formula), parse_ionization(channel))


def in_doubt(refuted_by: str | None) -> dict:
    """An unconfirmed fluorine count's facts, and what refutes its ladder."""
    return {
        "fluorine": {"f": 4, "confirmed_by": [], "unconfirmed": True},
        "cf2_ladder": {"refuted_by": {"by": refuted_by} if refuted_by else None},
    }


def row(
    formula: str,
    mechanism: str = "m-h",
    *,
    ppm: float = 1.0,
    peak: str = "p1",
    row_id: str = "r1",
    intensity: float = 1000.0,
    facts: bool = True,
    **provenance,
) -> dict:
    ion_formula, mz = ion(formula, NOTATIONS[mechanism])
    return {
        "peak_assignment_id": row_id,
        "role": "M0",
        "assigned_formula": formula,
        "ion_formula": ion_formula,
        "ionization_mechanism_id": mechanism,
        "sample_peak_id": peak,
        "sample_peak_mz": mz * (1 + ppm * 1e-6),
        "sample_peak_intensity": intensity,
        "mz_error_ppm": ppm,
        "provenance": {**({PEAK_FACTS: {}} if facts else {}), **provenance},
    }


def entry_formulas(record: dict, listed: str) -> set[str]:
    return {
        reading["formula"] for item in record[listed] for reading in item["readings"]
    }


def spaces(**kw):
    kw.setdefault("families", [])
    kw.setdefault("opened", [])
    return build_spaces(BASE, AIR.ratio_windows(), **kw)


def probe_of(formula: str, channel: str, ppm: float = 0.2) -> Probe:
    ion_formula, _ = ion(formula, channel)
    return Probe(formula, channel, ion_formula, ppm, counts_of(formula))


def test_the_run_records_its_level_space_beside_the_level():
    record = {"base": BASE, "open": []}
    stored = _stored_run_config(PeakAssignmentConfig(), level_space=record)
    assert stored[LEVEL_SPACE_KEY] == record
    assert LEVEL_SPACE_KEY not in _stored_run_config(PeakAssignmentConfig())
    # Read off the stored config by the name the run writes, which its batch
    # reads: a renamed key orphans every record a server holds.
    assert LEVEL_SPACE_KEY == "level_space"


class TestTheSamplesRecord:
    def test_a_reading_1_ppm_off_with_no_other_ion_in_its_window_records_none(self):
        acid = row("C3H4O4")
        record = LC.record_level_space(
            [acid], notation_by_id=NOTATIONS, resolved=resolved(), window=WINDOW
        )
        fact = acid["provenance"][PEAK_FACTS][COMPETITORS]
        assert fact["competitors"] == [] and fact["competitors_total"] == 0
        assert fact["not_counted_total"] == 0 and fact["kept_out_total"] == 0
        assert fact["window"] == {"low_ppm": 0.7, "high_ppm": 1.3}
        assert fact["space"] == "level"
        assert fact["detail"].startswith("no other ion of the level space")
        assert record["rows"] == 1 and record["totals"]["unique"] == 1
        assert record["window"] == {"low_ppm": 0.7, "high_ppm": 1.3}
        assert record["base"] == BASE and record["open"] == []
        assert (record["curated"], record["curated_formulas"]) == (0, [])

    def test_the_samples_record_keeps_its_curated_formulas(self):
        record = LC.record_level_space(
            [row("C3H4O4")],
            notation_by_id=NOTATIONS,
            resolved=resolved(),
            window=WINDOW,
            listed_formulas=["C2H7O4P", "C2H5IO2", "C2H7O4P"],
        )
        # Whole, for the batch's space to take (``batch_level_space``).
        assert record["curated"] == 2
        assert record["curated_formulas"] == ["C2H5IO2", "C2H7O4P"]

    def test_the_other_reading_of_its_own_ion_is_no_competitor(self):
        cluster = row("C10H16O5", "m-no3", ppm=1.0)
        LC.record_level_space(
            [cluster], notation_by_id=NOTATIONS, resolved=resolved(), window=WINDOW
        )
        fact = cluster["provenance"][PEAK_FACTS][COMPETITORS]
        # C10H17NO8 through [M-H]- is the same ion: not listed at all.
        assert "C10H17NO8" not in entry_formulas(fact, "competitors")

    def test_another_ion_in_the_window_is_a_competitor_with_its_source(self):
        acid = row("C3H4O4")
        curated = "C3H4O4"
        ion_formula, mz = ion(curated, "[M-H]-")
        # A curated formula on the same peak, through the cluster: another
        # ion whose error lies in the window.
        other = row("C7H12O3", "m-no3", ppm=1.0)
        other["sample_peak_mz"] = acid["sample_peak_mz"]
        found = [
            probe_of("C3H4O4", "[M-H]-", ppm=1.0),
            probe_of("C6H10O4", "[M-H]-", ppm=1.1),
        ]
        fact = LC.row_competitors(
            acid,
            found,
            window=(0.7, 1.3),
            level=spaces()[0],
            shadow=None,
            space=("level", spaces()[0], None),
            isotopes=set(),
            channel="[M-H]-",
        )
        assert [item["readings"] for item in fact["competitors"]] == [
            [{"formula": "C6H10O4", "mechanism": "[M-H]-"}]
        ]
        assert fact["competitors"][0]["sources"] == ["window"]
        assert fact["competitors"][0]["ppm"] == 1.1

    def test_a_bromide_runs_own_halogen_is_open(self):
        record = LC.record_level_space(
            [row("C3H4O4")],
            notation_by_id=NOTATIONS,
            resolved=resolved(P.BR),
            window=WINDOW,
        )
        assert record["reagent_family"] == "Br"
        assert record["open"] == ["Br"] and record["space"]["families"] == ["Br"]

    def test_a_row_reads_its_probes_through_the_profiles_channels_and_its_own(
        self,
    ):
        acid = row("C3H4O4")
        found = [
            probe_of("C6H10O4", "[M-H]-", ppm=1.1),
            probe_of("C7H12O4", "[M+CO3]-", ppm=1.1),
        ]
        notations = {**NOTATIONS, "m-co3": "[M+CO3]-"}
        other = row("C10H16O5", "m-no3", peak="p9", row_id="r9", facts=False)
        other["ionization_mechanism_id"] = "m-co3"
        with patch.object(LC, "probe_many", return_value=[(found, False)]) as asked:
            LC.record_level_space(
                [acid, other],
                notation_by_id=notations,
                resolved=resolved(),
                window=WINDOW,
            )
        # The run's channels are probed, a channel it committed through too ...
        assert "[M+CO3]-" in asked.call_args.args[1]
        # ... and a row keeps the readings through the profile's and its own.
        fact = acid["provenance"][PEAK_FACTS][COMPETITORS]
        assert entry_formulas(fact, "competitors") == {"C6H10O4"}

    def test_a_row_without_its_facts_record_records_nothing(self):
        bare = row("C3H4O4", facts=False)
        record = LC.record_level_space(
            [bare], notation_by_id=NOTATIONS, resolved=resolved(), window=WINDOW
        )
        assert PEAK_FACTS not in bare["provenance"] and record["rows"] == 0

    def test_a_sample_short_of_its_own_window_records_its_families_alone(self):
        acid = row("C3H4O4")
        record = LC.record_level_space(
            [acid],
            notation_by_id=NOTATIONS,
            resolved=resolved(),
            window={"calibrated_alone": False},
        )
        assert record["window"] is None and record["rows"] == 0
        assert COMPETITORS not in acid["provenance"][PEAK_FACTS]
        assert "families" in record and "channels" in record

    def test_the_samples_families_carry_their_evidence(self):
        rows = [
            row("C6H5ClO", evidence=0.9, row_id="a", peak="pa"),
            row("C7H7ClO", evidence=0.5, row_id="b", peak="pb"),
        ]
        record = LC.record_level_space(
            rows, notation_by_id=NOTATIONS, resolved=resolved(), window=WINDOW
        )
        assert record["families"]["Cl"]["evidence"] == "assigned"
        assert record["families"]["Cl"]["assigned"] == [
            {"formula": "C6H5ClO", "evidence": 0.9, "row": "a"}
        ]
        # A one-file source: every family its file holds evidence for is open.
        assert record["open"] == ["Cl"]
        assert record["space"]["families"] == ["Cl"]

    def test_an_isotope_child_is_the_rows_own_line(self):
        rows = [
            row("C6H5ClO", row_id="a", peak="pa"),
            {
                "role": "iso_child",
                "assigned_formula": "C6H5ClO",
                "owner_peak_assignment_id": "a",
                "isotope_label": "37Cl",
            },
        ]
        record = LC.record_level_space(
            rows, notation_by_id=NOTATIONS, resolved=resolved(), window=WINDOW
        )
        assert record["families"]["Cl"]["evidence"] == "line"
        fact = rows[0]["provenance"][PEAK_FACTS][COMPETITORS]
        assert "unconfirmed" not in fact

    def test_a_heteroatom_no_own_line_confirms_is_recorded(self):
        lone = row("C6H5ClO", row_id="a", peak="pa")
        LC.record_level_space(
            [lone], notation_by_id=NOTATIONS, resolved=resolved(), window=WINDOW
        )
        fact = lone["provenance"][PEAK_FACTS][COMPETITORS]
        assert fact["unconfirmed"] == ["Cl"]

    @pytest.mark.parametrize(
        "mechanism, unconfirmed", [("m-h", None), ("m-br", ["Br"])]
    )
    def test_a_line_of_an_element_the_channel_adds_confirms_nothing(
        self, mechanism, unconfirmed
    ):
        # Its 81Br line is found on both. Through [M-H]- it is the neutral's
        # own; through [M+Br]- the adduct's bromine makes it too.
        reading = row("C2H3BrO2", mechanism, row_id="a", peak="pa")
        line = {
            "role": "iso_child",
            "assigned_formula": "C2H3BrO2",
            "owner_peak_assignment_id": "a",
            "isotope_label": "81Br",
        }
        LC.record_level_space(
            [reading, line],
            notation_by_id=NOTATIONS,
            resolved=resolved(P.BR),
            window=WINDOW,
        )
        fact = reading["provenance"][PEAK_FACTS][COMPETITORS]
        assert fact.get("unconfirmed") == unconfirmed


class TestTheWindowsAndTheShadow:
    def test_a_rival_outside_the_oc_window_is_kept_out_and_names_it(self):
        level, shadow = spaces()
        inside = row("C10H16O5", "m-no3")
        assert (
            LC.space_of_row(counts_of("C10H16O5"), "C10H16O5", level, shadow)[0]
            == "level"
        )
        fact = LC.row_competitors(
            inside,
            [probe_of("C4H6O7", "[M-H]-")],
            window=(0.7, 1.3),
            level=level,
            shadow=shadow,
            space=LC.space_of_row(counts_of("C10H16O5"), "C10H16O5", level, shadow),
            isotopes=set(),
            channel="[M+NO3]-",
        )
        assert fact["competitors_total"] == 0
        assert fact["kept_out"][0]["outside"] == ["O/C"]
        assert fact["kept_out"][0]["readings"][0]["formula"] == "C4H6O7"

    def test_with_the_committed_reading_outside_it_too_the_oc_rival_counts(self):
        level, shadow = spaces()
        outside = row("C4H8O7")
        space = LC.space_of_row(counts_of("C4H8O7"), "C4H8O7", level, shadow)
        assert space[0] == "widened"
        assert space[2] == {"from": "level", "raised": {}, "accepts": ["O/C"]}
        fact = LC.row_competitors(
            outside,
            [probe_of("C4H6O7", "[M-H]-")],
            window=(0.7, 1.3),
            level=level,
            shadow=shadow,
            space=space,
            isotopes=set(),
            channel="[M-H]-",
        )
        assert entry_formulas(fact, "competitors") == {"C4H6O7"}
        assert fact["widened"]["accepts"] == ["O/C"]
        assert fact["space"] == "widened"

    def test_a_cross_family_formula_is_no_competitor_and_is_listed_not_counted(self):
        level, shadow = spaces(families=["F"], opened=["F"])
        acid = row("C8HF15O2")
        space = LC.space_of_row(counts_of("C8HF15O2"), "C8HF15O2", level, shadow)
        assert space[0] == "level"
        fact = LC.row_competitors(
            acid,
            [probe_of("C8HF17O3S", "[M-H]-"), probe_of("C8HF15O2", "[M-H]-")],
            window=(0.7, 1.3),
            level=level,
            shadow=shadow,
            space=space,
            isotopes=set(),
            channel="[M-H]-",
        )
        assert fact["competitors_total"] == 0
        assert entry_formulas(fact, "not_counted") == {"C8HF17O3S"}
        assert fact["not_counted"][0]["why"] == "family_not_open"

    def test_one_ion_met_counted_once_is_a_competitor(self):
        level, shadow = spaces()
        # C4H6NO8- read outside the O/C window first, then inside it.
        fact = LC.row_competitors(
            row("C3H4O4"),
            [probe_of("C4H7NO8", "[M-H]-"), probe_of("C4H6O5", "[M+NO3]-")],
            window=(0.7, 1.3),
            level=level,
            shadow=shadow,
            space=("level", level, None),
            isotopes=set(),
            channel="[M-H]-",
        )
        assert fact["kept_out_total"] == 0 and fact["competitors_total"] == 1
        assert {r["formula"] for r in fact["competitors"][0]["readings"]} == {
            "C4H7NO8",
            "C4H6O5",
        }

    @pytest.mark.parametrize("order", [1, -1], ids=["kept-out-first", "counted-first"])
    def test_a_counted_ion_names_no_window_of_a_reading_that_did_not_count(self, order):
        level, shadow = spaces()
        probes = [probe_of("C4H7NO8", "[M-H]-"), probe_of("C4H6O5", "[M+NO3]-")]
        fact = LC.row_competitors(
            row("C3H4O4"),
            probes[::order],
            window=(0.7, 1.3),
            level=level,
            shadow=shadow,
            space=("level", level, None),
            isotopes=set(),
            channel="[M-H]-",
        )
        (counted,) = fact["competitors"]
        # The O/C window keeps out one reading of the ion, not the ion.
        assert "outside" not in counted

    def test_an_entry_says_why_only_of_its_own_list(self):
        book = LC._Book(None)
        ion_x, ion_y = ("C5H7O4", -1), ("C6H9O4", -1)
        book.add(ion_x, "not_counted", "window", reading={"f": 1}, why=LC.NOT_OPEN)
        book.add(ion_x, "competitors", "window", reading={"f": 2})
        book.add(ion_x, "kept_out", "window", reading={"f": 3}, outside=["O/C"])
        book.add(ion_y, "kept_out", "window", reading={"f": 4}, outside=["O/C"])
        book.add(ion_y, "not_counted", "window", reading={"f": 5}, why=LC.NOT_OPEN)
        record = book.record()
        (counted,) = record["competitors"]
        assert "why" not in counted and "outside" not in counted
        (shadowed,) = record["not_counted"]
        assert shadowed["why"] == LC.NOT_OPEN and "outside" not in shadowed

    def test_a_committed_mixture_is_levelled_in_the_shadow(self):
        level, shadow = spaces(families=["F"], opened=["F"])
        space = LC.space_of_row(counts_of("C8HF17O3S"), "C8HF17O3S", level, shadow)
        assert space[0] == "shadow"
        fact = LC.row_competitors(
            row("C8HF17O3S"),
            [probe_of("C9HF17O2S", "[M-H]-")],
            window=(0.7, 1.3),
            level=level,
            shadow=shadow,
            space=space,
            isotopes=set(),
            channel="[M-H]-",
        )
        assert entry_formulas(fact, "competitors") == {"C9HF17O2S"}

    def test_a_reading_outside_both_spaces_widens_its_caps(self):
        level, shadow = spaces()
        space = LC.space_of_row(counts_of("C6H5ClO"), "C6H5ClO", level, shadow)
        assert space[0] == "widened"
        assert space[2]["raised"] == {"Cl": [0, 1]}

    @pytest.mark.parametrize("curated", [["HO2"], []])
    def test_a_radical_is_levelled_in_the_space_as_it_is(self, curated):
        # HO2, an analyte of a bromide source: no untestable row, whether a
        # list names it or the formula search chose it (MAS-1710, 3A).
        level, shadow = spaces(curated=curated)
        space = LC.space_of_row(counts_of("HO2"), "HO2", level, shadow)
        assert space == ("level", level, None)

    def test_a_radical_only_the_shadow_or_a_wider_space_holds(self):
        level, shadow = spaces(families=["F"], opened=["F"])
        asked = counts_of("C8F16HO3S"), "C8F16HO3S"
        assert LC.space_of_row(*asked, level, shadow) == ("shadow", shadow, None)
        level, shadow = spaces()
        name, _space, record = LC.space_of_row(
            counts_of("C6H4ClO"), "C6H4ClO", level, shadow
        )
        assert name == "widened" and record["raised"] == {"Cl": [0, 1]}
        # A neutral with more hydrogens than it can bond stays untestable.
        space = LC.space_of_row(counts_of("C2H9O"), "C2H9O", level, shadow)
        assert space == ("level", level, {"admitted": False})

    @pytest.mark.parametrize("curated", [[], ["C10H15O4"]])
    def test_a_radical_is_no_competitor(self, curated):
        # A radical's ion in the window of a molecule and of two radicals:
        # neither the space as it is nor the one widened to the row admits it,
        # whether a list names it or not (MAS-1465).
        level, shadow = spaces(curated=curated)
        for formula in ("C10H16O5", "C10H17O5", "C6H4ClO"):
            space = LC.space_of_row(counts_of(formula), formula, level, shadow)
            fact = LC.row_competitors(
                row(formula),
                [probe_of("C10H15O4", "[M-H]-"), probe_of("C10H16O4", "[M-H]-")],
                window=(0.0, 1.3),
                level=level,
                shadow=shadow,
                space=space,
                isotopes=set(),
                channel="[M-H]-",
            )
            assert entry_formulas(fact, "competitors") == {"C10H16O4"}
            assert fact["not_counted"] == []

    def test_an_ion_another_channel_reaches_is_counted_in_the_space_as_it_is(self):
        # Malonic acid's nitrate cluster committed as an organonitrate the
        # windows refuse: its ion is C3H4O4's, which the space holds.
        level, shadow = spaces()
        assert shadow is None
        asked = (counts_of("C3H5NO7"), "C3H5NO7", level, None)
        space = LC.space_of_row(*asked, ion="C3H4NO7-", channels=["[M+NO3]-"])
        assert space == ("level", level, None)
        name, _space, record = LC.space_of_row(
            *asked, ion="C3H4NO7-", channels=["[M-H]-"]
        )
        assert name == "widened" and record["accepts"] == ["O/C"]

    def test_a_rows_ion_is_asked_of_the_profiles_channels(self):
        # An organonitrate the windows refuse, whose ion is malonic acid's
        # nitrate cluster: the profile's own channel reads it.
        reached = row("C3H5NO7", "m-h")
        # One whose ion no channel of the profile reads inside the windows.
        alone = row("C4H6O7", "m-no3", peak="p2", row_id="r2")
        LC.record_level_space(
            [reached, alone],
            notation_by_id=NOTATIONS,
            resolved=resolved(P.NO3),
            window=WINDOW,
        )
        fact = reached["provenance"][PEAK_FACTS][COMPETITORS]
        assert fact["space"] == "level" and "widened" not in fact
        fact = alone["provenance"][PEAK_FACTS][COMPETITORS]
        assert fact["widened"]["accepts"] == ["O/C"]

    def test_a_curated_formula_whose_elements_only_the_shadow_carries(self):
        level, shadow = spaces(opened=["F"], curated=["C8HF15O2", "C2H7O4P"])
        space = LC.space_of_row(counts_of("C8HF15O2"), "C8HF15O2", level, shadow)
        assert space[0] == "shadow"
        # One whose heteroatom no profile of either space carries (P, I)
        # stays in the level space: the shadow holds it no better.
        space = LC.space_of_row(counts_of("C2H7O4P"), "C2H7O4P", level, shadow)
        assert space[0] == "level"


class TestTheAlternativesAndTheLines:
    def rival(self, formula, *, fit, against=0.9, ppm, mono=True):
        ion_formula, _ = ion(formula, "[M-H]-")
        return Rival(
            formula=formula,
            ion_formula=ion_formula,
            fit=fit,
            against=against,
            mz_error_ppm=ppm,
            monoisotopic=mono,
            placed=True,
            record="rival_set",
        )

    def test_a_tied_alternative_always_an_untied_one_inside_the_window(self):
        level, _ = spaces()
        acid = row("C3H4O4")
        rivals = [
            self.rival("C6H10O4", fit=0.89, ppm=5.0),
            self.rival("C7H12O4", fit=0.2, ppm=1.0),
            self.rival("C8H14O4", fit=0.2, ppm=5.0),
            self.rival("C9H16O4", fit=0.2, ppm=1.1, mono=False),
        ]
        with patch.object(LC, "shortlist", return_value=(rivals, 0)):
            fact = LC.row_competitors(
                acid,
                # A probe's own reading, and one of an alternative's ion.
                [
                    probe_of("C5H8O4", "[M-H]-", ppm=0.9),
                    probe_of("C7H12O4", "[M-H]-", ppm=1.0),
                ],
                window=(0.7, 1.3),
                level=level,
                shadow=None,
                space=("level", level, None),
                isotopes=set(),
                channel="[M-H]-",
            )
        by = {item["readings"][0]["formula"]: item for item in fact["competitors"]}
        assert set(by) == {"C5H8O4", "C6H10O4", "C7H12O4", "C9H16O4"}
        assert by["C7H12O4"]["sources"] == ["window", "alternative"]
        assert by["C6H10O4"]["sources"] == ["alternative"] and by["C6H10O4"]["tied"]
        assert by["C7H12O4"]["tied"] is False
        assert by["C9H16O4"]["sources"] == ["isotope_line"]
        assert fact["alternatives_measured"] is True
        # What a batch peak takes of the row: these three, and no probe's.
        assert [item["reading"]["formula"] for item in fact["joins"]] == [
            "C7H12O4",
            "C9H16O4",
            "C6H10O4",
        ]
        assert fact["joins"][0]["sources"] == ["alternative"]

    def test_an_alternative_outside_every_space_is_listed_not_counted(self):
        level, _ = spaces()
        rivals = [self.rival("C6H5ClO", fit=0.89, ppm=1.0)]
        with patch.object(LC, "shortlist", return_value=(rivals, 0)):
            fact = LC.row_competitors(
                row("C3H4O4"),
                [probe_of("C6H5ClO", "[M-H]-", ppm=1.0)],
                window=(0.7, 1.3),
                level=level,
                shadow=None,
                space=("level", level, None),
                isotopes=set(),
                channel="[M-H]-",
            )
        # A probe's reading outside the space is not listed; the engine's is.
        assert fact["competitors_total"] == 0
        assert fact["not_counted"][0]["why"] == "outside_space"
        assert fact["not_counted"][0]["sources"] == ["alternative"]

    def test_an_unmeasured_shortlist_adds_no_alternative(self):
        level, _ = spaces()
        with patch.object(LC, "shortlist", return_value=(None, 0)):
            fact = LC.row_competitors(
                row("C3H4O4"),
                [],
                window=(0.7, 1.3),
                level=level,
                shadow=None,
                space=("level", level, None),
                isotopes=set(),
                channel="[M-H]-",
            )
        assert fact["alternatives_measured"] is False

    def test_another_readings_line_at_half_the_peaks_height_competes(self):
        owner = row("C10H16O5", "m-no3", row_id="o", peak="po")
        owner["provenance"][PREDICTED_ENVELOPE] = {
            "lines": [
                {
                    "line": "13C",
                    "state": "found",
                    "peak_id": "p1",
                    "predicted_share": 0.6,
                },
                {
                    "line": "18O",
                    "state": "found",
                    "peak_id": "p2",
                    "predicted_share": 0.4,
                },
            ]
        }
        first = row("C3H4O4", peak="p1", row_id="a")
        second = row("C3H4O4", peak="p2", row_id="b")
        LC.record_level_space(
            [owner, first, second],
            notation_by_id=NOTATIONS,
            resolved=resolved(),
            window=WINDOW,
        )
        lines = first["provenance"][PEAK_FACTS][COMPETITORS]["competitors"]
        assert [item["ion"] for item in lines] == ["13C line of C10H16NO8-"]
        assert lines[0]["sources"] == ["isotope_line"]
        assert lines[0]["predicted_share_of_peak"] == 0.6
        assert second["provenance"][PEAK_FACTS][COMPETITORS]["competitors"] == []


class TestTheSetters:
    @pytest.mark.parametrize(
        ("formula", "mechanism", "provenance", "named", "setters"),
        [
            (
                "C10H16O5",
                "m-no3",
                {"plausibility": 0.05},
                False,
                ("plausibility_floor",),
            ),
            ("C2H2O8", "m-h", {}, False, ("oxygen_lattice",)),
            ("C2H2O8", "m-h", {}, True, ()),
            ("H2O2S", "m-h", {}, False, ("carbon_free",)),
            ("C10H16", "m-no3", {}, False, ("oxygen_free_cluster",)),
            ("C10H16", "m-no3", {}, True, ("oxygen_free_cluster",)),
            ("C10H16O5", "m-no3", {"mass_z": 6.5}, False, ("off_calibration",)),
            (
                "C10H16O5",
                "m-no3",
                {"mass_gate": {"mass_z": -7.0}},
                False,
                ("off_calibration",),
            ),
            ("C10H16O5", "m-no3", {"mass_z": 5.9}, False, ()),
            # MAS-1708's refuted ladder, a test of the spectrum no list spares,
            # of a fluorine count in doubt: no perfluorocarboxylic acid's.
            (
                "C6H8F4O2",
                "m-h",
                {PEAK_FACTS: in_doubt("13c_line")},
                False,
                ("refuted_cf2_ladder",),
            ),
            (
                "C6H8F4O2",
                "m-h",
                {PEAK_FACTS: in_doubt("alias_twin")},
                True,
                ("refuted_cf2_ladder",),
            ),
            ("C6H8F4O2", "m-h", {PEAK_FACTS: in_doubt(None)}, False, ()),
            ("C4HF7O2", "m-h", {PEAK_FACTS: in_doubt("13c_line")}, False, ()),
        ],
    )
    def test_each_setter_names_a_reading(
        self, formula, mechanism, provenance, named, setters
    ):
        reading = row(formula, mechanism, **provenance)
        if named:
            reading["provenance"]["reference_identities"] = [{"name": "listed"}]
        assert LC.setters_of(reading, NOTATIONS[mechanism]) == setters
        if "plausibility" not in provenance:
            assert "plausibility_floor" not in LC.setters_of(
                reading, NOTATIONS[mechanism]
            )

    def test_a_named_reading_counts_as_no_family_evidence(self):
        readings = LC.readings_of([row("C6H5ClO", evidence=0.9, mass_z=7.0)], NOTATIONS)
        assert readings[0].setters == ("off_calibration",)
        assert file_families(readings)["Cl"]["evidence"] is None

    def test_a_refuted_ladder_breaks_the_cf2_chain(self):
        chain = [
            row(formula, peak=f"p{n}", row_id=f"r{n}", evidence=0.9)
            for n, formula in enumerate(["C6H8F4O2", "C7H8F6O2", "C8H8F8O2"])
        ]
        fluorine = file_families(LC.readings_of(chain, NOTATIONS))["F"]
        assert fluorine["evidence"] == "chain"
        chain[1]["provenance"][PEAK_FACTS] = in_doubt("13c_line")
        fluorine = file_families(LC.readings_of(chain, NOTATIONS))["F"]
        assert fluorine["evidence"] is None
        assert [item["row"] for item in fluorine["assigned"]] == ["r0", "r2"]


class TestTheOwnLineOpening:
    def space(self):
        return build_spaces(
            P.resolve_element_ranges(P.UR, URONIUM),
            URONIUM.ratio_windows(),
            families=[],
            opened=[],
            positive=True,
        )[0]

    def chloro(self, formula="C6H5ClO", lines=(), **kw):
        reading = row(formula, "m-h+", ppm=0.1)
        reading["provenance"][PREDICTED_ENVELOPE] = {"lines": list(lines)}
        return reading

    def line(self, label, state="found", error=0.05):
        entry = {"line": label, "state": state, "predicted_share": 0.3}
        if state == "found":
            entry["abundance_error"] = error
        return entry

    def opened(self, reading, profile="UR", instrument="orbi", channel="[M+H]+"):
        return LC.own_line_open(
            reading, self.space(), channel, profile=profile, instrument_type=instrument
        )

    def test_its_own_37cl_line_in_band_opens_chlorine(self):
        found = self.opened(self.chloro(lines=[self.line("37Cl")]))
        assert found["opened"] is True and found["option"] == "own_line_open"
        assert found["lines"] == {"Cl": {"line": "37Cl", "count": 1, "verified_to": 1}}
        assert found["elements"] == {"Cl": 1}

    def test_a_line_off_its_height_keeps_it_shut(self):
        found = self.opened(self.chloro(lines=[self.line("37Cl", error=-0.6)]))
        assert found == {
            "elements": {"Cl": 1},
            "option": "own_line_open",
            "anchor_shift_da": found["anchor_shift_da"],
            "opened": False,
            "closed": "Cl: own 37Cl line not in band",
        }

    def test_an_untestable_own_line_keeps_it_shut(self):
        found = self.opened(self.chloro(lines=[self.line("37Cl", state="untestable")]))
        assert found["closed"] == "Cl: own 37Cl line not testable"

    def test_the_count_rule_a_testable_count_line_out_of_band_shuts_it(self):
        found = self.opened(
            self.chloro(
                "C6H4Cl2O",
                lines=[self.line("37Cl"), self.line("37Cl2", state="absent")],
            )
        )
        assert found["closed"] == "Cl2: own 37Cl2 line testable but not in band"

    def test_a_count_line_not_asked_leaves_the_count_unverified(self):
        found = self.opened(self.chloro("C6H4Cl2O", lines=[self.line("37Cl")]))
        assert found["opened"] is True
        assert found["lines"]["Cl"] == {
            "line": "37Cl",
            "count": 2,
            "verified_to": 1,
            "unverified": "37Cl2 not testable",
        }
        both = self.opened(
            self.chloro("C6H4Cl2O", lines=[self.line("37Cl"), self.line("37Cl2")])
        )
        assert both["lines"]["Cl"]["verified_to"] == 2

    def test_bromine_opens_under_its_own_option(self):
        found = self.opened(self.chloro("C6H5BrO", lines=[self.line("81Br")]))
        assert found["opened"] is True and found["option"] == "br_own_line_open"

    def test_past_the_ceiling_or_through_its_channel_it_stays_shut(self):
        assert self.opened(self.chloro("C6H2Cl4O"))["closed"] == (
            "Cl4 over the gated family's ceiling (Cl<=3)"
        )
        assert (
            self.opened(self.chloro(lines=[self.line("37Cl")]), channel="[M+Cl]-")[
                "closed"
            ]
            == "Cl: the adduct supplies it"
        )

    def test_a_peak_off_its_mono_line_opens_nothing(self):
        reading = self.chloro(lines=[self.line("37Cl")])
        reading["mz_error_ppm"] = 2e4
        assert self.opened(reading)["closed"].startswith(
            "committed peak is not the mono line"
        )

    def test_outside_its_runs_it_is_not_asked(self):
        reading = self.chloro(lines=[self.line("37Cl")])
        assert self.opened(reading, instrument="tof") is None
        assert self.opened(reading, profile="NO3") is None
        assert self.opened(row("C6H10O5", "m-h+")) is None

    @pytest.mark.parametrize("formula", ["C6H5ClO", "C6H4ClO"])
    def test_a_listed_formula_is_in_the_space_and_asks_nothing(self, formula):
        # A listed radical too, as the row levelled.
        reading = self.chloro(formula, lines=[self.line("37Cl")])
        listed = build_spaces(
            P.resolve_element_ranges(P.UR, URONIUM),
            URONIUM.ratio_windows(),
            families=[],
            opened=[],
            curated=[formula],
            positive=True,
        )[0]
        found = LC.own_line_open(
            reading, listed, "[M+H]+", profile="UR", instrument_type="orbi"
        )
        assert found is None

    def test_the_level_stage_records_it_on_the_row(self):
        reading = self.chloro(lines=[self.line("37Cl")])
        record = LC.record_level_space(
            [reading],
            notation_by_id=NOTATIONS,
            resolved=resolved(P.UR, URONIUM),
            window=WINDOW,
            instrument_type="orbi",
        )
        assert reading["provenance"][PEAK_FACTS][OWN_LINE_OPEN]["opened"] is True
        assert record["own_line_opened"] == 1


class TestTheBatch:
    def sample(self, families, **kw):
        return {
            "base": BASE,
            "context": "ambient-air",
            "profile": "NO3",
            "families": families,
            "channels": ["[M+NO3]-", "[M-H]-"],
            "profile_channels": ["[M+NO3]-", "[M-H]-"],
            **kw,
        }

    def test_the_batchs_families_open_on_two_samples_evidence(self):
        lined = file_families([Reading("C6H5ClO", "[M-H]-", lines=frozenset({"37Cl"}))])
        bare = file_families([Reading("C6H5ClO", "[M-H]-")])
        space = LC.batch_level_space(
            {"a": self.sample(lined), "b": self.sample(bare), "c": None}
        )
        assert space["open"] == [] and space["unevidenced"] == ["Cl"]
        assert space["samples"] == 2
        space = LC.batch_level_space({"a": self.sample(lined), "b": self.sample(lined)})
        assert space["open"] == ["Cl"]
        assert LC.batch_level_space({"a": {"families": {}}}) is None

    def test_a_batch_peaks_competitors_are_the_union_of_its_windows(self):
        record = LC.batch_level_space({"a": self.sample({}), "b": self.sample({})})
        _, exact = ion("C3H4O4", "[M-H]-")
        pooled = exact * (1 + 1e-6)
        batch = {
            "run_window": {"mu_ppm": 1.0, "sigma_ppm": 0.1},
            "windows": {
                "a": {"mu_ppm": 1.0, "sigma_ppm": 0.1},
                "b": {"mu_ppm": 4.0, "sigma_ppm": 0.1},
            },
        }
        alternative = [
            {
                "ion": "C6H9O4-",
                "reading": {"formula": "C6H10O4", "mechanism": None},
                "sources": ["alternative"],
                "ppm": 1.1,
            },
            {
                "ion": "37Cl line of C6H4ClO-",
                "reading": {"formula": "C6H5ClO", "mechanism": None},
                "sources": ["isotope_line"],
            },
            {
                "ion": "C5H9O3-",
                "reading": {"formula": "C5H10O3", "mechanism": "[M-H]-"},
                "sources": ["window"],
                "ppm": 1.0,
            },
        ]
        peaks = [
            {
                "batch_peak_id": "bp1",
                "ion_formula": "C3H3O4-",
                "formula": "C3H4O4",
                "pooled_mz": pooled,
                "member_mz": {"a": pooled, "b": pooled},
            },
            {
                "batch_peak_id": "bp2",
                "ion_formula": "C3H3O4-",
                "formula": "C3H4O4",
                "pooled_mz": pooled,
                "member_mz": {"z": pooled},
            },
        ]
        found = LC.batch_peak_competitors(peaks, batch, record, {"bp1": [alternative]})
        fact = found["bp1"]
        assert fact["windows"] == 3 and fact["space"] == "level"
        # The members' alternative and isotope line join; a member's own
        # window probe is the batch's to make.
        assert entry_formulas(fact, "competitors") == {"C6H10O4", "C6H5ClO"}
        lines = [item for item in fact["competitors"] if "line of" in item["ion"]]
        # A line counts as it is, whatever its owner's elements.
        assert lines[0]["ion"] == "37Cl line of C6H4ClO-"
        # The second peak's only window is the run's.
        assert found["bp2"]["windows"] == 1
        no_run = {**batch, "run_window": None}
        assert "bp2" not in LC.batch_peak_competitors(peaks, no_run, record)
        assert LC.batch_peak_competitors(peaks, batch, None) == {}

    def test_a_probe_finds_an_ion_in_a_members_window_only(self):
        record = LC.batch_level_space({"a": self.sample({})})
        _, exact = ion("C3H4O4", "[M-H]-")
        batch = {
            "run_window": {"mu_ppm": -5.0, "sigma_ppm": 0.1},
            "windows": {"a": {"mu_ppm": 1.0, "sigma_ppm": 0.1}},
        }
        # Its own ion lies in the member's window, not the run's: the other
        # reading of it is the committed ion, so none is listed.
        peak = {
            "batch_peak_id": "bp",
            "ion_formula": "C7H11O3-",
            "formula": "C7H12O3",
            "pooled_mz": exact * (1 + 1e-6),
            "member_mz": {"a": exact * (1 + 1e-6)},
        }
        fact = LC.batch_peak_competitors([peak], batch, record)["bp"]
        assert entry_formulas(fact, "competitors") == {"C3H4O4"}
        batch["windows"]["a"] = {"mu_ppm": 4.0, "sigma_ppm": 0.1}
        fact = LC.batch_peak_competitors([peak], batch, record)["bp"]
        assert fact["competitors_total"] == 0

    def test_a_sample_with_no_record_is_still_one_of_the_batchs_files(self):
        # One sample of four recorded its space, with a chlorine line: one
        # file's evidence, which opens no family in a batch of four.
        lined = file_families([Reading("C6H5ClO", "[M-H]-", lines=frozenset({"37Cl"}))])
        space = LC.batch_level_space(
            {"a": self.sample(lined), "b": None, "c": None, "d": {"families": {}}}
        )
        assert space["min_files"] == 2 and space["open"] == []
        assert space["dropped"] == ["Cl"]
        assert (space["samples"], space["unrecorded"]) == (1, 3)
        # Only a batch of one sample is a one-file source.
        space = LC.batch_level_space({"a": self.sample(lined)})
        assert space["min_files"] == 1 and space["open"] == ["Cl"]

    def batch_at(self, ion_formula_mz: float) -> tuple[dict, float]:
        pooled = ion_formula_mz * (1 + 1e-6)
        batch = {
            "run_window": {"mu_ppm": 1.0, "sigma_ppm": 0.1},
            "windows": {"a": {"mu_ppm": 1.0, "sigma_ppm": 0.1}},
        }
        return batch, pooled

    def test_the_batchs_space_takes_its_samples_curated_formulas(self):
        # Each sample's run read one list formula: a phosphorus and an
        # iodine one, elements no family opens.
        recorded = {}
        for sample, listed in (("a", "C2H7O4P"), ("b", "C2H5IO2")):
            recorded[sample] = LC.record_level_space(
                [row("C3H4O4")],
                notation_by_id=NOTATIONS,
                resolved=resolved(),
                window=WINDOW,
                listed_formulas=[listed],
            )
        record = LC.batch_level_space(recorded)
        assert record["curated_formulas"] == ["C2H5IO2", "C2H7O4P"]
        assert record["curated"] == 2
        level, _ = LC.batch_spaces(record)
        assert level.admits(counts_of("C2H5IO2"), "C2H5IO2")
        # A member's curated join counts at its batch peak, as on its row ...
        joins = [
            {
                "ion": ion("C2H5IO2", "[M-H]-")[0],
                "reading": {"formula": "C2H5IO2", "mechanism": "[M-H]-"},
                "sources": ["curated"],
                "ppm": 1.1,
            }
        ]
        ion_formula, exact = ion("C2H7O4P", "[M-H]-")
        batch, pooled = self.batch_at(exact)
        peak = {
            "batch_peak_id": "bp",
            "ion_formula": "C3H3O4-",
            "formula": "C3H4O4",
            "channel": "[M-H]-",
            "pooled_mz": pooled,
            "member_mz": {"a": pooled},
        }
        fact = LC.batch_peak_competitors([peak], batch, record, {"bp": [joins]})["bp"]
        by = {item["ion"]: item for item in fact["competitors"]}
        assert by[joins[0]["ion"]]["sources"] == ["curated"]
        # ... and the batch's probe finds a curated ion in its windows itself.
        assert by[ion_formula]["sources"] == ["curated"]
        assert by[ion_formula]["readings"] == [
            {"formula": "C2H7O4P", "mechanism": "[M-H]-"}
        ]

    def test_a_batch_peak_keeps_its_probes_through_the_profiles_channels_and_its_own(
        self,
    ):
        # The samples committed through [M-H]- too; the profile's channel is
        # the cluster alone.
        sample = self.sample({}, profile_channels=["[M+NO3]-"])
        record = LC.batch_level_space({"a": sample, "b": sample})
        assert record["channels"] == ["[M+NO3]-", "[M-H]-"]
        _, exact = ion("C10H16O7", "[M+NO3]-")
        batch = {
            "run_window": {"mu_ppm": 0.0, "sigma_ppm": 3.0},
            "windows": {"a": {"mu_ppm": 0.0, "sigma_ppm": 3.0}},
        }

        def channels(formula: str, channel: str) -> set[str]:
            peak = {
                "batch_peak_id": "bp",
                "ion_formula": ion(formula, channel)[0],
                "formula": formula,
                "channel": channel,
                "pooled_mz": exact,
                "member_mz": {"a": exact},
            }
            fact = LC.batch_peak_competitors([peak], batch, record)["bp"]
            assert fact["channel"] == channel
            return {
                reading["mechanism"]
                for listed in ("competitors", "not_counted", "kept_out")
                for item in fact[listed]
                for reading in item["readings"]
            }

        # Read through the cluster, it keeps the cluster's readings alone ...
        assert channels("C10H16O7", "[M+NO3]-") == {"[M+NO3]-"}
        # ... and the same ion read through [M-H]- keeps that channel's too.
        assert "[M-H]-" in channels("C10H17NO10", "[M-H]-")

    def test_a_batch_peak_another_channel_reaches_is_not_widened(self):
        sample = LC.record_level_space(
            [row("C3H4O4", "m-no3")],
            notation_by_id=NOTATIONS,
            resolved=resolved(P.NO3),
            window=WINDOW,
        )
        record = LC.batch_level_space({"a": sample, "b": sample})
        batch = {"run_window": {"mu_ppm": 0.0, "sigma_ppm": 0.3}, "windows": {}}

        def fact(formula: str, channel: str) -> dict:
            ion_formula, exact = ion(formula, channel)
            peak = {
                "batch_peak_id": "bp",
                "ion_formula": ion_formula,
                "formula": formula,
                "channel": channel,
                "pooled_mz": exact,
                "member_mz": {},
            }
            return LC.batch_peak_competitors([peak], batch, record)["bp"]

        reached = fact("C3H5NO7", "[M-H]-")
        assert reached["space"] == "level" and "widened" not in reached
        assert fact("C4H6O7", "[M+NO3]-")["widened"]["accepts"] == ["O/C"]

    def two_modes(self) -> dict[str, dict | None]:
        """A nitrate sample and a uronium one, as their runs record them, each
        with a sulfur reading whose own 34S line it committed."""
        recorded: dict[str, dict | None] = {}
        for sample, chosen, formula, channel in (
            ("a", resolved(P.NO3, AIR), "C3H4O4", "m-h"),
            ("c", resolved(P.UR, URONIUM), "C6H10O5", "m-h+"),
        ):
            recorded[sample] = LC.record_level_space(
                [row(formula, channel)],
                notation_by_id=NOTATIONS,
                resolved=chosen,
                window=WINDOW,
            )
        lined = {
            "a": Reading("C2H6O4S", "[M-H]-", lines=frozenset({"34S"})),
            "c": Reading("C2H6O4S", "[M+H]+", lines=frozenset({"34S"})),
        }
        for sample, reading in lined.items():
            recorded[sample]["families"] = file_families([reading])
        return recorded

    def test_each_ionization_mode_is_voted_over_its_own_samples(self):
        recorded = {**self.two_modes(), "b": None, "d": None, "z": None}
        mode_of = {"a": "neg", "b": "neg", "c": "pos", "d": "pos", "z": "other"}
        # One space over the whole batch would hear sulfur from two files.
        assert LC.batch_level_space(recorded)["open"] == ["S"]
        spaces = LC.batch_level_spaces(recorded, mode_of)
        # A mode none of whose samples recorded a space has none.
        assert set(spaces) == {"neg", "pos"}
        neg, pos = spaces["neg"], spaces["pos"]
        assert (neg["ionization_mode_id"], pos["ionization_mode_id"]) == ("neg", "pos")
        # Each mode names its own profile, polarity and channels ...
        assert (neg["profile"], neg["positive"]) == ("NO3", False)
        assert (pos["profile"], pos["positive"]) == (P.UR.name, True)
        assert all(channel.endswith("-") for channel in neg["channels"])
        assert all(channel.endswith("+") for channel in pos["channels"])
        assert (
            neg["base"] == BASE
            and pos["base"] == resolved(P.UR, URONIUM).element_ranges
        )
        # ... and only its samples are its files: one of two holds sulfur.
        for space in (neg, pos):
            assert (space["samples"], space["unrecorded"]) == (1, 1)
            assert space["open"] == [] and space["dropped"] == ["S"]

    def test_a_batch_peak_is_levelled_in_its_own_modes_space(self):
        from mascope_backend.api.new.peak_assignments.batch_window import (
            peak_records,
        )

        recorded = self.two_modes()
        spaces = LC.batch_level_spaces(recorded, {"a": "neg", "c": "pos"})
        # One ion read through each polarity's channel.
        readings = {
            "neg": ("C20H32O10", "[M+NO3]-", "m-no3"),
            "pos": ("C20H32O10", "[M+H]+", "m-h+"),
            "other": ("C20H32O10", "[M+NO3]-", "m-no3"),
        }
        anchors, member_mz = [], {}
        for mode, (formula, channel, mechanism) in readings.items():
            ion_formula, exact = ion(formula, channel)
            anchors.append(
                SimpleNamespace(
                    batch_peak_id=f"bp-{mode}",
                    consensus_ion_formula=ion_formula,
                    consensus_formula=formula,
                    consensus_role=None,
                    isotopologue_of=None,
                    ionization_mode_id=mode,
                    ionization_mechanism_id=mechanism,
                )
            )
            member_mz[f"bp-{mode}"] = {"a": exact * (1 + 1e-6)}
        batch = {
            "run_window": {"mu_ppm": 1.0, "sigma_ppm": 1.0},
            "windows": {"a": {"mu_ppm": 1.0, "sigma_ppm": 1.0}},
        }
        records = peak_records(
            anchors,
            member_mz,
            dict.fromkeys(readings, batch),
            "run",
            spaces,
            channels=NOTATIONS,
        )

        def signs(fact: dict) -> set[str]:
            return {
                (reading["mechanism"] or "?")[-1]
                for listed in ("competitors", "not_counted", "kept_out")
                for item in fact[listed]
                for reading in item["readings"]
            }

        neg = records["bp-neg"][LC.BATCH_COMPETITORS]
        pos = records["bp-pos"][LC.BATCH_COMPETITORS]
        # Each keeps its own mode's readings alone ...
        assert signs(neg) == {"-"} and neg["channel"] == "[M+NO3]-"
        assert signs(pos) == {"+"} and pos["channel"] == "[M+H]+"
        # ... where one space of the whole batch, the nitrate sample's, lets
        # the uronium sample's channels reach the nitrate-run peak.
        mixed = LC.batch_peak_competitors(
            [
                {
                    **records["bp-neg"],
                    "batch_peak_id": "bp-neg",
                    "channel": "[M+NO3]-",
                    "member_mz": member_mz["bp-neg"],
                }
            ],
            batch,
            LC.batch_level_space(recorded),
        )["bp-neg"]
        assert signs(mixed) == {"-", "+"}
        # A peak of a mode no sample recorded a space for records none.
        assert LC.BATCH_COMPETITORS not in records["bp-other"]
        assert "pooled_mz" in records["bp-other"]

    def test_the_steps_message_names_each_modes_families(self):
        from mascope_backend.api.new.peak_assignments.batch_window import (
            _level_message,
        )

        assert _level_message([], 0) == "; no sample recorded a level space"
        one = _level_message([{"open": ["Br"]}], 3)
        assert one == "; level space Br, competitors on 3 batch peaks"
        two = _level_message([{"open": ["Br"]}, {"open": []}], 5)
        assert two == (
            "; level spaces of 2 ionization modes Br | without a family, "
            "competitors on 5 batch peaks"
        )
