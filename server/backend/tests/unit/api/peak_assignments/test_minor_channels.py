"""How an opportunistic secondary channel is treated once it is searched.

The fingerprint that decides whether a channel is searched at all is covered in
``libraries/tools``. What is pinned here is what the engine does with a channel
it opened for itself: it must not let one win a peak the mode's own chemistry
explains equally well, and it must not let one hand out the ledger's strongest
word on its own authority.
"""

import itertools
from dataclasses import replace
from types import SimpleNamespace

import pandas as pd
import pytest

from mascope_backend.api.new.peak_assignments import engine as engine_module
from mascope_backend.api.new.peak_assignments import (
    judging_loop,
    partner_gate,
    sample_mechanisms,
)
from mascope_backend.api.new.peak_assignments import service as service_module
from mascope_backend.api.new.peak_assignments.config import PeakAssignmentConfig
from mascope_backend.api.new.peak_assignments.cross_channel import (
    REASON_AMBIGUOUS_ADDUCT,
    apply_cross_channel,
    read_cross_channel,
)
from mascope_backend.api.new.peak_assignments.engine import (
    PARTNER_ANY_CHANNEL,
    SecondChannelRule,
    cap_second_channel,
    listed_formula_identities,
)
from mascope_backend.api.new.peak_assignments.mass_gate import cap_mass_gate
from mascope_backend.api.new.peak_assignments.partner_gate import (
    PARTNER_GATE_KEPT,
    PARTNER_GATE_LIST,
    apply_partner_gates,
)
from mascope_backend.api.new.peak_assignments.profiles import (
    ResolvedProfile,
    resolve_profile,
    with_secondary_channels,
)
from mascope_backend.api.new.peak_assignments.sample_mechanisms import (
    _notation_by_id,
    _readable,
    _searched_mechanisms,
    _untargeted_ionization_notations,
    _without_unreadable,
    given_secondary_channels,
)
from mascope_backend.api.new.peak_assignments.tiers import TIER_ASSIGNED, TIER_CANDIDATE
from mascope_backend.api.new.peak_assignments.untargeted_rows import (
    untargeted_matches_to_peak_assignments,
)
from mascope_tools.composition.mass_accuracy import SampleMassAccuracy
from mascope_tools.composition.measurement_model import MeasurementModel


MECHANISM_IDS = {"[M+H]+": "im-h", "[M+NH4]+": "im-nh4"}
UREA = ["[M+H]+", "[M+CH4N2O+H]+"]


def _peaks(*specs):
    return pd.DataFrame(
        [
            {"sample_peak_id": pid, "mz": mz, "intensity": intensity}
            for pid, mz, intensity in specs
        ]
    )


def _match(mz, formula, ion, mechanism, score, isotope_label="M0"):
    return {
        "mz": mz,
        "formula": formula,
        "ion": ion,
        "ionization_mechanism": mechanism,
        "isotopic_pattern_score": score,
        "isotope_label": isotope_label,
        "other_candidates": "",
        "mz_error_ppm": 0.0,
        "intensity_error": 0.0,
    }


def _assign(matches, peaks, minor=frozenset({"[M+NH4]+"}), listed=None):
    """The untargeted stage's rows, judged by the second-channel cap as a
    run's caps judge them once the reading changes have settled."""
    rows = untargeted_matches_to_peak_assignments(
        pd.DataFrame(matches),
        peaks_df=peaks,
        sample_item_id="si-1",
        peak_assignment_run_id="run-1",
        candidate_threshold=0.45,
        assigned_threshold=0.75,
        mechanism_id_by_notation=MECHANISM_IDS,
        max_alternatives=5,
        minor_channels=minor,
    )
    cap_second_channel(
        rows,
        notation_by_id={mid: n for n, mid in MECHANISM_IDS.items()},
        minor_channels=frozenset(minor),
        listed_formulas=listed or frozenset(),
    )
    return rows


class TestTheCrossCompositionContest:
    """Two compositions landing on one observed peak, where an opportunistic
    channel loses a tie.

    Which READING of a peak wins - the same ion split as X.[M+NH4]+ or as
    (X+NH3).[M+H]+ - is the same-ion policy's decision in the finder, not this
    rule's, and the two must not re-rank each other."""

    def test_a_tie_goes_to_the_modes_own_channel(self):
        peaks = _peaks(("p1", 200.0, 1.0e6))
        rows = _assign(
            [
                _match(200.0, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.9),
                _match(200.0, "C6H9NO2", "C6H10NO2+", "[M+H]+", 0.9),
            ],
            peaks,
        )
        assert [r["assigned_formula"] for r in rows] == ["C6H9NO2"]
        # The loser is kept, so the peak still shows both readings.
        assert rows[0]["alternatives"][0]["assigned_formula"] == "C9H14O3"

    def test_a_secondary_channel_still_wins_on_better_evidence(self):
        peaks = _peaks(("p1", 200.0, 1.0e6))
        rows = _assign(
            [
                _match(200.0, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.95),
                _match(200.0, "C6H9NO2", "C6H10NO2+", "[M+H]+", 0.60),
            ],
            peaks,
        )
        assert [r["assigned_formula"] for r in rows] == ["C9H14O3"]

    def test_without_a_minor_set_the_order_is_unchanged(self):
        peaks = _peaks(("p1", 200.0, 1.0e6))
        rows = _assign(
            [
                _match(200.0, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.9),
                _match(200.0, "C6H9NO2", "C6H10NO2+", "[M+H]+", 0.9),
            ],
            peaks,
            minor=frozenset(),
        )
        assert [r["assigned_formula"] for r in rows] == ["C6H9NO2"]


class TestTheCorroborationCap:
    def test_an_uncorroborated_secondary_winner_is_capped(self):
        peaks = _peaks(("p1", 200.0, 1.0e6))
        rows = _assign([_match(200.0, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.99)], peaks)
        assert rows[0]["tier"] == TIER_CANDIDATE
        assert rows[0]["provenance"]["minor_channel"] == {
            "corroborated_by": None,
            "capped": True,
            "isotopologue": False,
        }

    def test_an_isotopologue_alone_does_not_lift_the_cap(self):
        # Step 3.4: a 13C line proves the ion's carbon count, never which
        # neutral clustered with the channel's carrier.
        peaks = _peaks(("p1", 200.0, 1.0e6), ("p2", 201.0034, 1.0e5))
        rows = _assign(
            [
                _match(200.0, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.99),
                _match(201.0034, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.99, "13C"),
            ],
            peaks,
        )
        (m0,) = [r for r in rows if r["role"] == "M0"]
        assert m0["tier"] == TIER_CANDIDATE
        assert m0["provenance"]["minor_channel"] == {
            "corroborated_by": None,
            "capped": True,
            "isotopologue": True,
        }
        # The line is still the row's, and still counts toward its band.
        (line,) = [r for r in rows if r["role"] == "iso_child"]
        assert line["owner_peak_assignment_id"] == m0["peak_assignment_id"]

    @pytest.mark.parametrize("with_line", [False, True], ids=["alone", "with_line"])
    def test_a_list_naming_the_neutral_corroborates(self, with_line):
        specs = [("p1", 200.0, 1.0e6)]
        matches = [_match(200.0, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.99)]
        if with_line:
            specs.append(("p2", 201.0034, 1.0e5))
            matches.append(
                _match(201.0034, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.99, "13C")
            )
        rows = _assign(matches, _peaks(*specs), listed=frozenset({"C9H14O3"}))
        (m0,) = [r for r in rows if r["role"] == "M0"]
        assert m0["tier"] == TIER_ASSIGNED
        assert m0["provenance"]["minor_channel"] == {
            "corroborated_by": "list",
            "capped": False,
            "isotopologue": with_line,
        }

    def test_a_list_naming_another_neutral_does_not(self):
        peaks = _peaks(("p1", 200.0, 1.0e6))
        rows = _assign(
            [_match(200.0, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.99)],
            peaks,
            listed=frozenset({"C9H16O3"}),
        )
        assert rows[0]["tier"] == TIER_CANDIDATE
        assert rows[0]["provenance"]["minor_channel"]["corroborated_by"] is None

    def test_a_list_is_read_by_composition_not_spelling(self):
        listed = listed_formula_identities(
            pd.DataFrame({"target_compound_formula": ["O3C9H14", None]})
        )
        assert listed == frozenset({"C9H14O3"})
        rows = _assign(
            [_match(200.0, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.99)],
            _peaks(("p1", 200.0, 1.0e6)),
            listed=listed,
        )
        assert rows[0]["provenance"]["minor_channel"]["corroborated_by"] == "list"

    def test_the_list_is_named_before_a_second_channel(self):
        # The list is the corroboration no later pass takes away, so it is the
        # one recorded where both hold.
        peaks = _peaks(("p1", 200.0, 1.0e6), ("p2", 300.0, 5.0e5))
        rows = _assign(
            [
                _match(200.0, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.99),
                _match(300.0, "C9H14O3", "C9H15O3+", "[M+H]+", 0.99),
            ],
            peaks,
            listed=frozenset({"C9H14O3"}),
        )
        minor = [r for r in rows if r["ionization_mechanism_id"] == "im-nh4"][0]
        assert minor["provenance"]["minor_channel"]["corroborated_by"] == "list"

    def test_the_same_neutral_on_a_primary_channel_corroborates(self):
        # Two different peaks: the secondary channel owns one that no primary
        # contender reached, and the same neutral won another through [M+H]+.
        peaks = _peaks(("p1", 200.0, 1.0e6), ("p2", 300.0, 5.0e5))
        rows = _assign(
            [
                _match(200.0, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.99),
                _match(300.0, "C9H14O3", "C9H15O3+", "[M+H]+", 0.99),
            ],
            peaks,
        )
        minor = [r for r in rows if r["ionization_mechanism_id"] == "im-nh4"][0]
        assert minor["tier"] == TIER_ASSIGNED
        assert (
            minor["provenance"]["minor_channel"]["corroborated_by"] == "second_channel"
        )

    def test_the_same_neutral_on_another_secondary_channel_does_not(self):
        peaks = _peaks(("p1", 200.0, 1.0e6), ("p2", 300.0, 5.0e5))
        rows = _assign(
            [
                _match(200.0, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.99),
                _match(300.0, "C9H14O3", "C9H15O3+", "[M+H]+", 0.99),
            ],
            peaks,
            minor=frozenset({"[M+NH4]+", "[M+H]+"}),
        )
        assert {r["tier"] for r in rows} == {TIER_CANDIDATE}

    def test_a_primary_channel_row_carries_no_minor_verdict(self):
        peaks = _peaks(("p1", 200.0, 1.0e6))
        rows = _assign([_match(200.0, "C6H9NO2", "C6H10NO2+", "[M+H]+", 0.99)], peaks)
        assert rows[0]["tier"] == TIER_ASSIGNED
        assert "minor_channel" not in rows[0]["provenance"]

    def test_the_cap_never_promotes(self):
        # A row that was already below the assigned band stays where it is; the
        # rule only demotes.
        peaks = _peaks(("p1", 200.0, 1.0e6))
        rows = _assign([_match(200.0, "C9H14O3", "C9H13O3+", "[M+NH4]+", 0.50)], peaks)
        assert rows[0]["tier"] == TIER_CANDIDATE
        assert rows[0]["provenance"]["minor_channel"]["capped"] is False


#: A charge-transfer source: electron transfer, and proton transfer and hydride
#: abstraction beside it.
CT_IDS = {"[M]+.": "im-ct", "[M+H]+": "im-h", "[M-H]+": "im-hydride"}

BANDS = {TIER_ASSIGNED: 0.75, TIER_CANDIDATE: 0.45}


def ledger_row(
    row_id,
    formula,
    mechanism_id,
    *,
    alternatives=(),
    tier=TIER_ASSIGNED,
    capped=None,
    source="untargeted",
    intensity=1.0e5,
):
    """A monoisotopic row as a stage built and the policy judged it."""
    provenance = {"plausibility": 1.0, "evidence": 0.99}
    if capped is not None:
        provenance["minor_channel"] = {"corroborated_by": None, "capped": capped}
    return {
        "peak_assignment_id": row_id,
        "role": "M0",
        "sample_peak_id": f"peak-{row_id}",
        "sample_peak_intensity": intensity,
        "assigned_formula": formula,
        "ion_formula": None,
        "ionization_mechanism_id": mechanism_id,
        "tier": tier,
        "fit_score": 0.99,
        "source": source,
        "alternatives": [
            {
                "assigned_formula": alt_formula,
                "ionization_mechanism_id": alt_mechanism,
                "same_ion": True,
                "plausibility": 1.0,
            }
            for alt_formula, alt_mechanism in alternatives
        ],
        "provenance": provenance,
    }


