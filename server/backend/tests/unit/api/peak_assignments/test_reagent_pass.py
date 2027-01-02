"""What the reagent pre-pass writes into the ledger.

The library half is tested in ``libraries/tools/tests/test_reagent_library.py``;
what matters here is the shape of the row it produces, because that shape is
what decides whether a reagent peak stays out of the analyte ledger or quietly
re-enters it as an assignment nobody made.
"""

import copy
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from mascope_backend.api.new.peak_assignments import (
    judging_loop,
    model_readers,
    run_config,
)
from mascope_backend.api.new.peak_assignments.cross_channel import (
    REASON_AMBIGUOUS_ADDUCT,
    SAME_ION_SETTLED,
    SETTLED_BY_SECOND_CHANNEL,
    apply_cross_channel,
)
from mascope_backend.api.new.peak_assignments.engine import drop_ions_claimed_elsewhere
from mascope_backend.api.new.peak_assignments.import_validation import (
    coherent_tiers,
    owner_link_errors,
)
from mascope_backend.api.new.peak_assignments.reagent_pass import (
    build_reagent_assignments,
    claim_fragments,
    claim_ladder_peaks,
    claim_reagent_peaks,
    fragment_ladders_for,
    ion_ladders_for,
    reagent_library_for,
)
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_REAGENT,
    SOURCE_REAGENT,
)
from mascope_backend.api.new.peak_assignments.tiers import TIER_UNASSIGNED
from mascope_tools.composition.heuristic_filter import (
    predict_isotopes,
    predict_resolved_isotopes,
)
from mascope_tools.composition.mass_accuracy import SampleMassAccuracy
from mascope_tools.composition.measurement_model import MeasurementModel
from mascope_tools.composition.reagents import (
    DEFAULT_ISOTOPOLOGUE_MIN_RELATIVE,
    FAMILY_FRAGMENT,
    KIND_FRAGMENT,
    FragmentIon,
    FragmentLadder,
    ReagentCalibration,
    ion_mz,
)


def _peaks(*ions: tuple[str, int, float]) -> pd.DataFrame:
    """A peak frame holding each ion's predicted envelope at a given height."""
    rows = []
    for formula, charge, height in ions:
        predicted_mz, predicted_intensity, _ = predict_isotopes(formula, charge)
        base = max(predicted_intensity)
        for one_mz, one_intensity in zip(predicted_mz, predicted_intensity):
            rows.append(
                {"mz": float(one_mz), "intensity": height * float(one_intensity) / base}
            )
    frame = pd.DataFrame(sorted(rows, key=lambda row: row["mz"]))
    frame.insert(0, "sample_peak_id", [f"peak{index}" for index in range(len(frame))])
    return frame


#: The Orbitrap window a run claims in; the pass matches at the instrument's
#: own precision against a mass the sample's anchor ions have corrected.
ORBI_PPM = 3.0


def _rows(profile: str = "BR", *ions: tuple[str, int, float]) -> list[dict]:
    peaks = _peaks(*(ions or (("Br", -1, 1e6),)))
    hits, _ = claim_reagent_peaks(
        peaks, reagent_library_for(profile), claim_ppm=ORBI_PPM
    )
    return build_reagent_assignments(hits, peaks, "sample1", "run1")


class TestTheReagentRow:
    def test_it_names_the_ion_and_no_analyte(self):
        """The composition is known exactly, and it is the source's, not the
        sample's. An `assigned_formula` here would put a reagent cluster into
        every cross-sample formula vote it touches. The ion is written with its
        charge, as an analyte row writes its ion, so it reads as the ion it is
        rather than as a neutral."""
        row = _rows()[0]

        assert row["role"] == ROLE_REAGENT
        assert row["source"] == SOURCE_REAGENT
        assert row["ion_formula"] == "Br-"
        assert row["assigned_formula"] is None
        assert row["ionization_mechanism_id"] is None

    def test_its_tier_says_no_analyte_was_assigned(self):
        """And it is the tier the import path's own coherence rule requires of
        a row that names no formula, so the engine writes what it would accept.
        """
        row = _rows()[0]

        assert row["tier"] == TIER_UNASSIGNED
        assert row["tier"] in coherent_tiers(None, 0.6, 0.3)

    def test_it_records_how_far_off_the_peak_sat(self):
        """On a peak placed at the ion's own mass the error is ~0.013 ppm, the
        residual between IsoSpec's masses and the composition arithmetic this
        library computes its targets with. Recorded on every row, so a claim
        that matched far off its mass says so rather than passing silently."""
        row = _rows()[0]

        assert row["mz_error_ppm"] == pytest.approx(0.0, abs=0.1)

    def test_it_says_which_reagent_ion_claimed_the_peak(self):
        provenance = _rows()[0]["provenance"]["reagent"]

        assert provenance["ion"] == "[Br]-"
        assert provenance["kind"] == "cluster"
        assert provenance["mz"] == pytest.approx(78.9189, abs=5e-4)

    def test_it_names_the_ions_family_and_the_works_that_name_it(self):
        """So a reader checks the claim against a paper, not against the table."""
        provenance = _rows()[0]["provenance"]["reagent"]

        assert provenance["family"] == "reagent"
        assert provenance["references"] == ["san16", "ris19", "wa21"]
        assert "observed" not in provenance

    def test_an_ion_no_work_names_says_what_shows_it(self):
        """Not a citation that names the reagent's family but not the ion."""
        rows = _rows("BR", ("Br", -1, 1e6), ("Br2", -1, 3e5), ("BrO", -1, 1e5))
        oxide = next(
            row for row in rows if row["provenance"]["reagent"]["ion"] == "[BrO]-"
        )

        observed = oxide["provenance"]["reagent"]["observed"]
        assert oxide["provenance"]["reagent"]["references"] == []
        assert observed.startswith("no work found names it; ")
        assert "test spectra show it" in observed

    def test_an_ion_the_sample_may_also_make_says_which_molecule_it_shows(self):
        """On the ion's lines too, and the claim stays the reagent's."""
        rows = _rows("BR", ("Br", -1, 1e6), ("Br2", -1, 3e5), ("Br3", -1, 2e5))
        shown: dict[str, set] = {}
        for row in rows:
            record = row["provenance"]["reagent"]
            shown.setdefault(record["ion"], set()).add(record.get("shows_molecule"))
            assert (row["role"], record["family"]) == (ROLE_REAGENT, "reagent")
            assert row["assigned_formula"] is None

        assert shown == {
            "[Br]-": {None},
            "[Br2]-": {"molecular bromine"},
            "[Br3]-": {"molecular bromine"},
        }
        assert sum(r["provenance"]["reagent"]["ion"] == "[Br2]-" for r in rows) > 1
        assert all(
            "shows_molecule" not in row["provenance"]["reagent"]
            for row in rows
            if row["provenance"]["reagent"]["ion"] == "[Br]-"
        )

    def test_every_row_lands_on_a_real_peak_of_the_sample(self):
        peaks = _peaks(("Br", -1, 1e6), ("Br2", -1, 3e5))
        hits, _ = claim_reagent_peaks(
            peaks, reagent_library_for("BR"), claim_ppm=ORBI_PPM
        )
        rows = build_reagent_assignments(hits, peaks, "sample1", "run1")

        assert {row["sample_peak_id"] for row in rows} <= set(peaks["sample_peak_id"])
        assert len({row["peak_assignment_id"] for row in rows}) == len(rows)


class TestTheIsotopologueRows:
    def test_an_isotopologue_names_its_label_and_its_predicted_share(self):
        isotopologues = [row for row in _rows() if row["isotope_label"]]

        assert [row["isotope_label"] for row in isotopologues] == ["81Br"]
        assert isotopologues[0]["provenance"]["reagent"]["predicted_relative"] > 0.9

    def test_an_isotopologue_carries_the_reagent_role_too(self):
        """The peak is the source's chemistry as much as its parent is, and G4
        counts it: the reference engine labels these reagent as well."""
        assert {row["role"] for row in _rows()} == {ROLE_REAGENT}

    def test_every_line_names_its_ions_monoisotopic_row_as_owner(self):
        """So a ledger folds an ion's lines under it as it folds an analyte's
        isotopologues under its M0, rather than listing them beside it as more
        peaks of the source."""
        rows = _rows("BR", ("Br", -1, 1e6), ("Br2", -1, 3e5))
        by_id = {row["peak_assignment_id"]: row for row in rows}
        lines = [row for row in rows if row["isotope_label"]]

        assert sorted(row["isotope_label"] for row in lines) == [
            "81Br",
            "81Br",
            "81Br2",
        ]
        for line in lines:
            owner = by_id[line["owner_peak_assignment_id"]]
            assert owner["isotope_label"] is None
            assert owner["owner_peak_assignment_id"] is None
            assert (
                owner["provenance"]["reagent"]["ion"]
                == line["provenance"]["reagent"]["ion"]
            )
        assert all(
            row["owner_peak_assignment_id"] is None
            for row in rows
            if not row["isotope_label"]
        )

    def test_a_line_whose_monoisotopic_peak_is_not_claimed_stays_its_own_row(self):
        peaks = _peaks(("Br2", -1, 3e5))
        hits, _ = claim_reagent_peaks(
            peaks, reagent_library_for("BR"), claim_ppm=ORBI_PPM
        )
        lines = [hit for hit in hits if hit.is_isotopologue]
        assert lines, "the dimer's heavier lines must be claimed"

        rows = build_reagent_assignments(lines, peaks, "sample1", "run1")

        assert all(row["owner_peak_assignment_id"] is None for row in rows)
        assert all(row["abundance_error"] is None for row in rows)

    def test_a_line_reads_against_its_predicted_share(self):
        """As an analyte's isotopologue does: the observed share of the
        monoisotopic peak over the predicted one, less one - zero on a line at
        its predicted height, and a fifth on one a fifth taller."""
        peaks = _peaks(("Br", -1, 1e6))
        heavy = peaks["intensity"].idxmin()
        peaks.loc[heavy, "intensity"] *= 1.2
        hits, _ = claim_reagent_peaks(
            peaks, reagent_library_for("BR"), claim_ppm=ORBI_PPM
        )
        rows = build_reagent_assignments(hits, peaks, "sample1", "run1")

        (monoisotopic,) = [row for row in rows if not row["isotope_label"]]
        (line,) = [row for row in rows if row["isotope_label"]]
        assert monoisotopic["abundance_error"] is None
        assert line["abundance_error"] == pytest.approx(0.2, abs=1e-3)

    def test_an_analytes_owner_link_is_still_only_an_isotopologues(self):
        """The import path is held to the link an analyte's isotopologue makes;
        the reagent family is the in-app pass's own shape and is not offered
        to another engine's publish."""
        errors = owner_link_errors(
            [
                SimpleNamespace(
                    sample_peak_id="line", owner_sample_peak_id="ion", role="reagent"
                )
            ]
        )

        assert len(errors) == 1


