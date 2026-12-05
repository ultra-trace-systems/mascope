"""Second channels that are isotope lines of one other neutral (MAS-1494).

C7H12O8 and hexamethylcyclotrisiloxane (D3, C6H18O3Si3) with one 30Si weigh
the same, so on a uronium source a search can read D3's 30Si line as C7H12O8
through protonation and through urea alike. The two rows are no support for
each other. The envelopes are the real ones.
"""

from __future__ import annotations

from dataclasses import replace

import pandas as pd
import pytest

from mascope_backend.api.new.peak_assignments import judging_loop
from mascope_backend.api.new.peak_assignments.cross_channel import (
    REASON_AMBIGUOUS_ADDUCT,
    SAME_ION_SETTLED,
    read_cross_channel,
)
from mascope_backend.api.new.peak_assignments.engine import (
    SampleMassAccuracy,
    cap_second_channel,
)
from mascope_backend.api.new.peak_assignments.judging_loop import Judging
from mascope_backend.api.new.peak_assignments.line_reading import (
    LINE_FOUND,
    LINE_UNTESTABLE,
    UNTESTABLE_OWNER,
)
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.rival_set import (
    RivalFrames,
    SeededFrame,
)
from mascope_backend.api.new.peak_assignments.shared_lines import (
    line_owners,
    mark_shared_lines,
)
from mascope_backend.api.new.peak_assignments.tiering import (
    REASON_NO_LINE_READ,
    REASON_UNREAD_LINE,
    LineGate,
    apply_tiering,
    ask_absent_line,
    context_prior_reason,
    expected_lines,
    predicted_envelope,
    separated_partners,
)
from mascope_backend.api.new.peak_assignments.uncounted_partners import (
    REASON_SHARED_LINES,
    UNCOUNTED_PARTNERS,
)
from mascope_tools.composition import profiles as presets
from mascope_tools.composition.envelope_tolerance import EnvelopeTolerance
from mascope_tools.composition.measurement_model import MeasurementModel


D3, COMPOUND = "C6H18O3Si3", "C7H12O8"
MODEL = MeasurementModel.v1(SampleMassAccuracy(), 0.3)
NOTATIONS = {"im-h": "[M+H]+", "im-urea": "[M+CH5N2O]+", "im-na": "[M+Na]+"}
IONS = {
    (D3, "im-h"): "C6H19O3Si3+",
    (D3, "im-urea"): "C7H23N2O4Si3+",
    (COMPOUND, "im-h"): "C7H13O8+",
    (COMPOUND, "im-urea"): "C8H17N2O9+",
    (COMPOUND, "im-na"): "C7H12NaO8+",
    ("C10H9NO5", "im-h"): "C10H10NO5+",
}
FLOOR = 0.01


def silicon_line(mechanism: str) -> tuple[float, float, float]:
    """D3's own m/z through a channel, its 30Si line's, and that line's share."""
    mzs, shares, labels = predicted_envelope(IONS[D3, mechanism], FLOOR, None)
    index = list(labels).index("30Si")
    return float(mzs[0]), float(mzs[index]), float(shares[index])


def row(row_id: str, formula: str, mechanism: str, mz: float, height: float, **fields):
    return {
        "peak_assignment_id": row_id,
        "sample_peak_id": f"peak-{row_id}",
        "sample_peak_mz": mz,
        "sample_peak_intensity": height,
        "role": "M0",
        "source": "untargeted",
        "assigned_formula": formula,
        "ion_formula": IONS[formula, mechanism],
        "ionization_mechanism_id": mechanism,
        "isotope_label": "M0",
        "fit_score": 0.95,
        "mz_error_ppm": 0.0,
        "tier": "assigned",
        "alternatives": [],
        "provenance": {"evidence": 0.95, "plausibility": 1.0},
        **fields,
    }


def ledger(**owner) -> list[dict]:
    """D3 through both channels, and its 30Si line read as C7H12O8 in each."""
    rows = []
    for mechanism, height in (("im-h", 1.0e6), ("im-urea", 2.0e6)):
        own_mz, line_mz, share = silicon_line(mechanism)
        rows += [
            row(f"d3-{mechanism}", D3, mechanism, own_mz, height, **owner),
            row(f"c7-{mechanism}", COMPOUND, mechanism, line_mz, height * share),
        ]
    return rows