class TestThePartnerGate:
    """An opportunistic reading of an ion the mode's own channel also reads
    stands only where the sample commits its neutral through a mode channel.

    The finder's election prefers the heavier mechanism, which is the
    opportunistic channel's every time; what tells the C11 acid the chamber
    does not contain from the C10 product it does, and protonated C7H6 from
    toluene less a hydride, is whether the sample shows the neutral elsewhere.
    """

    IDS = {"[M+NO3]-": "im-no3", "[M-H]-": "im-deprot", "[M+HCOO]-": "im-formate"}

    def _gate(self, rows, ids, minor, gated, listed=frozenset()):
        """The partner gate, and after it the second-channel cap, as a run's
        judging loop reads them: the reading changes, then the caps."""
        notation_by_id = {mid: n for n, mid in ids.items()}
        apply_partner_gates(
            rows,
            notation_by_id=notation_by_id,
            minor_channels=frozenset(minor),
            partner_gated_channels=frozenset(gated),
            tier_bands=BANDS,
        )
        cap_second_channel(
            rows,
            notation_by_id=notation_by_id,
            minor_channels=frozenset(minor),
            listed_formulas=frozenset(listed),
        )
        return rows

    def _assign(self, matches, peaks, ids, minor, gated, stage_a=()):
        rows = untargeted_matches_to_peak_assignments(
            pd.DataFrame(matches),
            peaks_df=peaks,
            sample_item_id="si-1",
            peak_assignment_run_id="run-1",
            candidate_threshold=0.45,
            assigned_threshold=0.75,
            mechanism_id_by_notation=ids,
            max_alternatives=5,
            minor_channels=frozenset(minor),
        )
        return self._gate(list(stage_a) + rows, ids, minor, gated)

    @staticmethod
    def _family(*readings):
        return [
            {
                "formula": formula,
                "ion": ion,
                "ionization_mechanism": mechanism,
                "neutral_mass": 0.0,
                "unsaturation": None,
            }
            for formula, ion, mechanism in readings
        ]

    def test_without_a_partner_the_modes_own_reading_is_the_rows(self):
        # 263.1136 reads as C10H18O5 with formate or as C11H20O7 deprotonated;
        # nothing else in the sample shows C10H18O5, so the acid stands, the
        # formate reading stays on the row as displaced, and no cap applies.
        peaks = _peaks(("p1", 263.1136, 1.0e6))
        rows = self._assign(
            [
                {
                    **_match(263.1136, "C10H18O5", "C11H19O7-", "[M+HCOO]-", 0.99),
                    "same_ion_alternatives": self._family(
                        ("C11H20O7", "C11H19O7-", "[M-H]-")
                    ),
                }
            ],
            peaks,
            self.IDS,
            minor={"[M+HCOO]-"},
            gated={"[M+HCOO]-"},
        )
        [row] = rows
        assert row["assigned_formula"] == "C11H20O7"
        assert row["ionization_mechanism_id"] == "im-deprot"
        assert row["tier"] == TIER_ASSIGNED
        assert "minor_channel" not in row["provenance"]
        gate = row["provenance"]["partner_gate"]
        assert gate["partner"] is False
        assert gate["displaced"] == "C10H18O5" and gate["through"] == "[M-H]-"
        first = row["alternatives"][0]
        assert first["assigned_formula"] == "C10H18O5"
        assert first["same_ion"] is True and first["partner_gate"] == "unmet"

    def test_with_a_partner_the_formate_reading_stands_and_is_corroborated(self):
        peaks = _peaks(("p1", 263.1136, 1.0e6), ("p2", 280.1032, 8.0e5))
        rows = self._assign(
            [
                {
                    **_match(263.1136, "C10H18O5", "C11H19O7-", "[M+HCOO]-", 0.99),
                    "same_ion_alternatives": self._family(
                        ("C11H20O7", "C11H19O7-", "[M-H]-")
                    ),
                },
                _match(280.1032, "C10H18O5", "C10H18NO8-", "[M+NO3]-", 0.99),
            ],
            peaks,
            self.IDS,
            minor={"[M+HCOO]-"},
            gated={"[M+HCOO]-"},
        )
        formate = [r for r in rows if r["ionization_mechanism_id"] == "im-formate"][0]
        assert formate["assigned_formula"] == "C10H18O5"
        assert formate["tier"] == TIER_ASSIGNED
        assert formate["provenance"]["partner_gate"] == {
            "channel": "[M+HCOO]-",
            "partner": True,
        }
        assert (
            formate["provenance"]["minor_channel"]["corroborated_by"]
            == "second_channel"
        )

    def test_a_reading_with_no_other_reading_is_left_to_the_cap(self):
        peaks = _peaks(("p1", 263.1136, 1.0e6))
        [row] = self._assign(
            [_match(263.1136, "C10H18O5", "C11H19O7-", "[M+HCOO]-", 0.99)],
            peaks,
            self.IDS,
            minor={"[M+HCOO]-"},
            gated={"[M+HCOO]-"},
        )
        assert row["assigned_formula"] == "C10H18O5"
        assert row["tier"] == TIER_CANDIDATE
        assert (
            row["provenance"]["partner_gate"]["kept"] == "no other reading of the ion"
        )
        assert row["provenance"]["minor_channel"]["capped"] is True

    def test_a_partner_a_swap_uncovers_is_seen(self):
        # The C10 acid that partners the C11 pseudo-acid was itself elected as
        # a C9 formate adduct; its own gate turns it back to the acid, and only
        # then is it a partner. One reading of the ledger misses that.
        peaks = _peaks(("p1", 263.1136, 1.0e6), ("p2", 217.1081, 6.0e5))
        rows = self._assign(
            [
                {
                    **_match(263.1136, "C10H18O5", "C11H19O7-", "[M+HCOO]-", 0.99),
                    "same_ion_alternatives": self._family(
                        ("C11H20O7", "C11H19O7-", "[M-H]-")
                    ),
                },
                {
                    **_match(217.1081, "C9H16O3", "C10H17O5-", "[M+HCOO]-", 0.99),
                    "same_ion_alternatives": self._family(
                        ("C10H18O5", "C10H17O5-", "[M-H]-")
                    ),
                },
            ],
            peaks,
            self.IDS,
            minor={"[M+HCOO]-"},
            gated={"[M+HCOO]-"},
        )
        by_peak = {r["sample_peak_id"]: r for r in rows}
        # C9H16O3 has no partner, so p2 is the C10 acid through [M-H]- ...
        assert by_peak["p2"]["assigned_formula"] == "C10H18O5"
        assert by_peak["p2"]["ionization_mechanism_id"] == "im-deprot"
        # ... which is exactly the partner p1's formate reading needed.
        assert by_peak["p1"]["assigned_formula"] == "C10H18O5"
        assert by_peak["p1"]["ionization_mechanism_id"] == "im-formate"
        assert by_peak["p1"]["provenance"]["partner_gate"]["partner"] is True
        assert by_peak["p1"]["tier"] == TIER_ASSIGNED
        assert by_peak["p1"]["provenance"]["minor_channel"] == {
            "corroborated_by": "second_channel",
            "capped": False,
            "isotopologue": False,
        }
        # The acid reading the swap back displaced is one the sample
        # settled, not one it failed to bear out: it stays a rival for the
        # cross-channel pass to record as settled.
        [acid] = by_peak["p1"]["alternatives"]
        assert acid["assigned_formula"] == "C11H20O7"
        assert "partner_gate" not in acid

    def test_a_swapped_row_records_its_isotopologue(self):
        # The gate writes the verdict of a row it swaps onto another
        # opportunistic reading (and back) itself: it records the row's 13C
        # line as the policy does, so a later cap's reason can name it.
        peaks = _peaks(
            ("p1", 263.1136, 1.0e6), ("p1c", 264.1170, 1.1e5), ("p2", 217.1081, 6.0e5)
        )
        rows = self._assign(
            [
                {
                    **_match(263.1136, "C10H18O5", "C11H19O7-", "[M+HCOO]-", 0.99),
                    "same_ion_alternatives": self._family(
                        ("C11H20O7", "C11H19O7-", "[M-H]-")
                    ),
                },
                _match(264.1170, "C10H18O5", "C11H19O7-", "[M+HCOO]-", 0.99, "13C"),
                {
                    **_match(217.1081, "C9H16O3", "C10H17O5-", "[M+HCOO]-", 0.99),
                    "same_ion_alternatives": self._family(
                        ("C10H18O5", "C10H17O5-", "[M-H]-")
                    ),
                },
            ],
            peaks,
            self.IDS,
            minor={"[M+HCOO]-"},
            gated={"[M+HCOO]-"},
        )
        (p1,) = [r for r in rows if r["role"] == "M0" and r["sample_peak_id"] == "p1"]
        assert p1["assigned_formula"] == "C10H18O5"
        assert p1["ionization_mechanism_id"] == "im-formate"
        assert p1["provenance"]["partner_gate"].get("returned") is True
        assert p1["provenance"]["minor_channel"] == {
            "corroborated_by": "second_channel",
            "capped": False,
            "isotopologue": True,
        }
        (line,) = [r for r in rows if r["role"] == "iso_child"]
        assert line["owner_peak_assignment_id"] == p1["peak_assignment_id"]

    def test_a_reference_list_row_is_the_partner_and_lifts_the_cap(self):
        # The C10 product is a Stage A match, not a search row: the policy
        # capped the formate reading for want of a partner among the search's
        # rows, and the gate, reading both stages, lifts it.
        peaks = _peaks(("p1", 263.1136, 1.0e6))
        stage_a = [
            {
                "peak_assignment_id": "a1",
                "role": "M0",
                "assigned_formula": "C10H18O5",
                "ion_formula": "C10H18NO8-",
                "ionization_mechanism_id": "im-no3",
                "tier": TIER_ASSIGNED,
                "source": "database",
                "alternatives": [],
                "provenance": {},
            }
        ]
        rows = self._assign(
            [
                {
                    **_match(263.1136, "C10H18O5", "C11H19O7-", "[M+HCOO]-", 0.99),
                    "same_ion_alternatives": self._family(
                        ("C11H20O7", "C11H19O7-", "[M-H]-")
                    ),
                }
            ],
            peaks,
            self.IDS,
            minor={"[M+HCOO]-"},
            gated={"[M+HCOO]-"},
            stage_a=stage_a,
        )
        formate = [r for r in rows if r.get("ionization_mechanism_id") == "im-formate"]
        assert formate[0]["assigned_formula"] == "C10H18O5"
        assert formate[0]["tier"] == TIER_ASSIGNED
        assert formate[0]["provenance"]["partner_gate"]["partner"] is True
        assert formate[0]["provenance"]["minor_channel"] == {
            "corroborated_by": "second_channel",
            "capped": False,
            "isotopologue": False,
        }

    def test_a_reference_list_acid_is_not_doubted_for_an_unmet_formate_reading(self):
        # A mirror row carries the readings the search would have held; the
        # formate one is set aside where nothing shows its neutral, so the
        # cross-channel pass has no rival to cap the acid on.
        mirror = {
            "peak_assignment_id": "a1",
            "role": "M0",
            "assigned_formula": "C11H20O7",
            "ion_formula": "C11H19O7-",
            "ionization_mechanism_id": "im-deprot",
            "tier": TIER_ASSIGNED,
            "source": "database",
            "alternatives": [
                {
                    "assigned_formula": "C10H18O5",
                    "ionization_mechanism_id": "im-formate",
                    "same_ion": True,
                }
            ],
            "provenance": {},
        }
        [row] = self._gate([mirror], self.IDS, minor={"[M+HCOO]-"}, gated={"[M+HCOO]-"})
        assert row["alternatives"][0]["partner_gate"] == "unmet"
        assert row["tier"] == TIER_ASSIGNED

    def test_tropylium_is_toluene_less_a_hydride_where_toluene_is_seen(self):
        # C7H7+ reads as protonated C7H6 or as toluene less a hydride; the
        # election takes the proton, the sample shows toluene through electron
        # transfer, and only the hydride reading has that partner.
        peaks = _peaks(("p1", 91.0542, 1.0e6), ("p2", 92.0621, 3.0e6))
        rows = self._assign(
            [
                {
                    **_match(91.0542, "C7H6", "C7H7+", "[M+H]+", 0.99),
                    "same_ion_alternatives": self._family(
                        ("C7H8", "C7H7+", "[M-H]+"), ("C7H7", "C7H7+", "[M]+.")
                    ),
                },
                _match(92.0621, "C7H8", "C7H8+", "[M]+.", 0.99),
            ],
            peaks,
            CT_IDS,
            minor={"[M+H]+", "[M-H]+"},
            gated={"[M+H]+", "[M-H]+"},
        )
        tropylium = [r for r in rows if r["sample_peak_id"] == "p1"][0]
        assert tropylium["assigned_formula"] == "C7H8"
        assert tropylium["ionization_mechanism_id"] == "im-hydride"
        assert tropylium["tier"] == TIER_ASSIGNED
        assert tropylium["provenance"]["partner_gate"]["through"] == "[M-H]+"
        assert (
            tropylium["provenance"]["minor_channel"]["corroborated_by"]
            == "second_channel"
        )

    def test_an_isotopologue_follows_its_owners_reading(self):
        peaks = _peaks(("p1", 263.1136, 1.0e6), ("p2", 264.1170, 1.1e5))
        rows = self._assign(
            [
                {
                    **_match(263.1136, "C10H18O5", "C11H19O7-", "[M+HCOO]-", 0.99),
                    "same_ion_alternatives": self._family(
                        ("C11H20O7", "C11H19O7-", "[M-H]-")
                    ),
                },
                _match(264.1170, "C10H18O5", "C11H19O7-", "[M+HCOO]-", 0.99, "13C"),
            ],
            peaks,
            self.IDS,
            minor={"[M+HCOO]-"},
            gated={"[M+HCOO]-"},
        )
        child = [r for r in rows if r["role"] == "iso_child"][0]
        assert child["assigned_formula"] == "C11H20O7"
        assert child["ionization_mechanism_id"] == "im-deprot"

    _row = staticmethod(ledger_row)

    def _formate(self, row_id, formula, acid=None):
        """A formate reading as the search builds it, at the tier its evidence
        earns, with its acid reading if any. No cap is on it yet: the
        second-channel cap judges it after the gate."""
        return self._row(
            row_id,
            formula,
            "im-formate",
            alternatives=() if acid is None else ((acid, "im-deprot"),),
        )

    def test_a_reading_with_no_family_stands_on_a_partner_a_swap_makes(self):
        # r1's ion reads no other way, so the first round leaves it as it is;
        # r2's own gate then turns r2 into the C10 acid, which is exactly r1's
        # partner, and r1 is judged again. The cap after the gate reads the
        # partner the walk settled on.
        r1 = self._formate("r1", "C10H18O5")
        r2 = self._formate("r2", "C9H16O3", acid="C10H18O5")
        self._gate([r1, r2], self.IDS, minor={"[M+HCOO]-"}, gated={"[M+HCOO]-"})
        assert (r2["assigned_formula"], r2["ionization_mechanism_id"]) == (
            "C10H18O5",
            "im-deprot",
        )
        assert r1["provenance"]["partner_gate"] == {
            "channel": "[M+HCOO]-",
            "partner": True,
        }
        assert r1["tier"] == TIER_ASSIGNED
        assert r1["provenance"]["minor_channel"] == {
            "corroborated_by": "second_channel",
            "capped": False,
            "isotopologue": False,
        }

    def test_the_walk_says_when_its_rounds_ran_out(self, monkeypatch):
        monkeypatch.setattr(partner_gate, "MAX_PARTNER_GATE_ROUNDS", 1)
        r1 = self._formate("r1", "C10H18O5")
        r2 = self._formate("r2", "C9H16O3", acid="C10H18O5")
        summary = apply_partner_gates(
            [r1, r2],
            notation_by_id={mid: n for n, mid in self.IDS.items()},
            minor_channels=frozenset({"[M+HCOO]-"}),
            partner_gated_channels=frozenset({"[M+HCOO]-"}),
            tier_bands=BANDS,
        )
        assert summary["settled"] is False and summary["rounds"] == 1
        assert r1["provenance"]["partner_gate"]["kept"]

    def test_a_row_whose_partner_a_swap_back_takes_is_judged_again(self):
        # Round one turns r to its acid, which partners s, and t to its acid,
        # which bears out r's set-aside reading. Round two swaps r back, and
        # that takes away the C10H18O5 s stood on: s is judged again and
        # reads its acid. Every formate reading left standing has its neutral
        # committed through a mode channel.
        r = self._formate("r", "C9H16O3", acid="C10H18O5")
        s = self._formate("s", "C10H18O5", acid="C11H20O7")
        t = self._formate("t", "C8H14O", acid="C9H16O3")
        summary = apply_partner_gates(
            [r, s, t],
            notation_by_id={mid: n for n, mid in self.IDS.items()},
            minor_channels=frozenset({"[M+HCOO]-"}),
            partner_gated_channels=frozenset({"[M+HCOO]-"}),
            tier_bands=BANDS,
        )
        assert (r["assigned_formula"], r["ionization_mechanism_id"]) == (
            "C9H16O3",
            "im-formate",
        )
        assert r["provenance"]["partner_gate"] == {
            "channel": "[M+HCOO]-",
            "partner": True,
            "returned": True,
        }
        assert (s["assigned_formula"], s["ionization_mechanism_id"]) == (
            "C11H20O7",
            "im-deprot",
        )
        assert s["provenance"]["partner_gate"]["displaced"] == "C10H18O5"
        assert (t["assigned_formula"], t["ionization_mechanism_id"]) == (
            "C9H16O3",
            "im-deprot",
        )
        assert summary["settled"] is True
        assert summary["partnered"] == 1 and summary["swapped"] == 2

    def test_a_row_under_candidate_is_no_partner_and_the_cap_holds(self):
        # The same neutral below assignability through the mode's own channel
        # does not show the molecule: nothing else reads the ion, so the gate
        # leaves the row as it is and the cap after it holds it. (The search's
        # build-time policy once counted such a row, and the gate put the cap
        # back where it had.)
        below = self._row("b", "C10H18O5", "im-deprot", tier="below_assignability")
        formate = self._formate("f", "C10H18O5")
        self._gate([below, formate], self.IDS, minor={"[M+HCOO]-"}, gated={"[M+HCOO]-"})
        assert formate["tier"] == TIER_CANDIDATE
        assert formate["provenance"]["minor_channel"] == {
            "corroborated_by": None,
            "capped": True,
            "isotopologue": False,
        }
        assert formate["provenance"]["partner_gate"]["kept"] == PARTNER_GATE_KEPT

    def test_a_list_lifts_the_cap_where_no_partner_does(self):
        # The same row, its neutral named by a list.
        below = self._row("b", "C10H18O5", "im-deprot", tier="below_assignability")
        formate = self._formate("f", "C10H18O5")
        self._gate(
            [below, formate],
            self.IDS,
            minor={"[M+HCOO]-"},
            gated={"[M+HCOO]-"},
            listed={"C10H18O5"},
        )
        assert formate["tier"] == TIER_ASSIGNED
        assert formate["provenance"]["minor_channel"] == {
            "corroborated_by": "list",
            "capped": False,
            "isotopologue": False,
        }

    @pytest.mark.parametrize(
        "ceiling", [TIER_CANDIDATE, "below_assignability"], ids=["at", "below"]
    )
    def test_a_partner_a_swap_back_takes_leaves_the_cap_under_the_ceiling(
        self, ceiling
    ):
        # s stands on the acid r's gate turns r into; r then swaps back and
        # takes that partner away. The gate leaves s's reading and its tier as
        # they were; the second-channel cap after it holds s at candidate, and
        # the mass gate's cap holds it under its ceiling only where that is
        # below the second-channel cap.
        below = ceiling != TIER_CANDIDATE
        r = self._formate("r", "C9H16O3", acid="C10H18O5")
        s = self._formate("s", "C10H18O5")
        s["provenance"]["mass_gate"] = {
            "corroborated_by": None,
            "ceiling": ceiling,
            "reason": "off_calibration",
        }
        t = self._formate("t", "C8H14O", acid="C9H16O3")
        notation_by_id = {mid: n for n, mid in self.IDS.items()}
        summary = apply_partner_gates(
            [r, s, t],
            notation_by_id=notation_by_id,
            minor_channels=frozenset({"[M+HCOO]-"}),
            partner_gated_channels=frozenset({"[M+HCOO]-"}),
            tier_bands=BANDS,
        )
        assert s["provenance"]["partner_gate"]["kept"] == PARTNER_GATE_KEPT
        # The gate applies no cap.
        assert s["tier"] == TIER_ASSIGNED
        assert summary["held"] == 0
        cap_second_channel(
            [r, s, t],
            notation_by_id=notation_by_id,
            minor_channels=frozenset({"[M+HCOO]-"}),
        )
        assert s["provenance"]["minor_channel"] == {
            "corroborated_by": None,
            "capped": True,
            "isotopologue": False,
        }
        assert s["tier"] == TIER_CANDIDATE
        assert "capped" not in s["provenance"]["mass_gate"]
        cap_mass_gate([r, s, t])
        assert s["tier"] == ceiling
        assert s["provenance"]["mass_gate"].get("capped") == (
            ceiling if below else None
        )

    def test_a_reading_the_ledger_bears_out_is_not_left_set_aside(self):
        # Formate and acetate gated beside a third opportunistic channel that
        # is not, on an ion no mode channel reads as a molecule. r takes the
        # acetate reading, turns back to formate when q's swap bears that
        # out, and ends on the propionate reading when q turns back and takes
        # the partner away. The acetate reading its swap back set aside is
        # borne out all along, so it is a reading of the ion again, which the
        # cross-channel pass weighs; the formate one is not, and stays aside.
        ids = {
            "[M-H]-": "im-deprot",
            "[M+HCOO]-": "im-formate",
            "[M+CH3COO]-": "im-acetate",
            "[M+C2H5COO]-": "im-propionate",
        }
        r = self._row(
            "r",
            "C10H18O5",
            "im-formate",
            alternatives=(("C9H16O5", "im-acetate"), ("C8H14O5", "im-propionate")),
        )
        q = self._row(
            "q", "C9H16O3", "im-formate", alternatives=(("C10H18O5", "im-deprot"),)
        )
        t = self._row(
            "t", "C8H14O", "im-formate", alternatives=(("C9H16O3", "im-deprot"),)
        )
        s = self._row(
            "s",
            "C7H12O3",
            "im-formate",
            alternatives=(("C8H14O5", "im-deprot"),),
            intensity=1.0e6,
        )
        acetate_partner = self._row("p", "C9H16O5", "im-deprot", intensity=3.0e5)
        summary = apply_partner_gates(
            [r, q, t, s, acetate_partner],
            notation_by_id={mid: n for n, mid in ids.items()},
            minor_channels=frozenset({"[M+HCOO]-", "[M+CH3COO]-", "[M+C2H5COO]-"}),
            partner_gated_channels=frozenset({"[M+HCOO]-", "[M+CH3COO]-"}),
            tier_bands=BANDS,
        )
        assert (r["assigned_formula"], r["ionization_mechanism_id"]) == (
            "C8H14O5",
            "im-propionate",
        )
        assert {
            alt["assigned_formula"]: alt.get("partner_gate")
            for alt in r["alternatives"]
        } == {"C10H18O5": "unmet", "C9H16O5": None}
        assert summary["set_aside"] == 3

    def test_a_partner_is_matched_by_composition_not_spelling(self):
        # A target library holds what a person typed; the gate reads it as
        # the composition it is.
        library = self._row("a1", "CH3COOH", "im-deprot", source="database")
        formate = self._formate("f1", "C2H4O2")
        self._gate(
            [library, formate], self.IDS, minor={"[M+HCOO]-"}, gated={"[M+HCOO]-"}
        )
        assert formate["provenance"]["partner_gate"]["partner"] is True
        assert formate["tier"] == TIER_ASSIGNED

    def test_a_row_through_a_channel_the_run_cannot_name_is_no_partner(self):
        # A partner is a row through which the sample shows its molecule
        # (engine.shows_molecule): one of the mode's own channels, which the
        # run searched. A channel it cannot name shows nothing, as it does not
        # to the cross-channel pass or the fragment claim.
        unnamed = self._row("a1", "C2H4O2", "im-unnamed", source="database")
        formate = self._formate("f1", "C2H4O2")
        self._gate(
            [unnamed, formate], self.IDS, minor={"[M+HCOO]-"}, gated={"[M+HCOO]-"}
        )
        assert formate["provenance"]["partner_gate"]["partner"] is False
        assert formate["tier"] == TIER_CANDIDATE

    @pytest.mark.parametrize(
        ("library_formula", "formate_formula"),
        [("CH3COOH", "C2H4O2"), ("C2H4O2", "C2H4O2"), ("C1H2O1", "CH2O")],
    )
    def test_one_neutral_is_one_neutral_to_the_gate_and_the_cross_channel_pass(
        self, library_formula, formate_formula
    ):
        # The partner gate and the cross-channel pass ask one question of one
        # ledger - which neutral does this row commit - and answer it with one
        # function, so a neutral the gate reads as the formate reading's
        # partner is the second channel the cross-channel pass counts.
        library = self._row("a1", library_formula, "im-deprot", source="database")
        formate = self._formate("f1", formate_formula)
        rows = self._gate(
            [library, formate], self.IDS, minor={"[M+HCOO]-"}, gated={"[M+HCOO]-"}
        )
        read_cross_channel(
            rows,
            notation_by_id={mid: n for n, mid in self.IDS.items()},
            minor_channels=frozenset({"[M+HCOO]-"}),
        )
        assert formate["provenance"]["partner_gate"]["partner"] is True
        for row in rows:
            record = row["provenance"]["cross_channel"]
            assert record["channels"] == ["[M+HCOO]-", "[M-H]-"]
            assert record["corroborated"] is True

    def test_a_swapped_reading_stays_under_the_mass_gates_ceiling(self):
        # The mass gate judged the ion's line, which the acid reading shares,
        # and measured a ceiling for it. The gate gives the acid the tier its
        # own evidence earns, and the mass gate's cap, after it, holds it
        # under that ceiling.
        row = self._formate("r", "C10H18O5", acid="C11H20O7")
        row["provenance"]["mass_gate"] = {
            "corroborated_by": None,
            "ceiling": TIER_CANDIDATE,
            "reason": "off_calibration",
        }
        summary = apply_partner_gates(
            [row],
            notation_by_id={mid: n for n, mid in self.IDS.items()},
            minor_channels=frozenset({"[M+HCOO]-"}),
            partner_gated_channels=frozenset({"[M+HCOO]-"}),
            tier_bands=BANDS,
        )
        assert row["assigned_formula"] == "C11H20O7"
        assert row["tier"] == TIER_ASSIGNED
        assert "capped" not in row["provenance"]["mass_gate"]
        assert summary["held"] == 1
        cap_mass_gate([row])
        assert row["tier"] == TIER_CANDIDATE
        # ...and the row now says the mass gate holds it there.
        assert row["provenance"]["mass_gate"]["capped"] == TIER_CANDIDATE

    @pytest.mark.parametrize(
        ("listed", "corroboration", "tier"),
        [
            (frozenset({"C7H8"}), "list", TIER_ASSIGNED),
            (frozenset(), None, TIER_CANDIDATE),
        ],
        ids=["listed", "unlisted"],
    )
    def test_a_swapped_in_reading_a_list_names_is_corroborated_by_the_list(
        self, listed, corroboration, tier
    ):
        # Round one finds no partner for protonated C7H6 and swaps the benzyl
        # cation onto toluene less a hydride, another opportunistic reading,
        # whose partner is a row an earlier walk turned to toluene. That row's
        # set-aside reading is borne out, so it turns back, and in round two
        # the swapped-in reading has no partner any more. The second-channel
        # cap after the gate reads the settled ledger: where a list names
        # toluene the list corroborates the reading, and where none does the
        # cap holds it (MAS-751's case, read once instead of lifted and put
        # back). The list's key is a composition, so it names the reading
        # however the ledger spells it.
        benzyl = ledger_row(
            "benzyl", "C7H6", "im-h", alternatives=(("H8C7", "im-hydride"),)
        )
        partner = ledger_row("tol", "C7H8", "im-ct", intensity=3.0e6)
        partner["provenance"]["partner_gate"] = {
            "channel": "[M+H]+",
            "partner": False,
            "displaced": "C7H7",
            "through": "[M]+.",
        }
        partner["alternatives"] = [
            {
                "assigned_formula": "C7H7",
                "ionization_mechanism_id": "im-h",
                "same_ion": True,
                "plausibility": 1.0,
                "partner_gate": "unmet",
            }
        ]
        seen = ledger_row("c7h7", "C7H7", "im-ct", intensity=2.0e5)
        opened = frozenset({"[M+H]+", "[M-H]+"})
        notation_by_id = {mid: n for n, mid in CT_IDS.items()}
        summary = apply_partner_gates(
            [benzyl, partner, seen],
            notation_by_id=notation_by_id,
            minor_channels=opened,
            partner_gated_channels=opened,
            tier_bands=BANDS,
        )
        cap_second_channel(
            [benzyl, partner, seen],
            notation_by_id=notation_by_id,
            minor_channels=opened,
            listed_formulas=listed,
        )
        assert summary["rounds"] >= 2 and summary["settled"] is True
        assert partner["ionization_mechanism_id"] == "im-h"
        assert (benzyl["assigned_formula"], benzyl["ionization_mechanism_id"]) == (
            "H8C7",
            "im-hydride",
        )
        verdict = benzyl["provenance"]["minor_channel"]
        assert verdict["corroborated_by"] == corroboration
        assert verdict["capped"] is (corroboration is None)
        assert benzyl["tier"] == tier

    def test_a_reading_on_a_partner_stays_under_the_mass_gates_ceiling(self):
        partner = self._row("p", "C10H18O5", "im-deprot")
        formate = self._formate("f", "C10H18O5")
        formate["provenance"]["mass_gate"] = {
            "corroborated_by": None,
            "ceiling": TIER_CANDIDATE,
            "reason": "off_calibration",
        }
        self._gate(
            [partner, formate], self.IDS, minor={"[M+HCOO]-"}, gated={"[M+HCOO]-"}
        )
        assert formate["provenance"]["partner_gate"]["partner"] is True
        assert formate["provenance"]["minor_channel"]["capped"] is False
        # The second-channel cap does not hold it; the mass gate's cap, after
        # the gate, holds it under the ceiling.
        assert formate["tier"] == TIER_ASSIGNED
        cap_mass_gate([partner, formate])
        assert formate["tier"] == TIER_CANDIDATE
        assert formate["provenance"]["mass_gate"]["capped"] == TIER_CANDIDATE