def _run_pre_pass(
    peaks: pd.DataFrame,
    profile: str,
    instrument_type: str | None,
    resolution=None,
    channels: tuple[str, ...] = ("[M+H]+",),
):
    """The pre-pass as a run calls it, with the chemistry a run would resolve
    and the channels it searches: its rows, the peaks they take and the
    offset (a sample in no batch matches none of its batch's ions)."""
    from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
    from mascope_backend.api.new.peak_assignments.prepasses import _reagent_assignments
    from mascope_backend.api.new.peak_assignments.profiles import resolve_profile

    resolved = resolve_profile(
        PeakAssignmentConfig(profile=profile),
        mechanism_notations=["[M+H]+"],
        instrument_type=instrument_type,
        polarity="+",
    )
    rows, claimed, offset, _ = _reagent_assignments(
        peaks,
        resolved,
        "sample1",
        "run1",
        resolution=resolution,
        own_mechanisms=[
            SimpleNamespace(ionization_mechanism=notation) for notation in channels
        ],
        sample_name="sample",
    )
    return rows, claimed, offset


class TestWhereTheClaimedLinesPutTheAxis:
    """The offset a thin library falls back to is read off every claimed line."""

    @staticmethod
    def _urea(parent_ppm: float, isotopologue_ppm: float) -> pd.DataFrame:
        """The protonated urea ladder, its rungs and their isotopologue lines
        each placed off their own mass by the given amount."""
        rows = []
        for formula, height in (
            ("CH5N2O", 2e6),
            ("C2H9N4O2", 3e6),
            ("C3H13N6O3", 3e5),
        ):
            predicted_mz, predicted_intensity, labels = predict_isotopes(formula, 1)
            base = max(predicted_intensity)
            for one_mz, one_intensity, label in zip(
                predicted_mz, predicted_intensity, labels
            ):
                ppm = parent_ppm if label == "M0" else isotopologue_ppm
                rows.append(
                    {
                        "mz": float(one_mz) * (1.0 + ppm * 1e-6),
                        "intensity": height * float(one_intensity) / base,
                    }
                )
        frame = pd.DataFrame(sorted(rows, key=lambda row: row["mz"]))
        frame.insert(0, "sample_peak_id", [f"p{index}" for index in range(len(frame))])
        return frame

    def test_the_isotopologue_lines_count_as_much_as_their_parents(self):
        # A source's brightest lines are the ones an Orbitrap moves. On the
        # gate's labelled-nitrate set the core ion and its first rung sit 1.3 to
        # 2.5 ppm above their own isotopologue lines, and those sit where the
        # sample's commits do. Here the rungs sit at +1.0 ppm and their five
        # isotopologue lines at -1.3; the rungs alone would say +1.0.
        rows, claimed, offset = _run_pre_pass(self._urea(1.0, -1.3), "UR", "orbi")

        isotopologues = sum(1 for row in rows if row["isotope_label"])
        assert (len(rows) - isotopologues, isotopologues) == (3, 5)
        assert offset.lines == len(rows) == len(claimed)
        assert offset.mu_ppm == pytest.approx(-1.3, abs=0.05)
        assert offset.beyond_width

    def test_the_airs_ions_do_not_move_it(self):
        # Hydronium's ladder and the discharge's N4+ are claimed beside the urea
        # ladder, and sit where the axis bends at the low-mass end, here 3 ppm
        # high. Counted, they would put the median at the rungs' +1.0; the
        # offset stays the reagent's own lines'.
        frame = self._urea(1.0, -1.3)
        air = []
        for formula in ("H7O3", "H9O4", "N4"):
            predicted_mz, _, _ = predict_isotopes(formula, 1)
            air.append(
                {
                    "mz": float(predicted_mz[0]) * (1.0 + 3.0e-6),
                    "intensity": 4.0e5,
                }
            )
        frame = pd.concat([frame, pd.DataFrame(air)], ignore_index=True)
        frame = frame.sort_values("mz", ignore_index=True)
        frame["sample_peak_id"] = [f"p{index}" for index in range(len(frame))]
        rows, _, offset = _run_pre_pass(frame, "UR", "orbi")

        families = [row["provenance"]["reagent"]["family"] for row in rows]
        assert families.count("air") == 3
        assert offset.lines == 8
        assert offset.mu_ppm == pytest.approx(-1.3, abs=0.05)

    def test_the_width_it_must_clear_is_the_instrument_classs(self):
        # The same lines on a TOF, whose class is scored at 3 ppm: read, and
        # inside the width.
        _, _, offset = _run_pre_pass(self._urea(-1.3, -1.3), "UR", "tof")

        assert offset.mu_ppm == pytest.approx(-1.3, abs=0.05)
        assert not offset.beyond_width

    def test_a_pass_that_claimed_nothing_reads_no_offset(self):
        _, claimed, offset = _run_pre_pass(_peaks(("C6H13O6", 1, 1e6)), "UR", "orbi")

        assert not claimed
        assert (offset.mu_ppm, offset.lines, offset.beyond_width) == (None, 0, False)

    def test_a_profile_with_no_reagent_has_no_pass_to_ask(self):
        rows, _, offset = _run_pre_pass(self._urea(-1.3, -1.3), "none", "orbi")

        assert rows == []
        assert offset is None