def frame(*lines: tuple[str, str, str]) -> RivalFrames:
    """The frames of a run: each D3 ion's own line, and those of its isotope
    lines the gate kept, as ``(mechanism, peak, isotope)``."""
    records, seeds = [], {}
    for mechanism in ("im-h", "im-urea"):
        seeds[D3, mechanism] = mechanism
        own_mz, line_mz, share = silicon_line(mechanism)
        kept = [peak for kept_by, peak in lines if kept_by == mechanism]
        for isotope, peak, mz, abundance in [
            ("M0", f"peak-d3-{mechanism}", own_mz, 1.0),
            *(("30Si", peak, line_mz, share) for peak in kept),
        ]:
            records.append(
                {
                    "target_ion_id": mechanism,
                    "target_isotope_id": f"{mechanism}-{isotope}-{peak}",
                    "target_ion_formula": IONS[D3, mechanism],
                    "mz": mz,
                    "relative_abundance": abundance,
                    "sample_peak_id": peak,
                    "sample_peak_intensity": 100.0,
                    "match_mz_error": 0.1,
                    "match_score": 0.01,
                }
            )
    return RivalFrames(None, (SeededFrame(pd.DataFrame(records), seeds),), base=MODEL)


#: The gate kept D3's 30Si line on both of the compound's peaks.
BOTH = (("im-h", "peak-c7-im-h"), ("im-urea", "peak-c7-im-urea"))


def spectrum(rows: list[dict], *, widths=None, beside: tuple = ()) -> SpectrumLines:
    peaks = [
        (r["sample_peak_id"], r["sample_peak_mz"], r["sample_peak_intensity"])
        for r in rows
    ] + list(beside)
    ids, mzs, heights = zip(*peaks, strict=True)
    return SpectrumLines(
        list(ids), list(mzs), list(heights), [h / 1.0e3 for h in heights], widths
    )


def gate() -> LineGate:
    return LineGate.at(
        mz_tolerance_ppm=3.0,
        abundance_floor=FLOOR,
        envelope_tolerance=None,
        instrument_type="orbi",
    )


def mark(rows: list[dict], frames: RivalFrames | None = None, **kwargs) -> dict:
    settings = {
        "frames": frames if frames is not None else frame(*BOTH),
        "spectrum": spectrum(rows),
        "gate": gate(),
        "notation_by_id": NOTATIONS,
        **kwargs,
    }
    return {"rows": len(mark_shared_lines(rows, **settings))}


def by_id(rows: list[dict]) -> dict[str, dict]:
    return {r["peak_assignment_id"]: r for r in rows}


def left_out(rows: list[dict]) -> dict[str, list[str]]:
    """The partners each row does not count, by row."""
    return {
        r["peak_assignment_id"]: [
            entry["partner_peak_assignment_id"]
            for entry in r["provenance"][UNCOUNTED_PARTNERS]
        ]
        for r in rows
        if UNCOUNTED_PARTNERS in r["provenance"]
    }


PAIR = {"c7-im-h": ["c7-im-urea"], "c7-im-urea": ["c7-im-h"]}