class TestTheStrongerPartnerDecides:
    """Two opportunistic readings of one ion, each with a partner.

    The benzyl cation at 91.054 is protonated C7H6 or toluene less a hydride,
    and on the certified cylinder the sample commits both molecules through
    electron transfer: C7H6 faintly, toluene at 27 to 31 times its height. The
    election's prior for the heavier mechanism takes the proton; the sample
    says toluene, and how strongly it says so decides whether the other
    reading is still a doubt. The contest is read once, after the walk, on
    the partners' peak heights.
    """

    OPENED = frozenset({"[M+H]+", "[M-H]+"})

    def _gate(self, rows, *, opened=OPENED):
        return apply_partner_gates(
            rows,
            notation_by_id={mid: n for n, mid in CT_IDS.items()},
            minor_channels=opened,
            partner_gated_channels=opened,
            tier_bands=BANDS,
        )

    @staticmethod
    def _benzyl(elected="C7H6", mechanism="im-h", other=("C7H8", "im-hydride")):
        """The benzyl cation as the election or a stage left it."""
        return ledger_row(
            "benzyl", elected, mechanism, alternatives=(other,), intensity=4.0e5
        )

    @staticmethod
    def _seen(row_id, formula, intensity, tier=TIER_ASSIGNED):
        """A molecule the sample commits through electron transfer."""
        return ledger_row(row_id, formula, "im-ct", tier=tier, intensity=intensity)

    def test_the_brighter_partner_takes_the_ion_and_settles_it(self):
        benzyl = self._benzyl()
        rows = [
            benzyl,
            self._seen("c7h6", "C7H6", 1.0e5),
            self._seen("tol", "C7H8", 3.0e6),
        ]
        summary = self._gate(rows)
        assert (benzyl["assigned_formula"], benzyl["ionization_mechanism_id"]) == (
            "C7H8",
            "im-hydride",
        )
        # The ion's fit stays, and the tier is the new reading's own.
        assert benzyl["tier"] == TIER_ASSIGNED
        # The gate caps nothing; the second-channel cap after it reads the
        # partner the contest weighed.
        assert "minor_channel" not in benzyl["provenance"]
        cap_second_channel(
            rows,
            notation_by_id={mid: n for n, mid in CT_IDS.items()},
            minor_channels=self.OPENED,
        )
        assert benzyl["provenance"]["minor_channel"] == {
            "corroborated_by": "second_channel",
            "capped": False,
            "isotopologue": False,
        }
        assert benzyl["provenance"]["partner_gate"] == {
            "channel": "[M-H]+",
            "partner": True,
            "took_from": "C7H6",
            "contest": [
                {"reading": "C7H6", "via": "[M+H]+", "ratio": 30.0, "decisive": True}
            ],
        }
        # The sample did bear the proton's reading out: outweighed, not unmet.
        [proton] = benzyl["alternatives"]
        assert proton["assigned_formula"] == "C7H6"
        assert proton["partner_gate"] == "outweighed"
        assert {
            key: summary[key]
            for key in (
                "contested",
                "contest_swapped",
                "outweighed",
                "within_margin",
                "margin",
            )
        } == {
            "contested": 1,
            "contest_swapped": 1,
            "outweighed": 1,
            "within_margin": 0,
            "margin": 10.0,
        }

    def test_a_partners_tier_is_its_bar_and_not_its_weight(self):
        # C7H6's row is a candidate and twenty times as bright as toluene's
        # assigned one. A tier read at the gate is not the tier the row ends
        # on, and a contest that weighed it would corroborate the partner it
        # chose: the peak decides.
        benzyl = self._benzyl()
        self._gate(
            [
                benzyl,
                self._seen("c7h6", "C7H6", 1.0e6, tier=TIER_CANDIDATE),
                self._seen("tol", "C7H8", 5.0e4),
            ]
        )
        assert benzyl["assigned_formula"] == "C7H6"
        assert benzyl["provenance"]["partner_gate"]["contest"] == [
            {"reading": "C7H8", "via": "[M-H]+", "ratio": 20.0, "decisive": True}
        ]
        assert benzyl["alternatives"][0]["partner_gate"] == "outweighed"

    def test_a_row_under_the_candidate_bar_is_no_partner(self):
        benzyl = self._benzyl()
        summary = self._gate(
            [
                benzyl,
                self._seen("c7h6", "C7H6", 1.0e5),
                self._seen("tol", "C7H8", 3.0e6, tier="below_assignability"),
            ]
        )
        assert benzyl["assigned_formula"] == "C7H6"
        assert "contest" not in benzyl["provenance"]["partner_gate"]
        assert benzyl["alternatives"][0]["partner_gate"] == "unmet"
        assert summary["contested"] == 0

    def test_within_the_margin_the_other_reading_is_left_a_rival(self):
        # C5H7+ at 67.054: isoprene is seen seven times as strongly as C5H6,
        # the better reading and not a certain one.
        c5h7 = self._benzyl(elected="C5H6", other=("C5H8", "im-hydride"))
        summary = self._gate(
            [c5h7, self._seen("c5h6", "C5H6", 1.0e5), self._seen("iso", "C5H8", 7.0e5)]
        )
        assert (c5h7["assigned_formula"], c5h7["ionization_mechanism_id"]) == (
            "C5H8",
            "im-hydride",
        )
        assert c5h7["provenance"]["partner_gate"]["contest"] == [
            {"reading": "C5H6", "via": "[M+H]+", "ratio": 7.0, "decisive": False}
        ]
        [proton] = c5h7["alternatives"]
        assert "partner_gate" not in proton
        assert (summary["outweighed"], summary["within_margin"]) == (0, 1)

    @pytest.mark.parametrize(
        "isoprene, ratio, decisive",
        [(1.0e6, 10.0, True), (9.999e5, 9.99, False), (9.99999999e5, 9.99, False)],
    )
    def test_the_margin_is_ten_times_and_reads_as_it_is_decided(
        self, isoprene, ratio, decisive
    ):
        # The record rounds down and decides on what it records, so a ratio
        # short of the margin never reads as the margin.
        assert partner_gate.PARTNER_MARGIN == 10.0
        c5h7 = self._benzyl(elected="C5H6", other=("C5H8", "im-hydride"))
        self._gate(
            [
                c5h7,
                self._seen("c5h6", "C5H6", 1.0e5),
                self._seen("iso", "C5H8", isoprene),
            ]
        )
        [entry] = c5h7["provenance"]["partner_gate"]["contest"]
        assert (entry["ratio"], entry["decisive"]) == (ratio, decisive)

    def test_a_row_holding_the_stronger_reading_keeps_it_and_says_so(self):
        benzyl = self._benzyl(
            elected="C7H8", mechanism="im-hydride", other=("C7H6", "im-h")
        )
        summary = self._gate(
            [
                benzyl,
                self._seen("c7h6", "C7H6", 1.0e5),
                self._seen("tol", "C7H8", 3.0e6),
            ]
        )
        assert benzyl["assigned_formula"] == "C7H8"
        gate = benzyl["provenance"]["partner_gate"]
        assert "took_from" not in gate
        assert gate["contest"][0]["decisive"] is True
        assert benzyl["alternatives"][0]["partner_gate"] == "outweighed"
        assert (summary["contested"], summary["contest_swapped"]) == (1, 0)

    def test_a_tie_leaves_the_row_its_reading(self):
        benzyl = self._benzyl()
        summary = self._gate(
            [
                benzyl,
                self._seen("c7h6", "C7H6", 1.0e5),
                self._seen("tol", "C7H8", 1.0e5),
            ]
        )
        assert benzyl["assigned_formula"] == "C7H6"
        gate = benzyl["provenance"]["partner_gate"]
        assert "took_from" not in gate
        assert gate["contest"] == [
            {"reading": "C7H8", "via": "[M-H]+", "ratio": 1.0, "decisive": False}
        ]
        assert summary["contest_swapped"] == 0

    def test_the_brightest_partner_is_the_one_weighed(self):
        # Two rows commit C7H6 through electron transfer: the brighter one is its
        # partner, and toluene has to be ten times that one.
        benzyl = self._benzyl()
        self._gate(
            [
                benzyl,
                self._seen("c7h6", "C7H6", 1.0e4),
                self._seen("c7h6-2", "C7H6", 5.0e5),
                self._seen("tol", "C7H8", 3.0e6),
            ]
        )
        [entry] = benzyl["provenance"]["partner_gate"]["contest"]
        assert (entry["ratio"], entry["decisive"]) == (6.0, False)

    def test_a_partner_a_swap_makes_is_weighed(self):
        # Toluene's row was elected through proton transfer as a reading
        # nothing bears out, so the walk turns it to toluene through electron
        # transfer; the contest reads the ledger the walk settled on.
        toluene = ledger_row(
            "tol",
            "C7H7",
            "im-h",
            alternatives=(("C7H8", "im-ct"),),
            intensity=3.0e6,
        )
        benzyl = self._benzyl()
        summary = self._gate([benzyl, self._seen("c7h6", "C7H6", 1.0e5), toluene])
        assert (toluene["assigned_formula"], toluene["ionization_mechanism_id"]) == (
            "C7H8",
            "im-ct",
        )
        assert toluene["provenance"]["partner_gate"] == {
            "channel": "[M+H]+",
            "partner": False,
            "displaced": "C7H7",
            "through": "[M]+.",
        }
        assert benzyl["assigned_formula"] == "C7H8"
        assert benzyl["provenance"]["partner_gate"]["took_from"] == "C7H6"
        assert benzyl["provenance"]["partner_gate"]["contest"][0]["ratio"] == 30.0
        assert summary["settled"] is True

    def test_a_partner_a_swap_takes_away_is_not_weighed(self):
        # Toluene's only partner is a row the walk had turned to toluene
        # through electron transfer, setting aside a reading nothing bore out. The
        # sample bears that reading out, so the row turns back and toluene is
        # left with no partner: against the settled ledger the benzyl cation
        # keeps the reading the sample still shows, and toluene's is set aside.
        partner = ledger_row("tol", "C7H8", "im-ct", intensity=3.0e6)
        partner["provenance"]["partner_gate"] = {
            "channel": "[M+H]+",
            "partner": False,
            "displaced": "C7H7",
            "through": "[M]+.",
        }
        partner["alternatives"] = [
            {
                "assigned_formula": "C7H7",
                "ionization_mechanism_id": "im-h",
                "same_ion": True,
                "plausibility": 1.0,
                "partner_gate": "unmet",
            }
        ]
        benzyl = self._benzyl()
        summary = self._gate(
            [
                benzyl,
                self._seen("c7h6", "C7H6", 1.0e5),
                partner,
                self._seen("c7h7", "C7H7", 2.0e5),
            ]
        )
        assert (partner["assigned_formula"], partner["ionization_mechanism_id"]) == (
            "C7H7",
            "im-h",
        )
        assert (benzyl["assigned_formula"], benzyl["ionization_mechanism_id"]) == (
            "C7H6",
            "im-h",
        )
        assert benzyl["provenance"]["partner_gate"] == {
            "channel": "[M+H]+",
            "partner": True,
        }
        assert benzyl["alternatives"][0]["assigned_formula"] == "C7H8"
        assert benzyl["alternatives"][0]["partner_gate"] == "unmet"
        assert (summary["contested"], summary["settled"]) == (0, True)

    def test_a_set_aside_reading_the_ledger_bears_out_is_weighed(self):
        # Nothing shows C7H6 when the benzyl cation is first judged, so it
        # takes toluene's reading and sets the proton's aside. A later swap
        # gives C7H6 a partner - a faint one - and the row turns back to it;
        # the contest then weighs the two, and toluene's partner is brighter.
        benzyl = self._benzyl()
        c7h6 = ledger_row(
            "c7h6", "C7H5", "im-h", alternatives=(("C7H6", "im-ct"),), intensity=1.0e5
        )
        self._gate([benzyl, self._seen("tol", "C7H8", 3.0e6), c7h6])
        assert c7h6["assigned_formula"] == "C7H6"
        assert benzyl["assigned_formula"] == "C7H8"
        assert benzyl["provenance"]["partner_gate"] == {
            "channel": "[M-H]+",
            "partner": True,
            "took_from": "C7H6",
            "contest": [
                {"reading": "C7H6", "via": "[M+H]+", "ratio": 30.0, "decisive": True}
            ],
        }
        assert benzyl["alternatives"][0]["partner_gate"] == "outweighed"

    @pytest.mark.parametrize("order", list(itertools.permutations(range(4))))
    def test_the_row_order_decides_nothing(self, order):
        # The C11 ion reads as C10H18O5 with formate, C9H16O5 with acetate
        # (both held to a partner here) and the C11 acid. The row that
        # partners C9H16O5 turns back to a reading it had set aside, so on the
        # settled ledger only the formate reading has a partner, whichever row
        # the walk reached first.
        ids = {
            "[M-H]-": "im-deprot",
            "[M+HCOO]-": "im-formate",
            "[M+CH3COO]-": "im-acetate",
        }
        row = ledger_row(
            "r",
            "C10H18O5",
            "im-formate",
            alternatives=(("C9H16O5", "im-acetate"), ("C11H20O7", "im-deprot")),
        )
        acetate_partner = ledger_row(
            "b",
            "C9H16O5",
            "im-deprot",
            alternatives=(("C8H14O3", "im-formate"),),
            intensity=5.0e6,
        )
        acetate_partner["provenance"]["partner_gate"] = {
            "channel": "[M+HCOO]-",
            "partner": False,
            "displaced": "C8H14O3",
            "through": "[M-H]-",
        }
        acetate_partner["alternatives"][0]["partner_gate"] = "unmet"
        rows = [
            row,
            ledger_row("a", "C10H18O5", "im-deprot", intensity=1.0e5),
            acetate_partner,
            ledger_row("c", "C8H14O3", "im-deprot"),
        ]
        opened = frozenset({"[M+HCOO]-", "[M+CH3COO]-"})
        summary = apply_partner_gates(
            [rows[i] for i in order],
            notation_by_id={mid: n for n, mid in ids.items()},
            minor_channels=opened,
            partner_gated_channels=opened,
            tier_bands=BANDS,
        )
        assert (row["assigned_formula"], row["ionization_mechanism_id"]) == (
            "C10H18O5",
            "im-formate",
        )
        marks = {
            alt["assigned_formula"]: alt.get("partner_gate")
            for alt in row["alternatives"]
        }
        assert marks == {"C9H16O5": "unmet", "C11H20O7": None}
        assert summary["contested"] == 0

    def test_a_contest_swap_asks_the_mass_gate_again(self):
        # The policy capped the proton's reading; the walk lifts the cap on
        # C7H6's partner, and the mass gate's ceiling holds the row there.
        # Toluene less a hydride is the less plausible reading here and does
        # not reach the ceiling, so once the contest takes it the row is no
        # longer recorded as held there.
        benzyl = ledger_row(
            "benzyl",
            "C7H6",
            "im-h",
            alternatives=(("C7H8", "im-hydride"),),
            tier=TIER_CANDIDATE,
            capped=True,
            intensity=4.0e5,
        )
        benzyl["provenance"]["mass_gate"] = {
            "corroborated_by": None,
            "ceiling": TIER_CANDIDATE,
            "reason": "off_calibration",
        }
        benzyl["alternatives"][0]["plausibility"] = 0.5
        summary = self._gate(
            [
                benzyl,
                self._seen("c7h6", "C7H6", 1.0e5),
                self._seen("tol", "C7H8", 3.0e6),
            ]
        )
        assert benzyl["assigned_formula"] == "C7H8"
        assert benzyl["tier"] == TIER_CANDIDATE
        assert benzyl["provenance"]["mass_gate"] == {
            "corroborated_by": None,
            "ceiling": TIER_CANDIDATE,
            "reason": "off_calibration",
        }
        assert summary["held"] == 0

    def test_a_modes_own_reading_is_not_contested(self):
        # A proton-transfer source declares protonation beside electron transfer,
        # so the proton's reading is the mode's own and keeps its formula
        # however strongly the sample shows toluene. The hydride reading has a
        # partner, so it is not set aside either: the cross-channel pass reads
        # it as the rival it is.
        benzyl = self._benzyl()
        summary = self._gate(
            [
                benzyl,
                self._seen("c7h6", "C7H6", 1.0e5),
                self._seen("tol", "C7H8", 3.0e6),
            ],
            opened=frozenset({"[M-H]+"}),
        )
        assert (benzyl["assigned_formula"], benzyl["ionization_mechanism_id"]) == (
            "C7H6",
            "im-h",
        )
        assert "partner_gate" not in benzyl["provenance"]
        assert "partner_gate" not in benzyl["alternatives"][0]
        assert summary["contested"] == 0

    def test_a_reading_with_no_partner_takes_the_strongest_one_offered(self):
        # Nothing shows C7H4, so the row reads another way; of the two
        # opportunistic readings the sample bears out, the one it shows more
        # strongly is taken.
        row = ledger_row(
            "r",
            "C7H4",
            "im-h",
            alternatives=(("C7H6", "im-hydride"), ("C7H8", "im-other")),
        )
        ids = {**CT_IDS, "[M+X]+": "im-other"}
        apply_partner_gates(
            [
                row,
                self._seen("c7h6", "C7H6", 1.0e5),
                self._seen("tol", "C7H8", 3.0e6),
            ],
            notation_by_id={mid: n for n, mid in ids.items()},
            minor_channels=frozenset({"[M+H]+", "[M-H]+", "[M+X]+"}),
            partner_gated_channels=frozenset({"[M+H]+", "[M-H]+"}),
            tier_bands=BANDS,
        )
        assert (row["assigned_formula"], row["ionization_mechanism_id"]) == (
            "C7H8",
            "im-other",
        )

    def test_a_gated_channel_has_to_be_a_minor_one(self):
        # A gated reading is never a partner; that is what lets the contest be
        # read once, after the walk.
        with pytest.raises(ValueError, match="minor"):
            apply_partner_gates(
                [self._benzyl()],
                notation_by_id={mid: n for n, mid in CT_IDS.items()},
                minor_channels=frozenset({"[M-H]+"}),
                partner_gated_channels=self.OPENED,
                tier_bands=BANDS,
            )