class TestTheOffsetOutsideARun:
    """The model a reader outside a run reads centres where a run's pre-pass
    would, with no run (``model_readers.recorded_measurement``).

    A pin, the inspector and the batch ledger's propagation score a short seed
    list that fits no model of its own, and a run of the same sample centres
    such a list on the reagent lines where its library fitted nothing
    (MAS-375).
    """

    _urea = staticmethod(TestWhereTheClaimedLinesPutTheAxis._urea)

    @pytest.fixture(autouse=True)
    def no_resolution(self, monkeypatch):
        # The file's resolving power lives with its instrument functions in the
        # database; these samples have none unless a test says.

        async def none(sample):
            return None

        monkeypatch.setattr(model_readers, "_resolution_of", none)

    def test_the_peak_list_reads_the_runs_offset(self):
        from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
        from mascope_backend.api.new.peak_assignments.model_readers import (
            reagent_offset_for,
        )
        from mascope_backend.api.new.peak_assignments.profiles import resolve_profile

        peaks = self._urea(1.0, -1.3)
        resolved = resolve_profile(
            PeakAssignmentConfig(profile="UR"),
            mechanism_notations=["[M+H]+"],
            instrument_type="orbi",
            polarity="+",
        )

        _, _, run_offset = _run_pre_pass(peaks, "UR", "orbi")
        assert reagent_offset_for(peaks, resolved, resolution=None) == run_offset
        assert run_offset.beyond_width

    def test_the_claim_is_made_at_the_profiles_precision(self):
        from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
        from mascope_backend.api.new.peak_assignments.model_readers import (
            reagent_offset_for,
        )
        from mascope_backend.api.new.peak_assignments.profiles import resolve_profile

        # The rungs sit at -1.3 ppm and their isotopologue lines 5.8 ppm above
        # them: outside an Orbitrap's 3 ppm claim, inside a 10 ppm one. Claimed
        # at the profile's precision the rungs alone are counted; claimed any
        # wider, the isotopologues would pull the offset to +4.5.
        peaks = self._urea(-1.3, 4.5)
        resolved = resolve_profile(
            PeakAssignmentConfig(profile="UR"),
            mechanism_notations=["[M+H]+"],
            instrument_type="orbi",
            polarity="+",
        )
        assert resolved.mz_precision_ppm == 3.0

        offset = reagent_offset_for(peaks, resolved, resolution=None)

        assert offset == _run_pre_pass(peaks, "UR", "orbi")[2]
        assert offset.lines == 3
        assert offset.mu_ppm == pytest.approx(-1.3, abs=0.05)

    @pytest.mark.asyncio
    async def test_a_sample_reads_the_profile_its_mechanisms_name(self, monkeypatch):
        from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig

        peaks = self._urea(-1.3, -1.3)
        read = []

        async def mechanisms(sample):
            return ["im-urea"], [SimpleNamespace(ionization_mechanism=notation)]

        def load_peaks(sample):
            read.append(sample)
            return peaks

        async def no_run(sample_item_id):
            return None, None

        notation = "[M+CH4N2O+H]+"
        monkeypatch.setattr(model_readers, "fetch_sample_mechanisms", mechanisms)
        monkeypatch.setattr(model_readers, "load_sample_peaks", load_peaks)
        monkeypatch.setattr(model_readers, "get_instrument_type", lambda name: "orbi")
        monkeypatch.setattr(model_readers, "_latest_in_app_run", no_run)
        sample = SimpleNamespace(sample_item_id="s1", filename="sample", polarity="+")

        recorded, model, from_record = await model_readers.recorded_measurement(sample)

        assert read == [sample]
        assert recorded is None and not from_record
        offset = model.reagent
        assert offset == _run_pre_pass(peaks, "UR", "orbi")[2]
        assert offset.mu_ppm == pytest.approx(-1.3, abs=0.05)
        assert offset.beyond_width
        # The lines stand in for the centre a thin library could not fit, at
        # the class's width.
        assert model.mu_source == "reagent"
        assert model.scoring_mu_ppm == pytest.approx(offset.mu_ppm)
        assert model.sigma_ppm is None

        # The same lines on a sample whose mechanisms name no reagent source:
        # no library, so nothing to ask.
        notation = "[M+H]+"
        model = await model_readers.recorded_model(sample)
        assert model.reagent is None
        assert model.mu_source == "none"

        # A caller's own configuration picks the profile: one that names the
        # reagent finds the lines the mechanisms alone would not.
        config = PeakAssignmentConfig(profile="UR")
        assert (await model_readers.recorded_model(sample, config)).reagent == offset

        # And the instrument class sets the width the offset must clear.
        notation = "[M+CH4N2O+H]+"
        monkeypatch.setattr(model_readers, "get_instrument_type", lambda name: "tof")
        model = await model_readers.recorded_model(sample)
        assert not model.reagent.beyond_width
        assert model.mu_source == "none"

    @pytest.mark.asyncio
    async def test_a_sample_is_centred_where_its_latest_run_scored(self, monkeypatch):

        # The gate's uronium case: the library fitted its own offset near zero
        # while the reagent lines sit at -0.9 ppm, beyond an Orbitrap's width.
        # A run scored the sample at the library's fit, so the seeded readers
        # are centred there, not on the lines.
        peaks = self._urea(-0.9, -0.9)
        recorded = {
            "pattern_scoring": {
                "mu_ppm": -0.05,
                "mu_source": "fitted",
                "fitted_anchors": 12,
                "reagent_lines": 3,
                "reagent_mu_ppm": -0.9,
            }
        }
        asked, read = [], []

        async def latest(sample_item_id):
            asked.append(sample_item_id)
            return "run-1", recorded

        async def mechanisms(sample):
            return ["im-urea"], [SimpleNamespace(ionization_mechanism="[M+CH4N2O+H]+")]

        def load_peaks(sample):
            read.append(sample)
            return peaks

        monkeypatch.setattr(model_readers, "_latest_in_app_run", latest)
        monkeypatch.setattr(model_readers, "fetch_sample_mechanisms", mechanisms)
        monkeypatch.setattr(model_readers, "load_sample_peaks", load_peaks)
        monkeypatch.setattr(model_readers, "get_instrument_type", lambda name: "orbi")
        sample = SimpleNamespace(sample_item_id="s1", filename="sample", polarity="+")
        assert _run_pre_pass(peaks, "UR", "orbi")[2].beyond_width

        _, model, from_record = await model_readers.recorded_measurement(sample)

        # One read of the latest run answers it.
        assert asked == ["s1"]
        assert from_record
        assert model.mu_source == "fitted"
        assert model.scoring_mu_ppm == pytest.approx(-0.05)
        # The run's record answers it: the peaks are not read.
        assert read == []

        # A run that stood the lines in scored at them.
        recorded = {
            "pattern_scoring": {
                "mu_ppm": -0.9,
                "mu_source": "reagent",
                "fitted_anchors": 1,
                "reagent_lines": 3,
                "reagent_mu_ppm": -0.9,
            }
        }
        model = await model_readers.recorded_model(sample)
        assert model.mu_source == "reagent"
        assert model.scoring_mu_ppm == pytest.approx(-0.9)
        # A run that scored the sample uncorrected leaves it uncorrected, even
        # where the lines today would say otherwise.
        recorded = {
            "pattern_scoring": {"mu_ppm": 0.0, "mu_source": "none", "fitted_anchors": 0}
        }
        model = await model_readers.recorded_model(sample)
        assert model.mu_ppm is None
        assert model.scoring_mu_ppm == 0.0
        assert read == []

        # A run's one record is read as it stands, centre and width.
        recorded = {
            "measurement_model": {
                "version": 2,
                "mu_ppm": -0.2,
                "mu_source": "fitted",
                "sigma_ppm": 0.1,
                "fallback_sigma_ppm": 0.3,
                "width_floor_ppm": 0.58,
            }
        }
        model = await model_readers.recorded_model(sample)
        assert model.version == 2
        assert model.scoring_mu_ppm == pytest.approx(-0.2)
        assert model.width_ppm == pytest.approx(0.58)
        assert read == []

        # A record from before the offset was recorded says nothing, and the
        # lines are claimed as with no run at all.
        recorded = {
            "pattern_scoring": {"sigma_ppm": 0.6, "sigma_source": "instrument_class"}
        }
        _, model, from_record = await model_readers.recorded_measurement(sample)
        assert read == [sample]
        assert not from_record
        assert model.reagent == _run_pre_pass(peaks, "UR", "orbi")[2]

    @pytest.mark.asyncio
    async def test_a_caller_with_the_peaks_and_profile_is_not_read_again(
        self, monkeypatch
    ):
        from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
        from mascope_backend.api.new.peak_assignments.profiles import resolve_profile

        async def no_run(sample_item_id):
            return None, None

        async def unread(*args, **kwargs):
            raise AssertionError("resolved again")

        def unloaded(sample):
            raise AssertionError("read again")

        monkeypatch.setattr(model_readers, "_latest_in_app_run", no_run)
        monkeypatch.setattr(model_readers, "fetch_sample_mechanisms", unread)
        monkeypatch.setattr(model_readers, "load_sample_peaks", unloaded)
        peaks = self._urea(-1.3, -1.3)
        resolved = resolve_profile(
            PeakAssignmentConfig(profile="UR"),
            mechanism_notations=["[M+H]+"],
            instrument_type="orbi",
            polarity="+",
        )
        sample = SimpleNamespace(sample_item_id="s1", filename="sample", polarity="+")

        model = await model_readers.recorded_model(
            sample, peaks_df=peaks, resolved_profile=resolved
        )

        assert model.reagent == _run_pre_pass(peaks, "UR", "orbi")[2]

        # A caller that claimed the lines itself hands them over, None
        # included: nothing is claimed again.
        model = await model_readers.recorded_model(sample, reagent_offset=None)
        assert model.reagent is None


def tof(mz: float) -> float:
    """A TOF's resolving power: its peak one mass unit up holds every line there."""
    return 5000.0


def _tof_urea(ppm: float = 0.0) -> pd.DataFrame:
    """The urea monomer and dimer as a TOF records them, one peak per line it
    resolves, every peak ``ppm`` off its own mass."""
    rows = []
    for formula, height in (("CH5N2O", 2e6), ("C2H9N4O2", 3e6)):
        predicted_mz, predicted_intensity, labels = predict_resolved_isotopes(
            formula, 1, DEFAULT_ISOTOPOLOGUE_MIN_RELATIVE, tof
        )
        base = max(predicted_intensity)
        for one_mz, one_intensity, label in zip(
            predicted_mz, predicted_intensity, labels
        ):
            rows.append(
                {
                    "mz": float(one_mz) * (1.0 + ppm * 1e-6),
                    "intensity": height * float(one_intensity) / base,
                    "line": f"{formula} {label}",
                }
            )
    frame = pd.DataFrame(sorted(rows, key=lambda row: row["mz"]))
    frame.insert(0, "sample_peak_id", [f"p{index}" for index in range(len(frame))])
    return frame


#: The urea dimer's peak one mass unit up on a TOF: its 13C and 15N lines and
#: the 2H and 17O ones, 19 ppm under the 13C line and 33 ppm over the 15N one.
DIMER_M1 = "C2H9N4O2 13C"