class TestWhichPartnersARowDoesNotCount:
    def test_two_rows_on_one_neutrals_lines_stop_counting_each_other(self):
        rows = ledger()
        assert mark(rows) == {"rows": 2}
        # D3's own two rows still count each other.
        assert left_out(rows) == PAIR

    def test_the_record_names_the_owner_and_both_lines(self):
        rows = ledger()
        mark(rows)
        found = by_id(rows)
        [entry] = found["c7-im-h"]["provenance"][UNCOUNTED_PARTNERS]
        assert entry == {
            "via": "[M+CH5N2O]+",
            "partner_peak_assignment_id": "c7-im-urea",
            "partner_mz": found["c7-im-urea"]["sample_peak_mz"],
            "owner": D3,
            "line": {
                "label": "30Si",
                "owner_peak_assignment_id": "d3-im-h",
                "owner_mz": found["d3-im-h"]["sample_peak_mz"],
            },
            "partner_line": {
                "label": "30Si",
                "owner_peak_assignment_id": "d3-im-urea",
                "owner_mz": found["d3-im-urea"]["sample_peak_mz"],
            },
        }

    @pytest.mark.parametrize("tier", ["assigned", "candidate", "below_assignability"])
    def test_the_owner_may_be_at_any_tier(self, tier):
        rows = ledger(tier=tier)
        mark(rows)
        assert left_out(rows) == PAIR

    @pytest.mark.parametrize("kept", [(), BOTH[:1], BOTH[1:]])
    def test_a_line_found_and_not_kept_does_not_count(self, kept):
        rows = ledger()
        assert mark(rows, frame(*kept)) == {"rows": 0}
        assert left_out(rows) == {}

    def test_a_line_kept_and_not_found_does_not_count(self):
        # A taller peak in the window is the one the reader finds.
        rows = ledger()
        line = by_id(rows)["c7-im-h"]
        beside = ("peak-taller", line["sample_peak_mz"] * (1 + 1e-6), 9.0e6)
        mark(rows, spectrum=spectrum(rows, beside=(beside,)))
        assert left_out(rows) == {}

    def test_lines_of_two_different_neutrals_do_not_count(self):
        # The urea peak's owner is another neutral, so the two matches are
        # two coincidences.
        rows = ledger()
        by_id(rows)["d3-im-urea"]["assigned_formula"] = "C6H20O4Si3"
        mark(rows)
        assert left_out(rows) == {}

    def test_a_line_of_the_neutral_itself_does_not_count(self):
        # Case B, which is not built: both owners read as the row's neutral.
        rows = ledger()
        for owner in ("d3-im-h", "d3-im-urea"):
            by_id(rows)[owner]["assigned_formula"] = COMPOUND
        mark(rows)
        assert left_out(rows) == {}

    def test_two_peaks_of_one_channel_are_no_second_channel_to_stop(self):
        rows = ledger()
        by_id(rows)["c7-im-urea"]["ionization_mechanism_id"] = "im-h"
        third = row("c7-na", COMPOUND, "im-na", 247.0424, 5.0e4)
        mark([*rows, third])
        assert left_out([*rows, third]) == {}

    def test_two_rows_through_given_channels_still_count_each_other_out(self):
        rows = ledger()
        mark(rows, given_channels=frozenset({"[M+H]+", "[M+CH5N2O]+"}))
        assert left_out(rows) == PAIR

    def test_the_gates_kept_line_is_not_the_owners_own_line(self):
        # A frame that reads an ion's own line on the compound's peaks: the
        # owner is another reading of that mass, not one whose isotope it is.
        rows = ledger()
        frames = frame(*BOTH)
        kept = frames.kept_lines()
        assert {peak for peak, ions in kept.items() if ions} == {
            "peak-c7-im-h",
            "peak-c7-im-urea",
        }
        assert mark(rows, frames) == {"rows": 2}

    def test_an_owner_that_names_no_ion_predicts_no_lines(self):
        rows = ledger()
        for owner in ("d3-im-h", "d3-im-urea"):
            by_id(rows)[owner]["ion_formula"] = None
        assert mark(rows) == {"rows": 0}

    def test_an_isotopologue_row_is_no_owner(self):
        rows = ledger(role="iso_child")
        assert mark(rows) == {"rows": 0}

    def test_the_lines_are_read_at_the_files_resolution(self):
        asked = []

        def resolution(mz):
            asked.append(mz)
            return 60000.0

        rows = ledger()
        mark(rows, resolution=resolution)
        assert asked
        assert left_out(rows) == PAIR

    def test_reading_the_lines_writes_nothing_on_the_owner(self):
        rows = ledger()
        mark(rows)
        owner = by_id(rows)["d3-im-h"]["provenance"]
        assert owner == {"evidence": 0.95, "plausibility": 1.0}

    def test_an_artifacts_peak_is_no_line(self):
        rows = ledger()
        mark(rows, artifact_peak_ids=frozenset({"peak-c7-im-h"}))
        assert left_out(rows) == {}

    def test_a_given_channel_is_no_partner_of_the_samples_own_rows(self):
        # The sample's own row counted nothing through it; the given row did.
        rows = ledger()
        mark(rows, given_channels=frozenset({"[M+CH5N2O]+"}))
        assert left_out(rows) == {"c7-im-urea": ["c7-im-h"]}

    @pytest.mark.parametrize("missing", ["frames", "spectrum"])
    def test_without_the_frames_or_the_spectrum_every_partner_counts(self, missing):
        rows = ledger()
        settings = {
            "frames": frame(*BOTH),
            "spectrum": spectrum(rows),
            "gate": gate(),
            "notation_by_id": NOTATIONS,
            missing: None,
        }
        assert mark_shared_lines(rows, **settings) == {}
        assert left_out(rows) == {}