class TestResolution:
    def _resolved(self) -> ResolvedProfile:
        return resolve_profile(
            PeakAssignmentConfig(), UREA, instrument_type="orbi", polarity="+"
        )

    def test_a_channel_the_spectrum_shows_and_the_deployment_has_is_searched(self):
        resolved = with_secondary_channels(
            self._resolved(),
            [100.0, 138.0986],
            [1.0e6, 1.0e4],
            ["[M+NH4]+"],
        )
        assert resolved.minor_channels == frozenset({"[M+NH4]+"})
        assert resolved.unavailable_channels == ()

    def test_a_channel_the_spectrum_does_not_show_is_not_searched(self):
        resolved = with_secondary_channels(
            self._resolved(), [100.0, 200.0], [1.0e6, 1.0e4], ["[M+NH4]+"]
        )
        assert resolved.minor_channels == frozenset()

    def test_a_channel_the_deployment_cannot_express_is_reported_not_searched(self):
        # Different from "the source does not run it", and only this one is
        # worth fixing by configuration - so the run says which it was.
        resolved = with_secondary_channels(
            self._resolved(), [100.0, 138.0986], [1.0e6, 1.0e4], []
        )
        assert resolved.minor_channels == frozenset()
        assert resolved.unavailable_channels == ("[M+NH4]+",)

    def test_a_channel_the_mode_declares_is_still_secondary(self):
        # Declaring a channel lets the run search and match through it; it does
        # not make an opportunistic reagent the mode's own. So it is capped and
        # loses a tie as a secondary channel does, and is not added to the
        # search again, since the mode's own mechanism already searches it.
        resolved = with_secondary_channels(
            resolve_profile(
                PeakAssignmentConfig(),
                UREA + ["[M+NH4]+"],
                instrument_type="orbi",
                polarity="+",
            ),
            [100.0, 138.0986],
            [1.0e6, 1.0e4],
            ["[M+NH4]+"],
        )
        assert resolved.minor_channels == frozenset({"[M+NH4]+"})
        assert resolved.added_channels == frozenset()
        assert resolved.snapshot()["secondary_channels"] == ["[M+NH4]+"]

    def test_so_is_one_whose_carrier_the_spectrum_does_not_show(self):
        # The mode searches it either way, so the spectrum's silence cannot make
        # a reading through it any less opportunistic.
        resolved = with_secondary_channels(
            resolve_profile(
                PeakAssignmentConfig(),
                UREA + ["[M+NH4]+"],
                instrument_type="orbi",
                polarity="+",
            ),
            [50.0, 100.0, 400.0],
            [1.0e6, 1.0e5, 1.0e4],
            ["[M+NH4]+"],
        )
        assert resolved.channel_evidence[0].present is False
        assert resolved.minor_channels == frozenset({"[M+NH4]+"})
        assert resolved.added_channels == frozenset()

    def test_carbonate_on_a_labelled_nitrate_mode_that_declares_it(self):
        # A window starting above every carbonate line cannot show the channel,
        # and the nitrate profiles take that silence as no evidence either way.
        declared = ["[M+^NO3]-", "[M-H]-", "[M+CO3]-"]
        resolved = with_secondary_channels(
            resolve_profile(
                PeakAssignmentConfig(profile="NO3_15N"),
                declared,
                instrument_type="orbi",
                polarity="-",
            ),
            [131.0, 210.0898, 300.0],
            [1.0e4, 1.0e6, 1.0e5],
            ["[M+CO3]-"],
        )
        assert resolved.channel_evidence[0].status == "unobservable"
        assert resolved.minor_channels == frozenset({"[M+CO3]-"})
        assert resolved.added_channels == frozenset()

    def test_a_declared_channel_the_profile_does_not_name_is_the_modes_own(self):
        resolved = with_secondary_channels(
            self._resolved(), [100.0, 138.0986], [1.0e6, 1.0e4], ["[M+NH4]+"]
        )
        assert resolved.minor_channels == frozenset({"[M+NH4]+"})
        assert resolved.added_channels == frozenset({"[M+NH4]+"})

    def test_a_profile_with_no_secondary_channels_is_untouched(self):
        resolved = resolve_profile(
            PeakAssignmentConfig(profile="none"), UREA, instrument_type="orbi"
        )
        extended = with_secondary_channels(
            resolved, [100.0, 138.0986], [1.0e6, 1.0e4], ["[M+NH4]+"]
        )
        assert extended is resolved
        assert extended.minor_channels == frozenset()

    def test_the_snapshot_records_every_channel_considered(self):
        snapshot = with_secondary_channels(
            self._resolved(), [100.0, 138.0986], [1.0e6, 1.0e4], ["[M+NH4]+"]
        ).snapshot()
        assert snapshot["secondary_channels"] == ["[M+NH4]+"]
        assert snapshot["channel_evidence"][0]["channel"] == "[M+NH4]+"
        assert snapshot["channel_evidence"][0]["present"] is True
        assert snapshot["unavailable_channels"] == []

    def test_the_snapshot_of_a_run_that_opened_nothing_says_so(self):
        # A spectrum that spans the probes and does not carry them: the source
        # is not running the channel, which is a real answer.
        snapshot = with_secondary_channels(
            self._resolved(), [50.0, 100.0, 400.0], [1.0e6, 1.0e5, 1.0e4], ["[M+NH4]+"]
        ).snapshot()
        assert snapshot["secondary_channels"] == []
        assert snapshot["channel_evidence"] == [
            {"channel": "[M+NH4]+", "present": False, "status": "not_found"}
        ]

    def test_a_channel_the_window_could_not_show_is_recorded_as_such(self):
        # And is not searched, because the urea profile does not default it on.
        snapshot = with_secondary_channels(
            self._resolved(), [300.0, 400.0], [1.0e6, 1.0e4], ["[M+NH4]+"]
        ).snapshot()
        assert snapshot["secondary_channels"] == []
        assert snapshot["channel_evidence"] == [
            {"channel": "[M+NH4]+", "present": False, "status": "unobservable"}
        ]