class TestATofIsotopeLineIsOnePeak:
    """An ion's isotope line is what one peak of the file holds, as in the
    envelope match, so the pass finds the peak the lines make."""

    def test_the_claim_finds_the_peak_the_lines_make(self):
        peaks = _tof_urea()
        m1 = int(peaks.index[peaks["line"] == DIMER_M1][0])
        library = reagent_library_for("UR")

        unresolved, _ = claim_reagent_peaks(peaks, library, claim_ppm=10.0)
        resolved, _ = claim_reagent_peaks(
            peaks, library, claim_ppm=10.0, resolution=tof
        )

        assert m1 not in {hit.index for hit in unresolved}
        assert m1 in {hit.index for hit in resolved}

    def test_its_row_reads_against_everything_the_peak_holds(self):
        peaks = _tof_urea()
        _, share, labels = predict_resolved_isotopes(
            "C2H9N4O2", 1, DEFAULT_ISOTOPOLOGUE_MIN_RELATIVE, tof
        )

        rows, claimed, _ = _run_pre_pass(peaks, "UR", "tof", resolution=tof)

        by_peak = {row["sample_peak_id"]: row for row in rows}
        line = by_peak[peaks.loc[peaks["line"] == DIMER_M1, "sample_peak_id"].iloc[0]]
        owner = by_peak[
            peaks.loc[peaks["line"] == "C2H9N4O2 M0", "sample_peak_id"].iloc[0]
        ]
        assert line["owner_peak_assignment_id"] == owner["peak_assignment_id"]
        assert line["isotope_label"] == "13C"
        assert line["provenance"]["reagent"]["predicted_relative"] == pytest.approx(
            share[labels.index("13C")] / share[labels.index("M0")], abs=1e-5
        )
        assert line["abundance_error"] == pytest.approx(0.0, abs=1e-3)
        assert line["mz_error_ppm"] == pytest.approx(0.0, abs=1e-3)
        assert line["sample_peak_id"] in claimed

    def test_the_offset_outside_a_run_reads_the_same_peaks(self):
        from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
        from mascope_backend.api.new.peak_assignments.model_readers import (
            reagent_offset_for,
        )
        from mascope_backend.api.new.peak_assignments.profiles import resolve_profile

        peaks = _tof_urea(-1.3)
        resolved = resolve_profile(
            PeakAssignmentConfig(profile="UR"),
            mechanism_notations=["[M+H]+"],
            instrument_type="tof",
            polarity="+",
        )

        offset = reagent_offset_for(peaks, resolved, resolution=tof)
        unresolved = reagent_offset_for(peaks, resolved, resolution=None)

        assert offset == _run_pre_pass(peaks, "UR", "tof", resolution=tof)[2]
        assert offset.mu_ppm == pytest.approx(-1.3, abs=1e-3)
        assert offset.lines > unresolved.lines

    @pytest.mark.asyncio
    async def test_a_sample_s_offset_reads_its_files_resolution(self, monkeypatch):

        peaks = _tof_urea(-1.3)
        asked = []

        async def resolution_of(sample):
            asked.append(sample)
            return tof

        async def mechanisms(sample):
            return ["im-urea"], [SimpleNamespace(ionization_mechanism="[M+CH4N2O+H]+")]

        async def no_run(sample_item_id):
            return None, None

        monkeypatch.setattr(model_readers, "_resolution_of", resolution_of)
        monkeypatch.setattr(model_readers, "fetch_sample_mechanisms", mechanisms)
        monkeypatch.setattr(model_readers, "load_sample_peaks", lambda sample: peaks)
        monkeypatch.setattr(model_readers, "get_instrument_type", lambda name: "tof")
        monkeypatch.setattr(model_readers, "_latest_in_app_run", no_run)
        sample = SimpleNamespace(sample_item_id="s1", filename="sample", polarity="+")

        offset = (await model_readers.recorded_model(sample)).reagent

        assert asked == [sample]
        assert offset == _run_pre_pass(peaks, "UR", "tof", resolution=tof)[2]
        assert offset != _run_pre_pass(peaks, "UR", "tof")[2]


class TestTheChargeTransferBeam:
    def test_the_fluoranthene_ion_is_claimed_as_the_reagent(self):
        # The EASY-IC source's own beam, in a window that reaches it: a reagent
        # row that names the ion and no analyte, so the brightest aromatic in
        # the spectrum never becomes a fluoranthene assignment.
        rows = _rows("EASYIC_POS", ("C16H10", 1, 1e6))
        assert rows, "the reagent cation must be claimed"
        assert rows[0]["role"] == ROLE_REAGENT
        assert rows[0]["ion_formula"] == "C16H10+"
        assert rows[0]["assigned_formula"] is None
        assert rows[0]["provenance"]["reagent"]["ion"] == "[C16H10]+"

    def test_the_negative_beam_is_the_anion(self):
        rows = _rows("EASYIC_NEG", ("C16H10", -1, 1e6))
        assert rows[0]["provenance"]["reagent"]["ion"] == "[C16H10]-"

    def test_the_beam_is_the_calibrant_family(self):
        record = _rows("EASYIC_POS", ("C16H10", 1, 1e6))[0]["provenance"]["reagent"]
        assert record["family"] == "calibrant"
        assert "easyic" in record["references"]

    def test_the_pah_ions_it_carries_say_what_shows_them(self):
        # Named by no work as the beam's; claimed on the test spectra, which
        # the row says in place of a citation.
        rows = _rows("EASYIC_POS", ("C16H10", 1, 1e7), ("C14H10", 1, 3e5))
        record = next(
            row["provenance"]["reagent"]
            for row in rows
            if row["provenance"]["reagent"]["ion"] == "[C14H10]+."
        )
        assert (record["family"], record["references"]) == ("calibrant", [])
        assert record["observed"].startswith("no work found names it; ")


class TestTheAirsIons:
    """What the discharge makes of the air: the source on a charge-transfer
    source, and a reagent source's background."""

    def test_the_discharges_cations_are_claimed_on_a_charge_transfer_source(self):
        # The wide window of the cylinder's charge-transfer set: N3+ is its
        # base peak, with nitronium and N4+ beside it.
        rows = _rows("EASYIC_POS", ("N3", 1, 1e7), ("NO2", 1, 5e4), ("N4", 1, 3e3))
        ions = {
            row["provenance"]["reagent"]["ion"]: row
            for row in rows
            if not row["isotope_label"]
        }

        assert set(ions) == {"[N3]+", "[NO2]+", "[N4]+."}
        for row in ions.values():
            assert row["role"] == ROLE_REAGENT
            assert row["assigned_formula"] is None
            assert row["provenance"]["reagent"]["family"] == "air"
            assert row["provenance"]["reagent"]["references"]

    def test_protonated_water_is_the_airs_on_a_urea_source(self):
        rows = _rows("UR", ("CH5N2O", 1, 1e7), ("H7O3", 1, 2e4))
        families = {
            row["provenance"]["reagent"]["ion"]: row["provenance"]["reagent"]["family"]
            for row in rows
            if not row["isotope_label"]
        }

        assert families == {"[CH4N2O+H]+": "reagent", "[H3O+2xH2O]+": "air"}

    def test_carbonate_and_bicarbonate_are_the_airs_on_a_negative_source(self):
        rows = _rows("EASYIC_NEG", ("CO3", -1, 1e6), ("CHO3", -1, 4e5))
        ions = {
            row["provenance"]["reagent"]["ion"]
            for row in rows
            if not row["isotope_label"]
        }

        assert ions == {"[CO3]-", "[HCO3]-"}

    def test_nitrate_and_nitrite_are_left_to_the_stages_on_an_iodide_source(self):
        # Bare nitrate is how an iodide source shows nitric acid, and nitrite
        # goes with it; on a bromide source both are the air's.
        ions = (("NO3", -1, 1e6), ("NO2", -1, 5e5))
        iodide = _rows("IODIDE", ("I", -1, 1e7), *ions)
        claimed = {row["provenance"]["reagent"]["ion"] for row in iodide}
        assert not claimed & {"[NO3]-", "[NO2]-"}
        bromide = _rows("BR", ("Br", -1, 1e7), *ions)
        families = {
            row["provenance"]["reagent"]["ion"]: row["provenance"]["reagent"]["family"]
            for row in bromide
            if not row["isotope_label"]
        }
        assert families["[NO3]-"] == families["[NO2]-"] == "air"

    def test_ammonia_is_left_to_the_stages(self):
        # NH4+ and its hydrates are ammonia's own reading, which a
        # protonated-water source is run to measure.
        assert _rows("EASYIC_POS", ("NH6O", 1, 1e6)) == []


class TestTheFluorinatedIons:
    """Trifluoroacetic acid is an analyte a nitrate or iodide source measures,
    and CF3- and CF3O- ride with it, so none of the three is claimed before the
    stages: a claim there cannot ask whether the acid is in the sample."""

    @pytest.mark.parametrize("profile", ["NO3", "IODIDE", "BR", "EASYIC_NEG"])
    @pytest.mark.parametrize("formula", ["C2F3O2", "CF3O", "CF3"])
    def test_it_is_left_to_the_stages(self, profile, formula):
        assert _rows(profile, (formula, -1, 1e6)) == []


class TestWhenThereIsNothingToClaim:
    def test_a_profile_with_no_reagent_writes_no_rows(self):
        assert _rows("ESI_POS") == []

    def test_an_empty_peak_frame_writes_no_rows(self):
        empty = pd.DataFrame({"sample_peak_id": [], "mz": [], "intensity": []})

        assert (
            claim_reagent_peaks(empty, reagent_library_for("BR"), claim_ppm=ORBI_PPM)[0]
            == []
        )

    def test_a_spectrum_of_analytes_only_writes_no_rows(self):
        peaks = pd.DataFrame(
            {
                "sample_peak_id": ["p1", "p2"],
                "mz": np.array([200.12345, 301.54321]),
                "intensity": np.array([1e6, 5e5]),
            }
        )

        assert (
            claim_reagent_peaks(peaks, reagent_library_for("BR"), claim_ppm=ORBI_PPM)[0]
            == []
        )


class TestTheAnchorSpread:
    def test_the_pass_widens_its_window_by_the_whole_spread(self):
        """The chemistry detector caps the anchors' spread at its claim window
        (detector version 4); the reagent pass calls the same matcher and keeps
        it whole. Bromide's monomer on its mass and its dimer 16 ppm off, inside
        the pass's 20 ppm anchor window: a spread of 8 on a 3 ppm claim is an
        11 ppm tolerance, not the 6 a cap at the claim would give."""
        peaks = pd.DataFrame(
            {
                "sample_peak_id": ["p1", "p2"],
                "mz": np.array([ion_mz("Br", -1), ion_mz("Br2", -1) * (1.0 + 16.0e-6)]),
                "intensity": np.array([1e7, 5e6]),
            }
        )

        _, calibration = claim_reagent_peaks(
            peaks, reagent_library_for("BR"), claim_ppm=ORBI_PPM
        )

        assert calibration.tolerance_ppm == pytest.approx(ORBI_PPM + 8.0)