class TestWhatReadsThem:
    """Each reader of a row's second channels, on the rows as marked."""

    def test_the_channel_record_leaves_the_channel_out(self):
        rows = ledger()
        mark(rows)
        summary = read_cross_channel(rows, notation_by_id=NOTATIONS)
        found = by_id(rows)
        for row_id, own in (("c7-im-h", "[M+H]+"), ("c7-im-urea", "[M+CH5N2O]+")):
            record = found[row_id]["provenance"]["cross_channel"]
            assert record["channels"] == [own]
            assert record["corroborated"] is False
            assert record["partner_tier"] is None
        owner = found["d3-im-h"]["provenance"]["cross_channel"]
        assert owner["channels"] == ["[M+CH5N2O]+", "[M+H]+"]
        assert summary["corroborated"] == 2

    def test_another_peak_through_the_channel_keeps_it_counting(self):
        rows = [*ledger(), row("c7-other", COMPOUND, "im-urea", 300.0, 1.0e4)]
        mark(rows)
        read_cross_channel(rows, notation_by_id=NOTATIONS)
        found = by_id(rows)["c7-im-h"]
        assert found["provenance"][UNCOUNTED_PARTNERS]
        assert found["provenance"]["cross_channel"]["channels"] == [
            "[M+CH5N2O]+",
            "[M+H]+",
        ]
        apply_tiering(
            rows, mz_tolerance_ppm=3.0, abundance_floor=FLOOR, notation_by_id=NOTATIONS
        )
        assert REASON_SHARED_LINES not in reasons(found)

    @staticmethod
    def _read_two_ways(marked: bool, *others: dict) -> dict:
        """The compound's protonated row, whose ion also reads as C7H10O7
        through a water cluster."""
        rows = [*ledger(), *others]
        ion = by_id(rows)["c7-im-h"]
        ion["alternatives"] = [
            {
                "assigned_formula": "C7H10O7",
                "ionization_mechanism_id": "im-water",
                "same_ion": True,
            }
        ]
        notations = {**NOTATIONS, "im-water": "[M+H3O]+"}
        if marked:
            mark(rows, notation_by_id=notations)
        read_cross_channel(rows, notation_by_id=notations)
        return ion["provenance"]["cross_channel"]

    def test_it_no_longer_settles_the_ions_other_reading(self):
        assert self._read_two_ways(False)[SAME_ION_SETTLED]["by"] == "second_channel"
        record = self._read_two_ways(True)
        assert record[REASON_AMBIGUOUS_ADDUCT]["alternative"] == "C7H10O7"
        assert SAME_ION_SETTLED not in record

    def test_it_no_longer_outweighs_a_rival_whose_partners_still_count(self):
        # The sample shows the rival too, faintly. The compound's urea peak
        # outweighs it until it stops counting; the rival's partner stays.
        rival = row("rival", COMPOUND, "im-na", 229.03, 1.0e3)
        rival["assigned_formula"] = "C7H10O7"
        assert self._read_two_ways(False, dict(rival))[SAME_ION_SETTLED]["by"] == (
            "partner"
        )
        record = self._read_two_ways(True, dict(rival))
        assert record[REASON_AMBIGUOUS_ADDUCT]["alternative"] == "C7H10O7"

    @pytest.mark.parametrize(
        ("marked", "by", "tier"),
        [(False, "second_channel", "assigned"), (True, None, "candidate")],
    )
    def test_it_lifts_no_secondary_channels_cap(self, marked, by, tier):
        rows = ledger()
        if marked:
            mark(rows)
        cap_second_channel(
            rows,
            notation_by_id=NOTATIONS,
            minor_channels=frozenset({"[M+CH5N2O]+"}),
        )
        found = by_id(rows)
        assert found["c7-im-urea"]["provenance"]["minor_channel"][
            "corroborated_by"
        ] == (by)
        assert found["c7-im-urea"]["tier"] == tier
        # D3 keeps its own partner.
        assert found["d3-im-urea"]["tier"] == "assigned"

    def test_it_is_no_separated_partner(self):
        rows = ledger()
        separations = {r["peak_assignment_id"]: {"separated": True} for r in rows}
        before = separated_partners(rows, separations, NOTATIONS)
        assert before["c7-im-h"] == (["[M+CH5N2O]+"], [])
        mark(rows)
        after = separated_partners(rows, separations, NOTATIONS)
        assert set(after) == {"d3-im-h", "d3-im-urea"}


def reasons(found: dict) -> dict[str, dict]:
    return {r["rule"]: r for r in found["provenance"]["tier_reasons"]}


def judging(rows: list[dict], frames: RivalFrames | None, **kwargs) -> Judging:
    """One round over a ledger, as a run judges it."""
    settings = {"spectrum": spectrum(rows), "model": MODEL, **kwargs}
    one = Judging(
        rows,
        model=settings.pop("model"),
        fallback_sigma_ppm=0.3,
        notation_by_id=NOTATIONS,
        mz_tolerance_ppm=3.0,
        abundance_floor=FLOOR,
        max_alternatives=5,
        lines=settings.pop("spectrum"),
        tier_bands={"assigned": 0.75, "candidate": 0.45},
        refits=False,
        rival_frames=frames,
        **settings,
    )
    one.refit()
    one.judge()
    return one