@pytest.mark.parametrize("profile,expected", [("BR", 3), ("NO3", 2), ("UR", 1)])
def test_the_gate_sets_profiles_declare_their_channels(profile, expected):
    from mascope_tools.composition.reagents import secondary_channels

    assert len(secondary_channels(profile)) == expected


def _mechanism(mechanism_id: str, notation: str) -> SimpleNamespace:
    return SimpleNamespace(
        ionization_mechanism_id=mechanism_id,
        ionization_mechanism=notation,
        ionization_mechanism_polarity="+",
    )


class TestTheChannelsASampleIsSearchedThrough:
    PROTON = _mechanism("im-h", "[M+H]+")
    UREA_ADDUCT = _mechanism("im-urea", "[M+CH4N2O+H]+")
    AMMONIUM = _mechanism("im-nh4", "[M+NH4]+")
    #: The ammonium carrier beside a base line, so the urea profile opens [M+NH4]+.
    SHOWS_AMMONIUM = ([100.0, 138.0986], [1.0e6, 1.0e4])

    def _resolved(self, declared: list[str], spectrum=SHOWS_AMMONIUM):
        return with_secondary_channels(
            resolve_profile(
                PeakAssignmentConfig(), declared, instrument_type="orbi", polarity="+"
            ),
            *spectrum,
            ["[M+NH4]+"],
        )

    def test_a_secondary_channel_the_source_runs_is_added(self):
        searched = _searched_mechanisms(
            [self.PROTON, self.UREA_ADDUCT], [self.AMMONIUM], self._resolved(UREA)
        )
        assert [m.ionization_mechanism_id for m in searched] == [
            "im-h",
            "im-urea",
            "im-nh4",
        ]

    def test_one_the_mode_declares_itself_is_searched_once(self):
        # Searched twice, it proposes every neutral through it twice, and the
        # election keeps the twin as another reading of the row's own ion.
        searched = _searched_mechanisms(
            [self.PROTON, self.UREA_ADDUCT, self.AMMONIUM],
            [self.AMMONIUM],
            self._resolved(UREA + ["[M+NH4]+"]),
        )
        assert [m.ionization_mechanism_id for m in searched] == [
            "im-h",
            "im-urea",
            "im-nh4",
        ]

    def test_one_the_source_does_not_run_is_left_out(self):
        searched = _searched_mechanisms(
            [self.PROTON, self.UREA_ADDUCT],
            [self.AMMONIUM],
            self._resolved(UREA, spectrum=([100.0, 200.0], [1.0e6, 1.0e4])),
        )
        assert [m.ionization_mechanism_id for m in searched] == ["im-h", "im-urea"]

    def test_a_mode_that_declares_nothing_searches_nothing(self):
        assert _searched_mechanisms([], [self.AMMONIUM], self._resolved([])) == []

    #: No carrier: the urea profile leaves ammonium shut.
    SHOWS_NOTHING = ([100.0, 200.0], [1.0e6, 1.0e4])

    def _given(self, given_ids, mechanisms, spectrum):
        resolved = self._resolved(
            [m.ionization_mechanism for m in mechanisms], spectrum=spectrum
        )
        searched = _searched_mechanisms(mechanisms, [self.AMMONIUM], resolved)
        return given_secondary_channels(
            given_ids, searched, [self.AMMONIUM], resolved
        ), resolved

    def test_a_given_reading_opens_a_channel_its_sample_shut(self):
        # MAS-1039: a batch decision read through ammonium on another sample
        # is read through it here as through an opened channel, and the
        # channel is then searched and secondary as one the spectrum opened.
        channels, resolved = self._given(
            ["im-h", "im-nh4"], [self.PROTON, self.UREA_ADDUCT], self.SHOWS_NOTHING
        )
        assert channels == ("[M+NH4]+",)
        given = replace(resolved, given_channels=channels)
        assert "[M+NH4]+" in given.minor_channels
        assert "[M+NH4]+" in given.added_channels
        searched = _searched_mechanisms(
            [self.PROTON, self.UREA_ADDUCT], [self.AMMONIUM], given
        )
        assert [m.ionization_mechanism_id for m in searched] == [
            "im-h",
            "im-urea",
            "im-nh4",
        ]

    @pytest.mark.parametrize(
        "spectrum, declared",
        [(SHOWS_AMMONIUM, False), (SHOWS_NOTHING, True)],
        ids=["opened", "declared"],
    )
    def test_a_given_reading_through_a_searched_channel_opens_nothing(
        self, spectrum, declared
    ):
        mechanisms = [self.PROTON, self.UREA_ADDUCT] + (
            [self.AMMONIUM] if declared else []
        )
        channels, _ = self._given(["im-h", "im-nh4"], mechanisms, spectrum)
        assert channels == ()

    def test_a_given_reading_opens_nothing_where_the_mode_declares_nothing(self):
        channels, _ = self._given(["im-nh4"], [], self.SHOWS_NOTHING)
        assert channels == ()

    def test_a_given_reading_through_a_mechanism_of_no_channel_opens_nothing(self):
        channels, _ = self._given(
            ["im-h", "im-other"], [self.PROTON, self.UREA_ADDUCT], self.SHOWS_NOTHING
        )
        assert channels == ()