class TestWhatStageALosesWithTheClaim:
    """An ion is inverted as a family: one M0 and its isotopologue children,
    the children naming the M0 as their owner. So excluding the single ROW that
    landed on a claimed peak is not enough - it leaves the children behind with
    nothing to belong to, and they invert as ownerless `iso_child` rows with one
    of them relabelled M0. The whole ion has to go.
    """

    @staticmethod
    def _frame() -> pd.DataFrame:
        """One target ion's family: an M0 and two isotopologues."""
        return pd.DataFrame(
            {
                "target_ion_id": ["ion-1", "ion-1", "ion-1", "ion-2"],
                "target_isotope_formula": [
                    "C2H9N4O2",
                    "C1[13C]H9N4O2",
                    "C2H9[15N]N3O2",
                    "C6H13O6",
                ],
                "sample_peak_id": ["p1", "p2", "p3", "p4"],
                "mz": [121.0720, 122.0754, 122.0690, 181.0707],
            }
        )

    def test_claiming_an_m0_drops_its_whole_family(self):
        kept = drop_ions_claimed_elsewhere(self._frame(), {"p1"})

        assert kept["target_ion_id"].tolist() == ["ion-2"]

    def test_another_ion_is_untouched(self):
        kept = drop_ions_claimed_elsewhere(self._frame(), {"p1"})

        assert kept["sample_peak_id"].tolist() == ["p4"]

    def test_a_claimed_child_takes_only_itself(self):
        """Its M0 is still in the ledger, so the rest of the family still has
        something to be children of."""
        kept = drop_ions_claimed_elsewhere(self._frame(), {"p2"})

        assert kept["sample_peak_id"].tolist() == ["p1", "p3", "p4"]

    def test_no_row_survives_on_a_claimed_peak(self):
        """The invariant the ledger needs whichever part of a family was hit:
        one row per peak, and the reagent pass owns these."""
        claimed = {"p1", "p4"}
        kept = drop_ions_claimed_elsewhere(self._frame(), claimed)

        assert not set(kept["sample_peak_id"]) & claimed

    def test_nothing_claimed_changes_nothing(self):
        frame = self._frame()

        assert len(drop_ions_claimed_elsewhere(frame, set())) == len(frame)

    def test_a_drop_scoped_to_some_ions_leaves_the_others_whole(self):
        """The seeded scoring drops only the ions a sample's lists hold before
        it gates (MAS-1047): another ion keeps its rows on claimed peaks, its
        M0's included, and the scoped ion loses its own as an unscoped drop
        takes them."""
        claimed = {"p2", "p4"}
        kept = drop_ions_claimed_elsewhere(self._frame(), claimed, ion_ids={"ion-1"})

        assert kept["sample_peak_id"].tolist() == ["p1", "p3", "p4"]

        kept = drop_ions_claimed_elsewhere(self._frame(), {"p1", "p4"}, ion_ids=[])

        assert len(kept) == len(self._frame())

    def test_a_scoped_ion_whose_m0_is_claimed_goes_whole(self):
        kept = drop_ions_claimed_elsewhere(self._frame(), {"p1"}, ion_ids={"ion-1"})

        assert kept["sample_peak_id"].tolist() == ["p4"]

    def test_only_an_ion_with_a_row_on_a_claimed_peak_is_read_for_its_m0(self):
        """Its M0 is one of its rows: an ion none of whose rows is on a
        claimed peak cannot be claimed, so its family is never read, which on
        a known set the reference lists swell is most of the ions
        (MAS-1274)."""
        from mascope_backend.api.new.peak_assignments import fit_scoring

        frame = pd.concat(
            [
                self._frame(),
                pd.DataFrame(
                    {
                        "target_ion_id": ["ion-3", "ion-3"],
                        "target_isotope_formula": ["C7H5O2", "C6[13C]H5O2"],
                        "sample_peak_id": ["p5", "p6"],
                        "mz": [121.0295, 122.0329],
                    }
                ),
            ],
            ignore_index=True,
        )
        with patch.object(
            fit_scoring, "monoisotopic_row", wraps=fit_scoring.monoisotopic_row
        ) as read:
            kept = drop_ions_claimed_elsewhere(frame, {"p2", "p4"})

        assert sorted(
            call.args[0]["target_ion_id"].iloc[0] for call in read.call_args_list
        ) == [
            "ion-1",
            "ion-2",
        ]
        assert kept["sample_peak_id"].tolist() == ["p1", "p3", "p5", "p6"]


#: The charge-transfer source's channels, by the mechanism ids the rows carry.
ELECTRON = "et"
PROTON = "pt"
HYDRIDE = "ha"
CHANNELS = {ELECTRON: "[M]+.", PROTON: "[M+H]+", HYDRIDE: "[M-H]+"}

#: A monoterpene's ladder as these tests state it: three fragments, each
#: claimable up to three times its stated ratio to the parent's ion.
LADDER = FragmentLadder(
    parent="C10H16",
    label="monoterpene",
    fragments=(
        FragmentIon("C6H8", 1, "[C6H8]+.", literature_ratio=1.0),
        FragmentIon("C6H9", 1, "[C6H9]+", literature_ratio=1.0),
        FragmentIon("C6H7", 1, "[C6H7]+", literature_ratio=1.0),
    ),
    references=("nist",),
)


def committed(
    row_id: str,
    formula: str,
    ion: str,
    mechanism: str,
    *,
    mz: float,
    intensity: float,
    tier: str = "assigned",
    role: str = "M0",
    owner: str | None = None,
    displaced: tuple[str, str] | None = None,
    compound: str | None = None,
    label: str | None = None,
) -> dict:
    """A committed row as a stage builds it; ``displaced`` is a same-ion
    reading the election set aside, as ``(neutral, mechanism id)``."""
    return {
        "peak_assignment_id": row_id,
        "peak_assignment_run_id": "run1",
        "sample_item_id": "sample1",
        "sample_peak_id": f"peak-{row_id}",
        "sample_peak_mz": mz,
        "sample_peak_intensity": intensity,
        "sample_peak_tof": None,
        "role": role,
        "assigned_formula": formula,
        "ion_formula": ion,
        "ionization_mechanism_id": mechanism,
        "isotope_label": label,
        "isotope_formula": None,
        "source": "database" if compound else "untargeted",
        "fit_score": 0.9,
        "mz_error_ppm": 0.3,
        "abundance_error": 0.0,
        "tier": tier,
        "target_compound_id": compound,
        "target_ion_id": None,
        "owner_peak_assignment_id": owner,
        "alternatives": (
            None
            if displaced is None
            else [
                {
                    "assigned_formula": displaced[0],
                    "ionization_mechanism_id": displaced[1],
                    "same_ion": True,
                }
            ]
        ),
        "provenance": {},
    }


def pinene(**kwargs) -> dict:
    """The parent: a monoterpene's radical cation, under its band as it sits
    on the proton-transfer cylinder set, where a bright line reads high."""
    kwargs.setdefault("tier", "below_assignability")
    kwargs.setdefault("intensity", 1.0e5)
    return committed("pinene", "C10H16", "C10H16+", ELECTRON, mz=136.1247, **kwargs)


def c6h8(**kwargs) -> dict:
    """Its fragment at 80.062, which the grid reads as a C6H8 molecule."""
    kwargs.setdefault("intensity", 8.0e4)
    return committed("c6h8", "C6H8", "C6H8+", ELECTRON, mz=80.0621, **kwargs)


def claim(rows: list[dict], minor: frozenset[str] = frozenset()):
    return claim_fragments(
        rows, (LADDER,), notation_by_id=CHANNELS, minor_channels=minor
    )