class TestAPartnerClaimedAsTheOwnersLine:
    """A partner that loses its support may be claimed as the owner's line.
    The next round has no partner left, and the row still says why."""

    @staticmethod
    def _claimed(**partner) -> tuple[list[dict], dict]:
        """A first round's marks, and the next round's ledger."""
        before = ledger()
        marks = mark_shared_lines(
            before,
            frames=frame(*BOTH),
            spectrum=spectrum(before),
            gate=gate(),
            notation_by_id=NOTATIONS,
        )
        rows = ledger()
        by_id(rows)["c7-im-h"].update(
            {"role": "iso_child", "assigned_formula": D3, **partner}
        )
        return rows, marks

    def test_the_row_keeps_the_record_and_names_the_claim(self):
        rows, marks = self._claimed()
        assert mark(rows, earlier=marks) == {"rows": 1}
        assert left_out(rows) == {"c7-im-urea": ["c7-im-h"]}
        found = by_id(rows)["c7-im-urea"]
        [entry] = found["provenance"][UNCOUNTED_PARTNERS]
        assert entry["claimed"] is True
        assert entry["owner"] == D3
        read_cross_channel(rows, notation_by_id=NOTATIONS)
        apply_tiering(
            rows, mz_tolerance_ppm=3.0, abundance_floor=FLOOR, notation_by_id=NOTATIONS
        )
        partner_mz = by_id(rows)["c7-im-h"]["sample_peak_mz"]
        detail = reasons(found)[REASON_SHARED_LINES]["detail"]
        assert (
            f"on the peak at m/z {partner_mz:.4f}, which the run now reads as that "
            "line, not as C7H12O8 through [M+H]+."
        ) in detail

    def test_a_line_of_another_neutral_is_not_that_owners(self):
        rows, marks = self._claimed(assigned_formula="C8H24O4Si4")
        assert mark(rows, earlier=marks) == {"rows": 0}

    def test_a_partner_read_as_the_owners_own_line_is_no_isotope_line(self):
        rows, marks = self._claimed(role="M0")
        assert mark(rows, earlier=marks) == {"rows": 0}

    def test_the_record_lasts_past_the_next_round(self):
        rows, marks = self._claimed()
        for _ in range(2):
            marks = mark_shared_lines(
                rows,
                frames=frame(*BOTH),
                spectrum=spectrum(rows),
                gate=gate(),
                notation_by_id=NOTATIONS,
                earlier=marks,
            )
        assert left_out(rows) == {"c7-im-urea": ["c7-im-h"]}

    def test_a_partner_still_read_as_the_neutral_is_marked_once(self):
        before, marks = self._claimed()
        rows = ledger()
        assert mark(rows, earlier=marks) == {"rows": 2}
        assert left_out(rows) == PAIR

    def test_a_row_read_as_another_neutral_takes_no_earlier_mark(self):
        rows, marks = self._claimed()
        by_id(rows)["c7-im-urea"]["assigned_formula"] = "C8H16O7"
        mark(rows, earlier=marks)
        assert left_out(rows) == {}

    def test_a_claimed_partner_is_recorded_beside_one_still_read(self):
        rows, marks = self._claimed()
        key = next(key for key in marks if key[0] == "c7-im-urea")
        rows = ledger()
        line = by_id(rows)["c7-im-h"]
        rows.append(
            {**line, "peak_assignment_id": "claimed", "role": "iso_child"}
            | {"assigned_formula": D3, "provenance": {}}
        )
        [entry] = marks[key]
        earlier = {key: [{**entry, "partner_peak_assignment_id": "claimed"}]}
        mark(rows, earlier=earlier)
        assert left_out(rows)["c7-im-urea"] == ["c7-im-h", "claimed"]

    def test_a_round_is_handed_the_marks_of_the_one_before(self):
        one = judging(ledger(), frame(*BOTH))
        one.refit()
        # What a claim does between the rounds.
        by_id(one.judged)["c7-im-h"].update(
            {"role": "iso_child", "assigned_formula": D3}
        )
        one.judge()
        assert left_out(one.judged) == {"c7-im-urea": ["c7-im-h"]}
        assert one.cross_channel["shared_lines"] == {"rows": 1}