class TestEachMechanismIsSearchedOnce:
    PROTON = _mechanism("im-h", "[M+H]+")

    def test_two_rows_of_one_mechanism_are_searched_through_the_first(self):
        # Spellings of one mechanism stored before it had one spelling read
        # alike through the column; searched twice, every neutral would be
        # proposed through it twice.
        notations, mechanism_id_by_notation = _untargeted_ionization_notations(
            [
                _mechanism("im-nh4-a", "[M+NH4]+"),
                _mechanism("im-h", "[M+H]+"),
                _mechanism("im-nh4-b", "[M+NH4]+"),
            ]
        )
        assert notations == ["[M+NH4]+", "[M+H]+"]
        assert mechanism_id_by_notation == {"[M+NH4]+": "im-nh4-a", "[M+H]+": "im-h"}

    def test_a_row_in_neither_notation_is_left_out_and_reported_once(self, monkeypatch):
        warnings = []
        monkeypatch.setattr(
            service_module.runtime.logger,
            "warning",
            lambda message: warnings.append(message),
        )
        monkeypatch.setattr(sample_mechanisms, "_reported_unreadable", set())
        label = _mechanism("im-label", "+H+ (a free-text label)")

        assert not _readable(label)
        assert not _readable(label)
        assert _readable(self.PROTON)
        assert len(warnings) == 1
        assert "im-label" in warnings[0]

    def test_the_second_row_of_a_pair_reads_as_the_same_channel(self):
        # Its own target ions still reach Stage A: a reading through them has
        # to count as, and be questioned as, a reading through that channel.
        assert _notation_by_id(
            [
                _mechanism("im-nh4-a", "[M+NH4]+"),
                self.PROTON,
                _mechanism("im-nh4-b", "[M+NH4]+"),
            ]
        ) == {"im-nh4-a": "[M+NH4]+", "im-h": "[M+H]+", "im-nh4-b": "[M+NH4]+"}

    def test_a_row_in_neither_notation_leaves_with_its_id(self, monkeypatch):
        # Stage A fetches target ions by these ids, and ions an older version
        # generated for the row read its text as some other mechanism. The
        # other polarity's ids stay: Stage A fetches by polarity too.
        monkeypatch.setattr(service_module.runtime.logger, "warning", lambda _: None)
        monkeypatch.setattr(sample_mechanisms, "_reported_unreadable", set())

        mechanism_ids, mechanisms = _without_unreadable(
            ["im-h", "im-label", "im-other-polarity"],
            [self.PROTON, _mechanism("im-label", "+H+ (a free-text label)")],
        )

        assert mechanism_ids == ["im-h", "im-other-polarity"]
        assert [m.ionization_mechanism_id for m in mechanisms] == ["im-h"]
        assert mechanisms[0] is not self.PROTON

    @pytest.mark.parametrize(
        "notation",
        ["[2M+H]+", "[M+2H]2+", "[M+H-H2O]+", "[M-H-H2O]-", "[M-CO2-H]-"],
    )
    def test_every_shape_that_reads_stays_with_its_id(self, monkeypatch, notation):
        # A multimer, a charge above one and a neutral loss are searched each
        # at its own mass, so a run keeps them, unreported; so do the removing
        # mechanisms that now read their neutral loss apart.
        warnings = []
        monkeypatch.setattr(service_module.runtime.logger, "warning", warnings.append)
        monkeypatch.setattr(sample_mechanisms, "_reported_unreadable", set())
        shape = _mechanism("im-shape", notation)

        mechanism_ids, mechanisms = _without_unreadable(
            ["im-h", "im-shape"], [self.PROTON, shape]
        )

        assert mechanism_ids == ["im-h", "im-shape"]
        assert [m.ionization_mechanism_id for m in mechanisms] == ["im-h", "im-shape"]
        assert _readable(shape)
        assert warnings == []