class TestTheFragmentClaim:
    """A fragment read as a molecule is a partner of the wrong kind: it
    corroborates, doubts and outweighs other readings on the strength of an
    analyte that is not there. It is claimed only where the parent is
    committed, where it is no taller than the parent can make it, and where no
    reading of its ion names a molecule the sample shows on a peak of its own."""

    def test_a_fragment_of_a_committed_parent_is_the_sources_ion(self):
        claims = claim([pinene(), c6h8()])

        assert [row["peak_assignment_id"] for row in claims.rows] == ["pinene"]
        (fragment,) = claims.fragments
        assert fragment["role"] == ROLE_REAGENT
        assert fragment["source"] == SOURCE_REAGENT
        assert fragment["assigned_formula"] is None
        assert fragment["ion_formula"] == "C6H8+"
        assert fragment["ionization_mechanism_id"] is None
        assert fragment["tier"] == TIER_UNASSIGNED
        assert fragment["sample_peak_id"] == "peak-c6h8"
        assert claims.peak_ids == {"peak-c6h8"}
        record = fragment["provenance"]["reagent"]
        assert (record["kind"], record["family"]) == (KIND_FRAGMENT, FAMILY_FRAGMENT)
        assert record["ion"] == "[C6H8]+."
        assert record["references"] == ["nist"]
        assert record["parent"]["formula"] == "C10H16"
        assert record["parent"]["ratio"] == pytest.approx(0.8)
        assert record["read_as"] == {
            "formula": "C6H8",
            "ionization": "[M]+.",
            "tier": "assigned",
        }
        assert claims.summary["claimed"] == 1
        # A parent under its band is still the parent: the claim reads its
        # height, not its fit.
        assert claims.summary["parents"] == [
            {"formula": "C10H16", "peak_mz": 136.1247, "tier": "below_assignability"}
        ]

    def test_the_fragments_own_line_is_measured_against_its_mass(self):
        # Not against the molecule the stage read it as, whose ion is the same
        # composition, but as a reagent row is measured: from the ion's mass.
        row = c6h8()
        row["sample_peak_mz"] = ion_mz("C6H8", 1) * (1 + 1.5e-6)
        (fragment,) = claim([pinene(), row]).fragments

        assert fragment["mz_error_ppm"] == pytest.approx(1.5, abs=1e-3)

    def test_its_isotopologue_lines_go_with_it(self):
        line = committed(
            "c6h8-13c",
            "C6H8",
            "[13C]C5H8+",
            ELECTRON,
            mz=81.0655,
            intensity=5.0e3,
            role="iso_child",
            owner="c6h8",
            label="13C",
        )
        line["abundance_error"] = 0.12
        claims = claim([pinene(), c6h8(), line])

        assert [row["peak_assignment_id"] for row in claims.rows] == ["pinene"]
        assert [row["isotope_label"] for row in claims.fragments] == [None, "13C"]
        assert all(row["role"] == ROLE_REAGENT for row in claims.fragments)
        fragment, claimed_line = claims.fragments
        # Folded under the fragment as it was under the reading it replaces,
        # and read against the envelope the stage measured it on.
        assert fragment["owner_peak_assignment_id"] is None
        assert (
            claimed_line["owner_peak_assignment_id"] == fragment["peak_assignment_id"]
        )
        assert claimed_line["abundance_error"] == pytest.approx(0.12)
        assert fragment["abundance_error"] is None
        assert "read_as" not in claimed_line["provenance"]["reagent"]
        assert claims.summary["claimed_isotopologues"] == 1

    def test_without_its_parent_nothing_is_claimed(self):
        rows = [c6h8()]
        claims = claim(rows)

        assert claims.rows == rows
        assert claims.fragments == []
        assert claims.summary["parents"] == []

    def test_an_opportunistic_channel_makes_no_parent(self):
        # Pinene read only as protonated, where proton transfer is a channel
        # the run opened for itself: no partner, and no parent either.
        parent = committed(
            "pinene", "C10H16", "C10H17+", PROTON, mz=137.1325, intensity=1.0e5
        )
        claims = claim([parent, c6h8()], minor=frozenset({"[M+H]+"}))

        assert claims.fragments == []

    def test_a_peak_taller_than_the_parent_can_make_it_is_left(self):
        # Three times the stated ratio is the allowance; five is something else
        # standing on the fragment's mass.
        claims = claim([pinene(), c6h8(intensity=5.0e5)])

        assert claims.fragments == []
        assert claims.summary["held"]["taller_than_ladder"] == 1

    def test_a_molecule_the_sample_shows_on_a_peak_of_its_own_keeps_its_ion(self):
        # C6H7+ is the ladder's and protonated benzene's. Benzene's own radical
        # cation is a peak outside the ladder, so the ion stays benzene's.
        protonated_benzene = committed(
            "c6h7",
            "C6H6",
            "C6H7+",
            PROTON,
            mz=79.0542,
            intensity=5.0e4,
            displaced=("C6H8", HYDRIDE),
        )
        benzene = committed(
            "benzene", "C6H6", "C6H6+", ELECTRON, mz=78.0464, intensity=2.0e4
        )
        claims = claim([pinene(), protonated_benzene, benzene])

        assert claims.fragments == []
        assert claims.summary["held"]["shown_elsewhere"] == 1

    def test_a_molecule_the_mass_gate_holds_under_candidate_shows_nothing(self):
        # The one test of "the sample shows this molecule"
        # (engine.shows_molecule) reads a row's tier under the mass gate's
        # ceiling, as the partner gate and the cross-channel pass read it: a
        # benzene row the gate holds below assignability shows nothing, so the
        # ion is the ladder's.
        protonated_benzene = committed(
            "c6h7", "C6H6", "C6H7+", PROTON, mz=79.0542, intensity=5.0e4
        )
        benzene = committed(
            "benzene", "C6H6", "C6H6+", ELECTRON, mz=78.0464, intensity=2.0e4
        )
        benzene["provenance"]["mass_gate"] = {"ceiling": "below_assignability"}
        claims = claim([pinene(), protonated_benzene, benzene])

        assert claims.summary["held"]["shown_elsewhere"] == 0
        assert [f["sample_peak_id"] for f in claims.fragments] == ["peak-c6h7"]

    def test_so_does_a_reading_the_election_displaced(self):
        # The ion elected as C6H8 less a hydride, with protonated benzene the
        # reading it set aside: benzene shown on a peak of its own keeps the
        # ion off the ladder whichever reading the election took.
        row = committed(
            "c6h7",
            "C6H8",
            "C6H7+",
            HYDRIDE,
            mz=79.0542,
            intensity=5.0e4,
            displaced=("C6H6", PROTON),
        )
        benzene = committed(
            "benzene", "C6H6", "C6H6+", ELECTRON, mz=78.0464, intensity=2.0e4
        )
        claims = claim([pinene(), row, benzene])

        assert claims.fragments == []
        assert claims.summary["held"]["shown_elsewhere"] == 1

    def test_a_molecule_the_sample_shows_only_below_candidate_does_not(self):
        protonated_benzene = committed(
            "c6h7", "C6H6", "C6H7+", PROTON, mz=79.0542, intensity=5.0e4
        )
        benzene = committed(
            "benzene",
            "C6H6",
            "C6H6+",
            ELECTRON,
            mz=78.0464,
            intensity=2.0e4,
            tier="below_assignability",
        )
        claims = claim([pinene(), protonated_benzene, benzene])

        assert [row["sample_peak_id"] for row in claims.fragments] == ["peak-c6h7"]

    def test_the_ladders_own_peaks_show_nothing(self):
        # C6H8 read through a proton on 81.070 is another of the parent's
        # fragments, not the sample showing C6H8: both are claimed.
        protonated = committed(
            "c6h9", "C6H8", "C6H9+", PROTON, mz=81.0699, intensity=9.0e4
        )
        claims = claim([pinene(), c6h8(), protonated])

        assert sorted(row["sample_peak_id"] for row in claims.fragments) == [
            "peak-c6h8",
            "peak-c6h9",
        ]
        assert [row["peak_assignment_id"] for row in claims.rows] == ["pinene"]

    def test_the_parents_own_peaks_are_never_taken(self):
        protonated_parent = committed(
            "pinene-h", "C10H16", "C10H17+", PROTON, mz=137.1325, intensity=4.0e4
        )
        claims = claim([pinene(), protonated_parent, c6h8()])

        assert [row["peak_assignment_id"] for row in claims.rows] == [
            "pinene",
            "pinene-h",
        ]

    def test_a_parents_own_ion_is_never_its_fragment(self):
        # A ladder may name an ion the parent is also read as: C10H15+ is a
        # monoterpene's hydrogen-loss fragment and the monoterpene less a
        # hydride. Read that way, through the mode's own channel, the row is the
        # parent, not a fragment of it.
        ladder = FragmentLadder(
            parent="C10H16",
            label="monoterpene",
            fragments=(FragmentIon("C10H15", 1, "[C10H15]+", literature_ratio=1.0),),
            references=("nist",),
        )
        less_a_hydride = committed(
            "pinene-h", "C10H16", "C10H15+", HYDRIDE, mz=135.1168, intensity=5.0e4
        )
        claims = claim_fragments(
            [pinene(), less_a_hydride], (ladder,), notation_by_id=CHANNELS
        )

        assert claims.fragments == []
        assert len(claims.rows) == 2

    def test_a_target_library_compound_keeps_its_peak(self):
        claims = claim([pinene(), c6h8(compound="tc-1")])

        assert claims.fragments == []
        assert claims.summary["held"]["target_library"] == 1

    def test_the_rows_passed_in_are_not_modified(self):
        rows = [pinene(), c6h8()]
        before = copy.deepcopy(rows)
        claim(rows)

        assert rows == before

    def test_a_profile_with_no_ladder_claims_nothing(self):
        rows = [pinene(), c6h8()]
        claims = claim_fragments(rows, (), notation_by_id=CHANNELS)

        assert claims.rows == rows
        assert (claims.fragments, claims.peak_ids) == ([], set())

    def test_the_run_records_what_the_claim_took(self):
        from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
        from mascope_backend.api.new.peak_assignments.row_terms import FRAGMENTS_KEY

        claims = claim([pinene(), c6h8()])
        stored = run_config._stored_run_config(
            PeakAssignmentConfig(), fragments=claims.summary
        )
        assert stored[FRAGMENTS_KEY]["claims"] == [
            {
                "ion": "[C6H8]+.",
                "mz": 80.0621,
                "parent": "C10H16",
                "ratio": 0.8,
                "read_as": "C6H8",
            }
        ]
        assert FRAGMENTS_KEY not in run_config._stored_run_config(
            PeakAssignmentConfig()
        )

    def test_the_shipped_ladder_on_the_proton_transfer_cylinder(self):
        # A proton-transfer file of the certified cylinder, heights as the
        # pass-9 ledger shows them: pinene's radical cation under its band,
        # its C6H8+. read as a molecule the bottle does not hold, and three
        # fragment masses that are also a certified component's ion, each with
        # the component's own radical cation on a peak of its own.
        rows = [
            pinene(intensity=1.5e4),
            c6h8(intensity=1.2e4),
            committed(
                "c6h7",
                "C6H6",
                "C6H7+",
                PROTON,
                mz=79.0542,
                intensity=3.6e4,
                displaced=("C6H8", HYDRIDE),
            ),
            committed(
                "benzene", "C6H6", "C6H6+", ELECTRON, mz=78.0464, intensity=8.8e3
            ),
            committed("c7h9", "C7H8", "C7H9+", PROTON, mz=93.0699, intensity=1.5e5),
            committed(
                "toluene", "C7H8", "C7H8+", ELECTRON, mz=92.0621, intensity=1.8e5
            ),
            committed(
                "c5h7",
                "C5H6",
                "C5H7+",
                PROTON,
                mz=67.0542,
                intensity=6.4e4,
                displaced=("C5H8", HYDRIDE),
            ),
            committed(
                "isoprene", "C5H8", "C5H8+", ELECTRON, mz=68.0621, intensity=5.0e4
            ),
        ]
        claims = claim_fragments(
            rows,
            fragment_ladders_for("EASYIC_POS"),
            notation_by_id=CHANNELS,
            minor_channels=frozenset({"[M-H]+"}),
        )

        assert [row["sample_peak_id"] for row in claims.fragments] == ["peak-c6h8"]
        # C5H7+ stands 4.3 times pinene's ion: inside the three-fold allowance
        # over the spectrum's 1.5, so it is the reading, not the ratio, that
        # keeps it isoprene's.
        assert claims.summary["held"] == {
            "taller_than_ladder": 0,
            "shown_elsewhere": 3,
            "target_library": 0,
        }

    def test_a_fragment_claimed_is_no_rival_to_the_declared_reading(self):
        # The proton-transfer cylinder set's case: protonated benzene through
        # the mode's own proton transfer, whose hydride reading names C6H8, and
        # C6H8 seen fifty times as brightly as benzene through electron
        # transfer - on the monoterpene's fragment. Read as a molecule, the
        # fragment holds benzene at candidate; read as the fragment it is, it
        # doubts nothing, and benzene's own radical cation settles the ion.
        def ledger() -> list[dict]:
            return [
                pinene(),
                committed(
                    "c6h7",
                    "C6H6",
                    "C6H7+",
                    PROTON,
                    mz=79.0542,
                    intensity=1.0e4,
                    displaced=("C6H8", HYDRIDE),
                ),
                committed(
                    "benzene", "C6H6", "C6H6+", ELECTRON, mz=78.0464, intensity=1.0e3
                ),
                c6h8(intensity=5.0e4),
            ]

        def benzene_row(rows: list[dict]) -> dict:
            apply_cross_channel(
                rows,
                notation_by_id=CHANNELS,
                minor_channels=frozenset({"[M-H]+"}),
            )
            return next(row for row in rows if row["peak_assignment_id"] == "c6h7")

        unclaimed = benzene_row(ledger())
        assert unclaimed["tier"] == "candidate"
        assert unclaimed["provenance"]["cross_channel"]["reason"] == (
            REASON_AMBIGUOUS_ADDUCT
        )

        claims = claim(ledger(), minor=frozenset({"[M-H]+"}))
        assert [row["sample_peak_id"] for row in claims.fragments] == ["peak-c6h8"]
        claimed = benzene_row(claims.rows)
        assert claimed["tier"] == "assigned"
        assert claimed["provenance"]["cross_channel"][SAME_ION_SETTLED]["by"] == (
            SETTLED_BY_SECOND_CHANNEL
        )