class TestTheJudgedLedger:
    """The rule through a judging round, before the caps and after them."""

    def test_the_round_marks_the_rows_before_it_reads_their_channels(self):
        one = judging(ledger(), frame(*BOTH))
        assert left_out(one.judged) == PAIR
        record = by_id(one.judged)["c7-im-h"]["provenance"]["cross_channel"]
        assert record["channels"] == ["[M+H]+"]
        assert one.cross_channel["shared_lines"] == {"rows": 2}

    def test_the_round_hands_on_the_artifacts_and_the_given_channels(self):
        artifact = judging(
            ledger(), frame(*BOTH), artifact_peak_ids=frozenset({"peak-c7-im-h"})
        )
        assert left_out(artifact.judged) == {}
        given = judging(
            ledger(), frame(*BOTH), given_channels=frozenset({"[M+CH5N2O]+"})
        )
        assert left_out(given.judged) == {"c7-im-urea": ["c7-im-h"]}

    def test_the_round_asks_the_lines_at_the_gate_its_caps_ask_at(self, monkeypatch):
        handed = {}

        def marked(rows, **kwargs):
            handed.update(kwargs)
            return mark_shared_lines(rows, **kwargs)

        monkeypatch.setattr(judging_loop, "mark_shared_lines", marked)
        tolerance = EnvelopeTolerance(detect_snr=20.0)
        resolution = lambda mz: 60000.0  # noqa: E731
        one = judging(
            ledger(),
            frame(*BOTH),
            model=replace(MODEL, envelope_tolerance=tolerance),
            instrument_type="tof",
            resolution=resolution,
        )
        one.cap()

        assert handed["resolution"] is resolution
        asked = one.tiering["absent_line"]
        record = handed["gate"].record()
        assert record == {key: asked[key] for key in record}
        assert record["detect_snr"] == 20.0 and record["tof_m2"] is True
        assert record["mz_tolerance_ppm"] == 3.0

    def test_the_row_says_why_and_what_lacks_the_channel_says_it_does_not_count(self):
        rows = ledger()
        for found in rows:
            found["provenance"]["candidate_density"] = 3
        one = judging(rows, frame(*BOTH))
        one.cap()
        found = by_id(one.judged)
        capped = found["c7-im-h"]
        assert capped["tier"] == "candidate"
        shared = reasons(capped)[REASON_SHARED_LINES]
        assert shared["caps"] is False
        partner_mz = found["c7-im-urea"]["sample_peak_mz"]
        assert shared["detail"] == (
            "C6H18O3Si3's 30Si line is found and kept on this peak, and its 30Si "
            f"line on the peak at m/z {partner_mz:.4f} read through [M+CH5N2O]+. Two "
            "neutrals of one mass overlap in every channel, so [M+CH5N2O]+ does not "
            "count as a second channel of C7H12O8"
        )
        for rule in ("candidate_density", "lone_peak"):
            assert (
                "no second channel of this run that counts committed"
                in (reasons(capped)[rule]["detail"])
            )
        # D3's own rows keep their second channel, and say nothing of it.
        owner = reasons(found["d3-im-h"])
        assert not {REASON_SHARED_LINES, "candidate_density", "lone_peak"} & set(owner)

    def test_a_context_prior_says_the_channel_does_not_count(self):
        rows = ledger()
        mark(rows)
        read_cross_channel(rows, notation_by_id=NOTATIONS)
        capped = {**by_id(rows)["c7-im-h"], "assigned_formula": "C6H12O4S"}
        reason = context_prior_reason(capped, [], presets.AMBIENT_AIR)
        assert (
            "no second channel of this run that counts committed" in (reason["detail"])
        )


#: A neutral whose 13C line, through a proton, is 8 ppm under D3's 30Si line,
#: so a row of it 8 ppm high reads that line on D3's.
OTHER = "C10H9NO5"
SI_PEAK = "peak-si"


def other_ledger(**owner) -> list[dict]:
    """D3 through a proton, and OTHER, 8 ppm high, on a reference list."""
    own_mz, _, _ = silicon_line("im-h")
    mzs, _, _ = predicted_envelope(IONS[OTHER, "im-h"], FLOOR, None)
    return [
        row("d3", D3, "im-h", own_mz, 1.0e6, **owner),
        row(
            "x",
            OTHER,
            "im-h",
            float(mzs[0]) * (1 + 7.95e-6),
            # Its 13C line is predicted over the list's floor, D3's line.
            1.0e6,
            source="database",
            mz_error_ppm=7.95,
        ),
    ]


def si_peaks(rows: list[dict], *beside: tuple) -> SpectrumLines:
    """The ledger's peaks, and D3's 30Si line."""
    _, line_mz, share = silicon_line("im-h")
    return spectrum(rows, beside=((SI_PEAK, line_mz, 1.0e6 * share), *beside))


def kept(*peaks: str) -> RivalFrames:
    """The gate kept D3's 30Si line through a proton on these peaks."""
    return frame(*(("im-h", peak) for peak in peaks))


def tier_lines(
    rows: list[dict], frames: RivalFrames | None = None, *beside: tuple
) -> dict:
    lines = si_peaks(rows, *beside)
    owner = line_owners(
        rows,
        frames=frames if frames is not None else kept(SI_PEAK),
        spectrum=lines,
        gate=gate(),
    )
    return apply_tiering(
        rows,
        mz_tolerance_ppm=3.0,
        abundance_floor=FLOOR,
        notation_by_id=NOTATIONS,
        lines=lines,
        line_owner=owner,
    )


def c13(rows: list[dict]) -> dict:
    """OTHER's 13C line, as its record reads it."""
    record = by_id(rows)["x"]["provenance"]["predicted_envelope"]
    return next(line for line in record["lines"] if line["line"] == "13C")


#: A second other neutral, whose line ``second_owner`` puts on "peak-next".
SECOND = "C9H8O"


def second_owner(rows: list[dict], *beside: tuple) -> list[dict]:
    """Tier the rows with D3's line on its peak, as the frames read it, and a
    second neutral's line on "peak-next", as an owner names it."""
    lines = si_peaks(rows, *beside)
    d3 = line_owners(rows, frames=kept(SI_PEAK), spectrum=lines, gate=gate())

    def owner(row: dict, peak: str) -> dict | None:
        if peak == "peak-next":
            return {
                "label": "13C",
                "owner": SECOND,
                "owner_peak_assignment_id": "second",
                "owner_mz": 100.0,
            }
        return d3(row, peak)

    apply_tiering(
        rows,
        mz_tolerance_ppm=3.0,
        abundance_floor=FLOOR,
        notation_by_id=NOTATIONS,
        lines=lines,
        line_owner=owner,
    )
    return rows