#: A charge-transfer source that opened methyl loss and proton transfer for
#: itself, and a nitrate source that declares carbonate and opened formate.
OPENED_CT = {"im-ct": "[M]+.", "im-me": "[M-CH3]+", "im-h": "[M+H]+"}
OPENED_NO3 = {
    "im-no3": "[M+NO3]-",
    "im-deprot": "[M-H]-",
    "im-co3": "[M+CO3]-",
    "im-formate": "[M+HCOO]-",
}


def list_row(row_id, formula, mechanism_id, **kwargs):
    """A monoisotopic row a reference list's compound won in Stage A."""
    return ledger_row(row_id, formula, mechanism_id, source="database", **kwargs)


def isotopologue_of(owner_id):
    return {
        "peak_assignment_id": f"{owner_id}-iso",
        "role": "iso_child",
        "owner_peak_assignment_id": owner_id,
        "assigned_formula": None,
        "ionization_mechanism_id": None,
        "tier": TIER_ASSIGNED,
    }


class TestAListIsReadThroughTheChannelsTheRunOpened:
    """Stage A reads a reference list through the channels the run opened, and
    a reading through one is held as the search's readings through it are."""

    @staticmethod
    def _hold(rows, ids=OPENED_CT, minor=("[M-CH3]+", "[M+H]+"), opened=None):
        """The second-channel cap over a list's rows; what it held of them."""
        held = cap_second_channel(
            rows,
            notation_by_id=ids,
            minor_channels=frozenset(minor),
            opened_channels=frozenset(minor if opened is None else opened),
        )
        return {"read": held["list_read"], "capped": held["list_capped"]}

    def test_a_reading_with_nothing_behind_it_is_held_at_candidate(self):
        # D4's methyl-loss ion, the siloxane's base peak on this source.
        d4 = list_row("a1", "C8H24O4Si4", "im-me")

        assert self._hold([d4]) == {"read": 1, "capped": 1}
        assert d4["tier"] == TIER_CANDIDATE
        assert d4["provenance"]["minor_channel"] == {
            "corroborated_by": None,
            "capped": True,
        }

    def test_its_own_isotopologue_corroborates_it(self):
        d4 = list_row("a1", "C8H24O4Si4", "im-me")

        assert self._hold([d4, isotopologue_of("a1")]) == {"read": 1, "capped": 0}
        assert d4["tier"] == TIER_ASSIGNED
        assert d4["provenance"]["minor_channel"]["corroborated_by"] == "isotopologue"

    def test_the_compound_through_the_modes_own_channel_corroborates_it(self):
        # One neutral, written in two orders: a composition, not a string.
        d4 = list_row("a1", "C8H24O4Si4", "im-me")
        molecular_ion = list_row("a2", "Si4O4C8H24", "im-ct")

        self._hold([d4, molecular_ion])

        assert d4["tier"] == TIER_ASSIGNED
        assert d4["provenance"]["minor_channel"]["corroborated_by"] == "second_channel"
        assert "minor_channel" not in molecular_ion["provenance"]

    def test_another_opened_channel_is_no_second_channel(self):
        # Methyl loss and proton transfer at once corroborate each other in the
        # cross-channel pass's count, not here: neither is the mode's.
        d4 = list_row("a1", "C8H24O4Si4", "im-me")
        protonated = list_row("a2", "C8H24O4Si4", "im-h")

        assert self._hold([d4, protonated]) == {"read": 2, "capped": 2}
        assert d4["tier"] == protonated["tier"] == TIER_CANDIDATE

    def test_a_secondary_channel_the_mode_declares_is_left_as_it_was(self):
        # The list was read through declared carbonate before any channel was
        # opened; only the formate the run opened for itself is held.
        through_carbonate = list_row("a1", "C5H8O4", "im-co3")
        through_formate = list_row("a2", "C10H18O5", "im-formate")

        held = self._hold(
            [through_carbonate, through_formate],
            ids=OPENED_NO3,
            minor=("[M+CO3]-", "[M+HCOO]-"),
            opened=("[M+HCOO]-",),
        )

        assert held == {"read": 1, "capped": 1}
        assert through_carbonate["tier"] == TIER_ASSIGNED
        assert "minor_channel" not in through_carbonate["provenance"]
        assert through_formate["tier"] == TIER_CANDIDATE

    def test_a_declared_secondary_channel_is_no_second_channel(self):
        through_carbonate = list_row("a1", "C10H18O5", "im-co3")
        through_formate = list_row("a2", "C10H18O5", "im-formate")

        self._hold(
            [through_carbonate, through_formate],
            ids=OPENED_NO3,
            minor=("[M+CO3]-", "[M+HCOO]-"),
            opened=("[M+HCOO]-",),
        )

        assert through_formate["provenance"]["minor_channel"]["corroborated_by"] is None


class TestAListsReadingThroughAGatedChannel:
    """The partner gate reads a list's reading through an opened channel as it
    reads the search's, and never moves the list's compound off the row."""

    @staticmethod
    def _gate(rows, ids, minor, gated=None):
        return apply_partner_gates(
            rows,
            notation_by_id=ids,
            minor_channels=frozenset(minor),
            partner_gated_channels=frozenset(minor if gated is None else gated),
            tier_bands=BANDS,
        )

    def test_without_a_partner_the_list_keeps_its_compound_under_the_cap(self):
        # The search's row here would become the acid (the mode's reading); the
        # list named C10H18O5, so the row keeps it, capped, and the acid stays
        # on the row as the rival the cross-channel pass names.
        pinic = list_row(
            "a1",
            "C10H18O5",
            "im-formate",
            capped=True,
            tier=TIER_CANDIDATE,
            alternatives=[("C11H20O7", "im-deprot")],
        )
        rows = [pinic]

        summary = self._gate(rows, OPENED_NO3, minor=("[M+HCOO]-",))
        apply_cross_channel(
            rows,
            notation_by_id=OPENED_NO3,
            minor_channels=frozenset({"[M+HCOO]-"}),
        )

        assert pinic["assigned_formula"] == "C10H18O5"
        assert pinic["ionization_mechanism_id"] == "im-formate"
        assert pinic["tier"] == TIER_CANDIDATE
        assert pinic["provenance"]["partner_gate"] == {
            "channel": "[M+HCOO]-",
            "partner": False,
            "kept": PARTNER_GATE_LIST,
        }
        assert (summary["swapped"], summary["list_kept"]) == (0, 1)
        assert pinic["provenance"]["cross_channel"][REASON_AMBIGUOUS_ADDUCT] == {
            "alternative": "C11H20O7",
            "via": "[M-H]-",
        }

    def test_a_search_row_in_its_place_is_still_moved(self):
        search = ledger_row(
            "b1",
            "C10H18O5",
            "im-formate",
            capped=True,
            tier=TIER_CANDIDATE,
            alternatives=[("C11H20O7", "im-deprot")],
        )

        summary = self._gate([search], OPENED_NO3, minor=("[M+HCOO]-",))

        assert search["assigned_formula"] == "C11H20O7"
        assert (summary["swapped"], summary["list_kept"]) == (1, 0)

    def test_with_nothing_to_move_to_it_is_kept_as_any_row_is(self):
        # The siloxane's ion reads no other way the grid can hold.
        d4 = list_row("a1", "C8H24O4Si4", "im-me", capped=True, tier=TIER_CANDIDATE)

        summary = self._gate([d4], OPENED_CT, minor=("[M-CH3]+", "[M+H]+"))

        assert d4["provenance"]["partner_gate"]["kept"] == PARTNER_GATE_KEPT
        assert d4["tier"] == TIER_CANDIDATE
        assert summary["list_kept"] == 0

    def test_on_a_partner_the_reading_stands_and_the_cap_does_not_hold_it(self):
        # The partner is the search's row: the cap after the gate reads both
        # stages, where Stage A's own hold at build time saw Stage A's alone.
        d4 = list_row("a1", "C8H24O4Si4", "im-me")
        molecular_ion = ledger_row("b1", "C8H24O4Si4", "im-ct")
        minor = frozenset({"[M-CH3]+", "[M+H]+"})

        self._gate([d4, molecular_ion], OPENED_CT, minor=minor)
        cap_second_channel(
            [d4, molecular_ion],
            notation_by_id=OPENED_CT,
            minor_channels=minor,
            opened_channels=minor,
        )

        assert d4["tier"] == TIER_ASSIGNED
        assert d4["provenance"]["partner_gate"]["partner"] is True
        assert d4["provenance"]["minor_channel"] == {
            "corroborated_by": "second_channel",
            "capped": False,
        }

    def test_a_stronger_rival_is_weighed_and_does_not_take_the_row(self):
        # Toluene less a hydride, from a list, against protonated C7H6: the
        # sample shows C7H6 thirty times as brightly. The search's row would
        # be moved to it; the list's keeps toluene, and the cross-channel pass
        # holds it at candidate with the rival it shows.
        ids = {"im-ct": "[M]+.", "im-hydride": "[M-H]+", "im-h": "[M+H]+"}
        minor = ("[M-H]+", "[M+H]+")
        tropylium = list_row(
            "a1",
            "C7H8",
            "im-hydride",
            alternatives=[("C7H6", "im-h")],
        )
        toluene = ledger_row("b1", "C7H8", "im-ct", intensity=1.0e5)
        c7h6 = ledger_row("b2", "C7H6", "im-ct", intensity=3.0e6)
        rows = [tropylium, toluene, c7h6]

        summary = self._gate(rows, ids, minor)
        apply_cross_channel(rows, notation_by_id=ids, minor_channels=frozenset(minor))

        assert tropylium["assigned_formula"] == "C7H8"
        gate = tropylium["provenance"]["partner_gate"]
        assert gate["kept"] == PARTNER_GATE_LIST
        assert gate["partner"] is True
        assert [(entry["reading"], entry["decisive"]) for entry in gate["contest"]] == [
            ("C7H6", False)
        ]
        assert (summary["contest_swapped"], summary["list_kept"]) == (0, 1)
        assert tropylium["tier"] == TIER_CANDIDATE
        assert tropylium["provenance"]["cross_channel"][REASON_AMBIGUOUS_ADDUCT][
            "shown"
        ]