# --- the ladders --------------------------------------------------------------


class TestTheLadderClaim:
    """The source's solvent ladders and the reagent's water ladder, claimed
    beside the cluster claim and written as its rows are (step 3.3d)."""

    #: The fluoranthene beam, the base peak, and an ethanol ladder above
    #: protonated ethanol: the dimer no stage can read.
    ETHANOL = (("C16H10", 1, 1e7), ("C2H7O", 1, 1e6), ("C4H13O2", 1, 2e6))

    def test_a_rung_is_a_reagent_row_with_its_ladder(self):
        peaks = _peaks(*self.ETHANOL)
        rows, claimed, _ = _run_pre_pass(peaks, "EASYIC_POS", "orbi")

        (rung,) = [
            row
            for row in rows
            if row["ion_formula"] == "C4H13O2+" and row["isotope_label"] is None
        ]
        assert (rung["role"], rung["assigned_formula"], rung["tier"]) == (
            ROLE_REAGENT,
            None,
            TIER_UNASSIGNED,
        )
        reagent = rung["provenance"]["reagent"]
        assert (reagent["ion"], reagent["family"]) == ("[(C2H6O)2+H]+", "solvent")
        assert reagent["references"] == ["nist", "lar82"]
        assert reagent["ladder"]["grew_from"]["ion"] == "[C2H6O+H]+"
        assert reagent["ladder"]["below"]["step"] == "C2H6O"
        # Its isotope lines fold under it, and every one leaves the stages.
        lines = [
            row
            for row in rows
            if row["owner_peak_assignment_id"] == rung["peak_assignment_id"]
        ]
        assert lines and {row["isotope_label"] for row in lines} >= {"13C"}
        assert {rung["sample_peak_id"]} | {row["sample_peak_id"] for row in lines} <= (
            claimed
        )
        # The core is the stages' to read.
        core = peaks.loc[(peaks["mz"] - ion_mz("C2H7O", 1)).abs().idxmin()]
        assert core["sample_peak_id"] not in claimed

    def test_the_ladder_reads_the_runs_channels(self):
        """The acetone dimer is also protonated C6H12O2, whose radical cation
        stands at a sixth of the acetone core. A run that reads protons alone
        has nothing else to show the molecule by, and the ladder takes the
        peak; one that also reads electron transfer sees the molecule's own
        ion, and the rung is left to the stages."""
        peaks = _peaks(
            ("C16H10", 1, 1e7),
            ("C3H7O", 1, 3e6),
            ("C6H13O2", 1, 1e5),
            ("C6H12O2", 1, 5e5),
        )

        def dimer_claimed(channels):
            rows, _, _ = _run_pre_pass(peaks, "EASYIC_POS", "orbi", channels=channels)
            return any(row["ion_formula"] == "C6H13O2+" for row in rows)

        assert dimer_claimed(("[M+H]+",))
        assert not dimer_claimed(("[M+H]+", "[M]+."))

    def test_a_hydride_bound_rung_needs_the_hydride_channel(self):
        peaks = _peaks(("C16H10", 1, 1e7), ("C2H5O", 1, 1e6), ("C4H11O2", 1, 5e5))

        def rung_claimed(channels):
            rows, _, _ = _run_pre_pass(peaks, "EASYIC_POS", "orbi", channels=channels)
            return any(row["ion_formula"] == "C4H11O2+" for row in rows)

        assert rung_claimed(("[M]+.", "[M-H]+"))
        assert not rung_claimed(("[M]+.",))

    def test_the_rungs_do_not_move_the_reagent_lines_offset(self):
        """The nitrate dimer core's hydrates are the reagent's family, but the
        offset is read off the library's lines, where it was measured: here the
        library's lines sit on their masses and the hydrates 2.5 ppm high."""
        frame = _peaks(("NO3", -1, 1e7), ("HN2O6", -1, 3e6), ("H2N3O9", -1, 1e6))
        hydrates = _peaks(("H4N3O10", -1, 2e5), ("H6N3O11", -1, 5e4))
        hydrates["mz"] *= 1.0 + 2.5e-6
        peaks = pd.concat([frame, hydrates], ignore_index=True).sort_values(
            "mz", ignore_index=True
        )
        peaks["sample_peak_id"] = [f"p{index}" for index in range(len(peaks))]
        rows, _, offset = _run_pre_pass(peaks, "NO3", "orbi", channels=("[M+NO3]-",))

        ions = {row["provenance"]["reagent"]["ion"] for row in rows}
        assert {"[NO3+2xHNO3+H2O]-", "[NO3+2xHNO3+2xH2O]-"} <= ions
        rungs = {
            row["peak_assignment_id"]
            for row in rows
            if "ladder" in row["provenance"]["reagent"]
        }
        library = [
            row
            for row in rows
            if row["peak_assignment_id"] not in rungs
            and row["owner_peak_assignment_id"] not in rungs
        ]
        assert offset.mu_ppm == pytest.approx(0.0, abs=0.05)
        assert offset.lines == len(library) < len(rows)

    def test_each_profile_climbs_its_own_ladders(self):
        rows, _, _ = _run_pre_pass(_peaks(*self.ETHANOL), "UR", "orbi")

        # The urea source lists the same solvents, so its ladder holds too...
        assert any(row["ion_formula"] == "C4H13O2+" for row in rows)
        # ...and a source that lists none claims no rung.
        rows, _, _ = _run_pre_pass(_peaks(*self.ETHANOL), "none", "orbi")
        assert rows == []

    def test_the_claim_stands_down_with_nothing_to_climb_or_correct_by(self):
        peaks = _peaks(*self.ETHANOL)
        ladders = ion_ladders_for("EASYIC_POS")
        common = {"claimed": [], "channels": ["[M]+."], "claim_ppm": ORBI_PPM}

        assert claim_ladder_peaks(peaks, (), calibration=CALIBRATION, **common) == (
            [],
            None,
        )
        assert claim_ladder_peaks(peaks, ladders, calibration=None, **common) == (
            [],
            None,
        )
        assert claim_ladder_peaks(
            peaks.iloc[:0], ladders, calibration=CALIBRATION, **common
        ) == ([], None)
        rungs, summary = claim_ladder_peaks(
            peaks, ladders, calibration=CALIBRATION, **common
        )
        assert [hit.cluster.label for hit in rungs if not hit.is_isotopologue] == [
            "[(C2H6O)2+H]+"
        ]
        assert summary["claimed"] == 1

    def test_no_rung_takes_a_peak_the_cluster_claim_took(self):
        peaks = _peaks(*self.ETHANOL)
        dimer = int((peaks["mz"] - ion_mz("C4H13O2", 1)).abs().idxmin())
        taken = SimpleNamespace(index=dimer)

        rungs, _ = claim_ladder_peaks(
            peaks,
            ion_ladders_for("EASYIC_POS"),
            calibration=CALIBRATION,
            claimed=[taken],
            channels=["[M]+."],
            claim_ppm=ORBI_PPM,
        )
        assert rungs == []