class TestALineOnAnotherNeutralsLine:
    """MAS-1518: a committed row's line found on a peak that is another
    committed neutral's line, by case A's test, is passed over, and where no
    other peak reads as it, cannot be read."""

    def test_without_the_owner_the_line_is_found_there(self):
        # The fixture's premise: the plain reader takes D3's line for OTHER's.
        rows = other_ledger()
        record = expected_lines(by_id(rows)["x"], si_peaks(rows), gate())
        [line] = [line for line in record["lines"] if line["line"] == "13C"]
        assert line["state"] == LINE_FOUND and line["peak_id"] == SI_PEAK

    def test_the_line_cannot_be_read_and_names_its_owner(self):
        rows = other_ledger()
        tier_lines(rows)
        line = c13(rows)
        d3 = by_id(rows)["d3"]
        assert {
            key: line[key] for key in line if key.startswith(("state", "unt", "p", "o"))
        } == {
            "state": LINE_UNTESTABLE,
            "untestable": UNTESTABLE_OWNER,
            "peak_id": SI_PEAK,
            "predicted_mz": line["predicted_mz"],
            "predicted_share": line["predicted_share"],
            "owner": D3,
            "owner_line": "30Si",
            "owner_peak_assignment_id": "d3",
            "owner_mz": d3["sample_peak_mz"],
        }
        unread = reasons(by_id(rows)["x"])[REASON_UNREAD_LINE]
        assert unread["caps"] is False
        assert (
            "could not be read: the peak there is C6H18O3Si3's 30Si line, which "
            "that reading's own pattern explains" in unread["detail"]
        )

    def test_a_list_hit_with_no_other_line_read_stays_a_candidate(self):
        rows = other_ledger()
        tier_lines(rows)
        assert by_id(rows)["x"]["tier"] == "candidate"
        assert reasons(by_id(rows)["x"])[REASON_NO_LINE_READ]["caps"] is True
        # The owner keeps its line.
        record = by_id(rows)["d3"]["provenance"]["predicted_envelope"]
        [line] = [line for line in record["lines"] if line["line"] == "30Si"]
        assert line["state"] == LINE_FOUND and line["peak_id"] == SI_PEAK

    def test_without_an_owner_the_list_hit_keeps_its_tier(self):
        rows = other_ledger()
        tier_lines(rows, kept())
        assert c13(rows)["state"] == LINE_FOUND
        assert by_id(rows)["x"]["tier"] == "assigned"

    @pytest.mark.parametrize("tier", ["candidate", "below_assignability"])
    def test_the_owner_may_be_at_any_tier(self, tier):
        rows = other_ledger(tier=tier)
        tier_lines(rows)
        assert c13(rows)["untestable"] == UNTESTABLE_OWNER

    def test_the_next_peak_in_the_window_is_read(self):
        rows = other_ledger()
        _, line_mz, _ = silicon_line("im-h")
        nearby = ("peak-next", line_mz * (1 + 1e-6), 10.0)
        tier_lines(rows, None, nearby)
        line = c13(rows)
        assert line["state"] == LINE_FOUND and line["peak_id"] == "peak-next"
        [passed] = line["passed_over"]
        assert passed["peak_id"] == SI_PEAK and passed["owner"] == D3
        assert by_id(rows)["x"]["tier"] == "assigned"

    def test_the_line_is_read_past_a_second_owners_peak(self):
        # The next peak in the window is a second neutral's line: the reader
        # passes over both, and with none left the line cannot be read.
        rows = other_ledger()
        _, line_mz, _ = silicon_line("im-h")
        nearby = ("peak-next", line_mz * (1 + 1e-6), 10.0)
        line = c13(second_owner(rows, nearby))
        assert line["state"] == LINE_UNTESTABLE
        assert line["untestable"] == UNTESTABLE_OWNER
        assert line["peak_id"] == SI_PEAK and line["owner"] == D3
        assert by_id(rows)["x"]["tier"] == "candidate"

    def test_a_third_peak_past_two_owners_peaks_is_the_line(self):
        rows = other_ledger()
        _, line_mz, _ = silicon_line("im-h")
        nearby = ("peak-next", line_mz * (1 + 1e-6), 10.0)
        third = ("peak-third", line_mz * (1 - 1.5e-6), 5.0)
        line = c13(second_owner(rows, nearby, third))
        assert line["state"] == LINE_FOUND and line["peak_id"] == "peak-third"
        assert [(p["peak_id"], p["owner"]) for p in line["passed_over"]] == [
            (SI_PEAK, D3),
            ("peak-next", SECOND),
        ]
        assert by_id(rows)["x"]["tier"] == "assigned"

    def test_a_next_peak_the_gate_kept_and_the_owner_does_not_read_counts(self):
        # The owner's reader takes the taller peak for its line: the gate
        # alone does not make the next one the owner's.
        rows = other_ledger()
        _, line_mz, _ = silicon_line("im-h")
        nearby = ("peak-next", line_mz * (1 + 1e-6), 10.0)
        tier_lines(rows, kept(SI_PEAK, "peak-next"), nearby)
        line = c13(rows)
        assert line["state"] == LINE_FOUND and line["peak_id"] == "peak-next"

    def test_a_peak_committed_as_the_rows_own_isotope_counts(self):
        rows = other_ledger()
        _, line_mz, share = silicon_line("im-h")
        own = row("x-13c", OTHER, "im-h", line_mz, 1.0e6 * share)
        own.update(
            role="iso_child",
            sample_peak_id=SI_PEAK,
            owner_peak_assignment_id="x",
            isotope_label="13C",
        )
        rows.append(own)
        tier_lines(rows)
        assert c13(rows)["state"] == LINE_FOUND

    def test_another_neutrals_isotope_row_on_the_peak_does_not_make_it_the_rows(self):
        rows = other_ledger()
        _, line_mz, share = silicon_line("im-h")
        theirs = row("d3-30si", D3, "im-h", line_mz, 1.0e6 * share)
        theirs.update(
            role="iso_child", sample_peak_id=SI_PEAK, owner_peak_assignment_id="d3"
        )
        rows.append(theirs)
        tier_lines(rows)
        assert c13(rows)["untestable"] == UNTESTABLE_OWNER

    def test_a_main_peak_of_the_rows_neutral_on_the_peak_is_no_isotope(self):
        # Only a peak committed as the neutral's isotope is the row's line.
        rows = other_ledger()
        _, line_mz, share = silicon_line("im-h")
        rows.append(
            row(
                "x-other", OTHER, "im-h", line_mz, 1.0e6 * share, sample_peak_id=SI_PEAK
            )
        )
        tier_lines(rows)
        assert c13(rows)["untestable"] == UNTESTABLE_OWNER

    def test_an_owner_of_the_rows_own_neutral_is_none(self):
        rows = other_ledger()
        by_id(rows)["d3"]["assigned_formula"] = OTHER
        tier_lines(rows)
        assert c13(rows)["state"] == LINE_FOUND

    def test_a_hand_assignment_and_a_rival_are_read_past_no_owner(self):
        # Asked without an owner, as curation and the level's rivals ask.
        rows = other_ledger()
        expected, _ = ask_absent_line(by_id(rows)["x"], si_peaks(rows), gate())
        [line] = [line for line in expected["lines"] if line["line"] == "13C"]
        assert line["state"] == LINE_FOUND

    def test_without_the_frames_or_the_spectrum_no_owner_is_named(self):
        rows = other_ledger()
        assert (
            line_owners(rows, frames=None, spectrum=si_peaks(rows), gate=gate()) is None
        )
        assert (
            line_owners(rows, frames=kept(SI_PEAK), spectrum=None, gate=gate()) is None
        )