@pytest.mark.parametrize(
    ("listed", "corroboration"),
    [(frozenset({"C7H8"}), "list"), (frozenset(), None)],
    ids=["listed", "unlisted"],
)
def test_the_folds_reading_records_a_list_as_a_run_does(listed, corroboration):
    """The stage list's judging rounds tell the second-channel cap what the
    lists name, on every path (``judging_loop.Judging.cap``): a reading the gate
    swapped in is corroborated by a list where a later round took its partner
    away, and held where nothing names it (``TestThePartnerGate.
    test_a_swapped_in_reading_a_list_names_is_corroborated_by_the_list`` is
    the same ledger through the gate and the cap alone). The run-less fold's own rows
    are Stage A's, which the gate never swaps, so the rows here are a
    search's."""
    benzyl = ledger_row(
        "benzyl", "C7H6", "im-h", alternatives=(("H8C7", "im-hydride"),)
    )
    partner = ledger_row("tol", "C7H8", "im-ct", intensity=3.0e6)
    partner["provenance"]["partner_gate"] = {
        "channel": "[M+H]+",
        "partner": False,
        "displaced": "C7H7",
        "through": "[M]+.",
    }
    partner["alternatives"] = [
        {
            "assigned_formula": "C7H7",
            "ionization_mechanism_id": "im-h",
            "same_ion": True,
            "plausibility": 1.0,
            "partner_gate": "unmet",
        }
    ]
    seen = ledger_row("c7h7", "C7H7", "im-ct", intensity=2.0e5)
    opened = frozenset({"[M+H]+", "[M-H]+"})

    judging = judging_loop.Judging(
        [benzyl, partner, seen],
        model=MeasurementModel.v1(SampleMassAccuracy(), 1.0),
        fallback_sigma_ppm=1.0,
        notation_by_id={mid: notation for notation, mid in CT_IDS.items()},
        mz_tolerance_ppm=3.0,
        abundance_floor=0.01,
        max_alternatives=5,
        tier_bands=BANDS,
        minor_channels=opened,
        partner_gated_channels=opened,
        listed_formulas=listed,
        opened_channels=opened,
    )
    judging.refit()
    judging.judge()
    judging.cap()
    benzyl = next(
        row for row in judging.judged if row["peak_assignment_id"] == "benzyl"
    )

    assert (benzyl["assigned_formula"], benzyl["ionization_mechanism_id"]) == (
        "H8C7",
        "im-hydride",
    )
    assert benzyl["provenance"]["minor_channel"]["corroborated_by"] == corroboration
    # The cap's own verdict: the tiering rules after it may still hold the
    # row for reasons of their own.
    assert benzyl["provenance"]["minor_channel"]["capped"] is (corroboration is None)
    # ...and the round's tiering record says what the cap judged and held:
    # the swapped-in reading, and the partner's row, which the gate read back
    # through the proton channel because the sample shows C7H7.
    assert judging.another_round() is False
    assert judging.result().tiering["second_channel"] == {
        "read": 2,
        "capped": int(corroboration is None),
        "list_read": 0,
        "list_capped": 0,
    }


class TestEachSecondChannelConfigurationLiftsWhatItsTableSays:
    """One rule (``engine.SecondChannelRule``), four configurations, each
    lifted by exactly what its row says, read through the code that applies
    it:

    | configuration | isotopologue | list | partner |
    | -- | -- | -- | -- |
    | SEARCH_READING_RULE | no | yes | mode channel, candidate or better |
    | LIST_READING_RULE | yes | no | mode channel, candidate or better |
    | PARTNER_RULE | no | no | mode channel, candidate or better |
    | CORROBORATION_RULE | no | no | mode channel, candidate or better |

    The first two through the second-channel cap (``cap_second_channel``),
    on a search's reading and on a list's reading through a channel the run
    opened; the partner configuration through ``shows_molecule``, which the
    partner gate, the cross-channel pass and the fragment claim read; the
    corroboration configuration through ``cross_channel.read_cross_channel``,
    the count the tier's caps read.
    A partner's tier is read under the mass gate's ceiling, a channel the run
    cannot name is no channel of any configuration, and a row through the
    reading's own channel is no second channel.
    """

    NOTATIONS = {
        "im-h": "[M+H]+",
        "im-ct": "[M]+.",
        "im-nh4": "[M+NH4]+",
        "im-na": "[M+Na]+",
    }
    MINOR = frozenset({"[M+NH4]+", "[M+Na]+"})
    NEUTRAL = "C6H12O6"

    def _reading(self, source="untargeted"):
        return {
            "peak_assignment_id": "reading",
            "role": "M0",
            "assigned_formula": self.NEUTRAL,
            "ionization_mechanism_id": "im-nh4",
            "source": source,
            "tier": TIER_ASSIGNED,
            "provenance": {},
        }

    def _partner(self, mechanism="im-ct", tier=TIER_CANDIDATE, ceiling=None):
        row = {
            "peak_assignment_id": "partner",
            "role": "M0",
            "assigned_formula": "H12C6O6",
            "ionization_mechanism_id": mechanism,
            "source": "untargeted",
            "tier": tier,
            "provenance": {},
        }
        if ceiling is not None:
            row["provenance"]["mass_gate"] = {"ceiling": ceiling}
        return row

    #: What lifts each configuration, by the evidence it is offered.
    TABLE = {
        "SEARCH_READING_RULE": {
            "isotopologue": False,
            "list": True,
            "mode partner": True,
            "partner under candidate": False,
            "partner the mass gate holds under candidate": False,
            "opportunistic partner": False,
            "unnamed channel": False,
            "the reading's own channel": False,
        },
        "LIST_READING_RULE": {
            "isotopologue": True,
            "list": False,
            "mode partner": True,
            "partner under candidate": False,
            "partner the mass gate holds under candidate": False,
            "opportunistic partner": False,
            "unnamed channel": False,
            "the reading's own channel": False,
        },
        "PARTNER_RULE": {
            "isotopologue": False,
            "list": False,
            "mode partner": True,
            "partner under candidate": False,
            "partner the mass gate holds under candidate": False,
            "opportunistic partner": False,
            "unnamed channel": False,
            "the reading's own channel": False,
        },
        "CORROBORATION_RULE": {
            "isotopologue": False,
            "list": False,
            "mode partner": True,
            "partner under candidate": False,
            "partner the mass gate holds under candidate": False,
            "opportunistic partner": False,
            "unnamed channel": False,
            "the reading's own channel": False,
        },
    }

    def _offered(self, evidence):
        """The partner rows, list and isotopologue one piece of evidence is."""
        partners: list[dict] = []
        listed: frozenset[str] = frozenset()
        isotopologue = False
        if evidence == "isotopologue":
            isotopologue = True
        elif evidence == "list":
            listed = frozenset({self.NEUTRAL})
        elif evidence == "mode partner":
            partners = [self._partner()]
        elif evidence == "partner under candidate":
            partners = [self._partner(tier="below_assignability")]
        elif evidence == "partner the mass gate holds under candidate":
            partners = [self._partner(ceiling="below_assignability")]
        elif evidence == "opportunistic partner":
            partners = [self._partner(mechanism="im-na")]
        elif evidence == "unnamed channel":
            partners = [self._partner(mechanism="im-unnamed")]
        elif evidence == "the reading's own channel":
            partners = [self._partner(mechanism="im-nh4")]
        return partners, listed, isotopologue

    def _capped(self, evidence, source, **rules):
        """Whether the cap corroborates the reading on this evidence, and its
        verdict."""
        partners, listed, isotopologue = self._offered(evidence)
        reading = self._reading(source)
        lines = (
            [
                {
                    "peak_assignment_id": "reading-iso",
                    "role": "iso_child",
                    "owner_peak_assignment_id": "reading",
                    "tier": TIER_ASSIGNED,
                }
            ]
            if isotopologue
            else []
        )
        cap_second_channel(
            [reading, *partners, *lines],
            notation_by_id=self.NOTATIONS,
            minor_channels=self.MINOR,
            opened_channels=self.MINOR,
            listed_formulas=listed,
            **rules,
        )
        return reading

    def _lifted(self, configuration, evidence):
        """Whether the code that applies a configuration lifts a reading
        through ``[M+NH4]+`` on this evidence."""
        if configuration in ("SEARCH_READING_RULE", "LIST_READING_RULE"):
            source = (
                "untargeted" if configuration == "SEARCH_READING_RULE" else ("database")
            )
            verdict = self._capped(evidence, source)["provenance"]["minor_channel"]
            assert verdict["capped"] is (verdict["corroborated_by"] is None)
            return verdict["corroborated_by"] is not None
        partners, _, _ = self._offered(evidence)
        if configuration == "PARTNER_RULE":
            return any(
                engine_module.shows_molecule(row, self.NOTATIONS, self.MINOR)
                for row in partners
            )
        reading = self._reading()
        read_cross_channel(
            [reading, *partners],
            notation_by_id=self.NOTATIONS,
            minor_channels=self.MINOR,
        )
        return reading["provenance"]["cross_channel"]["corroborated"]

    @pytest.mark.parametrize(
        ("configuration", "evidence"),
        [
            (configuration, evidence)
            for configuration, row in TABLE.items()
            for evidence in row
        ],
    )
    def test_the_configuration_lifts_what_its_row_says(self, configuration, evidence):
        assert (
            self._lifted(configuration, evidence) is self.TABLE[configuration][evidence]
        )

    @pytest.mark.parametrize(
        ("kind", "source", "other"),
        [
            ("search_rule", "untargeted", "database"),
            ("list_rule", "database", "untargeted"),
        ],
    )
    @pytest.mark.parametrize(
        ("evidence", "lifted"),
        [
            ("partner under candidate", True),
            ("opportunistic partner", True),
            ("unnamed channel", False),
            ("the reading's own channel", False),
        ],
    )
    def test_the_cap_reads_its_configurations_partner_bar(
        self, kind, source, other, evidence, lifted
    ):
        """The cap's partner is its configuration's: a rule that takes a
        partner at any tier through any channel lifts a reading the default
        one holds, and still not on the reading's own channel, while the
        other kind of reading keeps its own configuration's bar."""
        wide = SecondChannelRule(
            isotopologue=kind == "list_rule",
            listed=kind == "search_rule",
            partner_tiers=None,
            partner_channels=PARTNER_ANY_CHANNEL,
        )
        verdict = self._capped(evidence, source, **{kind: wide})["provenance"][
            "minor_channel"
        ]
        assert (verdict["corroborated_by"] is not None) is lifted
        held = self._capped(evidence, other, **{kind: wide})["provenance"][
            "minor_channel"
        ]
        assert held["corroborated_by"] is None

    @pytest.mark.parametrize("counted", [True, False])
    def test_a_partner_the_reading_does_not_count_is_no_second_channel(self, counted):
        """The reading's own channel is opportunistic, so without the partner
        no row of its neutral is one the rule counts."""
        reading = self._reading()
        if not counted:
            reading["provenance"]["uncounted_partners"] = [
                {"partner_peak_assignment_id": "partner", "via": "[M+H]+"}
            ]
        read_cross_channel(
            [reading, self._partner()],
            notation_by_id=self.NOTATIONS,
            minor_channels=self.MINOR,
        )
        assert reading["provenance"]["cross_channel"]["corroborated"] is counted

    def test_the_sample_shows_its_molecule_by_the_partner_configuration(self):
        for row in (
            self._partner(),
            self._partner(tier="below_assignability"),
            self._partner(mechanism="im-nh4"),
        ):
            assert engine_module.shows_molecule(
                row, self.NOTATIONS, self.MINOR
            ) is engine_module.PARTNER_RULE.is_partner(row, self.NOTATIONS, self.MINOR)

    def test_the_cap_reads_each_kind_of_row_by_its_configuration(self):
        # A search's reading and a list's reading through an opened channel,
        # each with an isotopologue and named by a list: the list lifts the
        # search's, the isotopologue the list's.
        search = {**self._reading(), "peak_assignment_id": "s", "source": "untargeted"}
        listed_row = {
            **self._reading(),
            "peak_assignment_id": "l",
            "source": "database",
        }
        lines = [
            {
                "peak_assignment_id": f"{owner}-iso",
                "role": "iso_child",
                "owner_peak_assignment_id": owner,
                "tier": TIER_ASSIGNED,
            }
            for owner in ("s", "l")
        ]
        held = cap_second_channel(
            [search, listed_row, *lines],
            notation_by_id=self.NOTATIONS,
            minor_channels=self.MINOR,
            opened_channels=self.MINOR,
            listed_formulas=frozenset({self.NEUTRAL}),
        )
        assert search["provenance"]["minor_channel"]["corroborated_by"] == "list"
        assert listed_row["provenance"]["minor_channel"]["corroborated_by"] == (
            "isotopologue"
        )
        assert held == {"read": 1, "capped": 0, "list_read": 1, "list_capped": 0}