#: A calibration the anchors would give a spectrum on its masses.
CALIBRATION = ReagentCalibration(0.0, ORBI_PPM)


class TestARungsLinesFromTheBackend:
    """The claim hands the file's resolving power and the reagent's purity to
    the rung's isotope lines, as the cluster claim does."""

    @staticmethod
    def _frame(core: str, hydrate: str, reagent: str, resolution, purity):
        """A nitrate dimer core and its hydrate's resolved envelope."""
        from mascope_tools.composition.reagents import DEFAULT_ISOTOPOLOGUE_MIN_RELATIVE

        rows = [
            {"mz": float(m), "intensity": h}
            for m, h in ((ion_mz(reagent, -1), 1e7), (ion_mz(core, -1), 3e6))
        ]
        lines_mz, lines_share, _ = predict_resolved_isotopes(
            hydrate, -1, DEFAULT_ISOTOPOLOGUE_MIN_RELATIVE, resolution, purity
        )
        rows += [
            {"mz": float(m), "intensity": 3e5 * float(share) / float(lines_share[0])}
            for m, share in zip(lines_mz, lines_share)
        ]
        frame = pd.DataFrame(sorted(rows, key=lambda row: row["mz"]))
        frame.insert(0, "sample_peak_id", [f"p{index}" for index in range(len(frame))])
        return frame

    @staticmethod
    def _lines(peaks, profile, reagent, **kwargs) -> list[str]:
        rungs, _ = claim_ladder_peaks(
            peaks,
            ion_ladders_for(profile),
            calibration=CALIBRATION,
            claimed=[],
            channels=[f"[M+{reagent}]-"],
            claim_ppm=ORBI_PPM,
            **kwargs,
        )
        assert any(not hit.is_isotopologue for hit in rungs)
        return [hit.isotope_label for hit in rungs if hit.is_isotopologue]

    def test_at_the_files_resolution(self):
        peaks = self._frame("H2N3O9", "H4N3O10", "NO3", tof, None)

        assert "15N" in self._lines(peaks, "NO3", "NO3", resolution=tof)
        assert "15N" not in self._lines(peaks, "NO3", "NO3")

    def test_at_the_reagents_purity(self):
        peaks = self._frame("H2O9^N3", "H4O10^N3", "^NO3", None, 0.9)

        assert "14N" in self._lines(peaks, "NO3_15N", "^NO3", purity=0.9)
        assert "14N" not in self._lines(peaks, "NO3_15N", "^NO3")


class TestTheReadingChangesSettleBeforeTheFragmentClaimIsKept:
    """The fragment claim reads the ledger the partner gate settled, and a
    claim takes its rows off and runs the changes again
    (``judging_loop.Judging.judge``): a fragment read as a molecule is no partner
    on the ledger the caps judge."""

    NOTATIONS = {**CHANNELS, "nh4": "[M+NH4]+"}
    GATED = frozenset({"[M+NH4]+"})

    def _gated(self) -> dict:
        # Benzene through an opportunistic channel, whose ion also reads as
        # C6H9N through the mode's own proton.
        row = committed(
            "gated",
            "C6H6",
            "C6H10N+",
            "nh4",
            mz=96.0808,
            intensity=3.0e4,
            displaced=("C6H9N", PROTON),
        )
        row["alternatives"][0]["plausibility"] = 1.0
        row["provenance"] = {"plausibility": 1.0, "evidence": 0.9}
        return row

    def _settle(self, rows, ladders=(LADDER,), notations=None, gated=None):
        """A judging round's refit and reading changes over ``rows``, the mass
        gate's measurement counting the rows it is given."""
        notations = self.NOTATIONS if notations is None else notations
        gated = self.GATED if gated is None else gated
        from unittest.mock import patch

        measured = []

        def measure(ledger, **_):
            measured.append(len(ledger))
            return {}, None

        judging = judging_loop.Judging(
            rows,
            model=MeasurementModel.v1(SampleMassAccuracy(), 1.0),
            fallback_sigma_ppm=1.0,
            notation_by_id=notations,
            mz_tolerance_ppm=5.0,
            abundance_floor=0.01,
            max_alternatives=5,
            minor_channels=gated,
            partner_gated_channels=gated,
            tier_bands={"assigned": 0.75, "candidate": 0.45},
            fragment_ladders=ladders,
        )
        with patch.object(
            judging_loop,
            "measure_mass_gate",
            side_effect=measure,
        ):
            judging.refit()
            judging.judge()
        return judging, measured

    def _protonated_benzene(self) -> dict:
        # The ladder's C6H7+, read as protonated benzene: it shows benzene,
        # until the claim reads it as the parent's fragment.
        return committed(
            "c6h7",
            "C6H6",
            "C6H7+",
            PROTON,
            mz=79.0542,
            intensity=5.0e4,
            tier="candidate",
        )

    def test_a_fragment_is_no_partner_once_it_is_claimed(self):
        settled, measured = self._settle(
            [pinene(), self._protonated_benzene(), self._gated()]
        )

        assert [f["sample_peak_id"] for f in settled.fragments.fragments] == [
            "peak-c6h7"
        ]
        assert settled.fragments.summary["claimed"] == 1
        assert settled.fragments.rows is settled.judged
        (gated,) = [r for r in settled.judged if r["peak_assignment_id"] == "gated"]
        # With the fragment gone nothing shows benzene, so the gate gives the
        # ion the mode's own reading.
        assert (gated["assigned_formula"], gated["ionization_mechanism_id"]) == (
            "C6H9N",
            PROTON,
        )
        assert "c6h7" not in {r["peak_assignment_id"] for r in settled.judged}
        # Measured twice: the claimed rows leave before the second measurement.
        assert measured == [3, 2]

    def test_what_the_claim_took_is_counted_once_over_its_passes(self):
        # The fragment's own 13C line goes with it, and the round records the
        # claim once, whichever pass of it took the rows.
        line = committed(
            "c6h7-13c",
            "C6H6",
            "[13C]C5H7+",
            PROTON,
            mz=80.0576,
            intensity=3.0e3,
            tier="candidate",
            role="iso_child",
            owner="c6h7",
            label="13C",
        )
        settled, measured = self._settle(
            [pinene(), self._protonated_benzene(), line, self._gated()]
        )

        summary = settled.fragments.summary
        assert (summary["claimed"], summary["claimed_isotopologues"]) == (1, 1)
        assert len(summary["claims"]) == 1
        assert {row["sample_peak_id"] for row in settled.fragments.fragments} == {
            "peak-c6h7",
            "peak-c6h7-13c",
        }
        assert measured == [4, 2]

    def test_a_round_that_claims_settles_as_one_that_never_held_the_fragment(
        self,
    ):
        # The changes run again from the round's rows as it began, not from
        # the ledger the first pass settled: nothing the fragment decided
        # while it stood as a molecule survives its claim.
        claimed, _ = self._settle([pinene(), self._protonated_benzene(), self._gated()])
        never, _ = self._settle([pinene(), self._gated()])

        assert claimed.judged == never.judged
        assert claimed.partner_gate == never.partner_gate

    def test_a_swap_the_fragment_made_is_not_kept_once_it_is_claimed(self):
        # An ion read through one gated channel, whose only other reading is
        # benzene through another: while the fragment stands as protonated
        # benzene, the gate takes benzene; once the claim reads it as the
        # parent's, the round starts again from the row as it came, and the
        # gate keeps the reading it was given, as on a ledger that never held
        # the fragment.
        notations = {**self.NOTATIONS, "g2": "[M+CH5N]+"}
        gated = frozenset({"[M+NH4]+", "[M+CH5N]+"})
        row = committed(
            "r",
            "C5H5N",
            "C6H10N+",
            "g2",
            mz=96.0808,
            intensity=3.0e4,
            displaced=("C6H6", "nh4"),
        )
        row["alternatives"][0]["plausibility"] = 1.0
        row["provenance"] = {"plausibility": 1.0, "evidence": 0.9}

        claimed, _ = self._settle(
            [pinene(), self._protonated_benzene(), copy.deepcopy(row)],
            notations=notations,
            gated=gated,
        )
        never, _ = self._settle(
            [pinene(), copy.deepcopy(row)], notations=notations, gated=gated
        )
        held, _ = self._settle(
            [pinene(), self._protonated_benzene(), copy.deepcopy(row)],
            ladders=(),
            notations=notations,
            gated=gated,
        )

        # Without the claim the fragment is benzene's partner, and the swap is
        # made: the case the restart has to undo.
        (swapped,) = [r for r in held.judged if r["peak_assignment_id"] == "r"]
        assert swapped["assigned_formula"] == "C6H6"
        (kept,) = [r for r in claimed.judged if r["peak_assignment_id"] == "r"]
        assert kept["assigned_formula"] == "C5H5N"
        assert claimed.judged == never.judged

    def test_without_a_ladder_the_rows_are_settled_once(self):
        rows = [pinene(), self._protonated_benzene(), self._gated()]
        settled, measured = self._settle(rows, ladders=())

        # The round's own copy, measured once and not copied again.
        assert settled.judged is settled.applied
        assert measured == [3]
        assert settled.fragments.fragments == []
        # On this ledger protonated benzene shows benzene: the reading stands.
        assert settled.judged[2]["provenance"]["partner_gate"]["partner"] is True
        # The rows given are never modified.
        assert "partner_gate" not in rows[2]["provenance"]