class TestTheCapsAskWhoseLineAPeakIs:
    def test_the_round_reads_the_rows_lines_past_their_owners(self):
        rows = other_ledger()
        one = judging(rows, kept(SI_PEAK), spectrum=si_peaks(rows))
        one.cap()
        line = c13(one.judged)
        assert line["untestable"] == UNTESTABLE_OWNER
        assert by_id(one.judged)["x"]["tier"] == "candidate"

    def test_the_owners_are_read_as_the_caps_read_the_rows(self, monkeypatch):
        handed = {}

        def owners(rows, **kwargs):
            handed.update(kwargs, rows=rows)
            return line_owners(rows, **kwargs)

        monkeypatch.setattr(judging_loop, "line_owners", owners)
        rows = other_ledger()
        resolution = lambda mz: 60000.0  # noqa: E731
        frames = kept(SI_PEAK)
        one = judging(
            rows,
            frames,
            spectrum=si_peaks(rows),
            model=replace(MODEL, envelope_tolerance=EnvelopeTolerance(detect_snr=20.0)),
            resolution=resolution,
            artifact_peak_ids=frozenset({"peak-elsewhere"}),
        )
        one.cap()
        assert handed["rows"] is one.judged
        assert handed["frames"] is one.rival_frames
        assert handed["spectrum"] is one.lines
        assert handed["resolution"] is resolution
        assert handed["artifact_peak_ids"] == frozenset({"peak-elsewhere"})
        record = handed["gate"].record()
        assert record == {key: one.tiering["absent_line"][key] for key in record}
        assert record["detect_snr"] == 20.0
