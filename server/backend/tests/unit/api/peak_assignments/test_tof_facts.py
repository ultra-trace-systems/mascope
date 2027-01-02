"""The instrument class and the TOF test set, recorded as facts (MAS-1709).

The rules are the library's (``libraries/tools/tests/test_tof_test_set.py``);
these pin what the backend reads them over and records: the run's class, the
batch's class, axis and probe, and each batch peak's record. See
``tof_facts.py``.
"""

from types import SimpleNamespace

import numpy as np
import pytest

from mascope_backend.api.new.peak_assignments import tof_facts
from mascope_backend.api.new.peak_assignments.batch_peaks import compute_consensus
from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    is_stale,
    tof_test_set_record_of,
)
from mascope_backend.api.new.peak_assignments.run_snapshot import (
    measurement_model_record,
)
from mascope_tools.composition.ms2.subformula import ion_mz
from mascope_tools.composition.tof_test_set import (
    ASSIGNED_EVIDENCE,
    CLASS_ORBITRAP,
    CLASS_TOF,
    TofAxis,
    instrument_class_record,
)


AXIS = TofAxis(mu=0.0, sigma=2.0, first=60.0, last=250.0, n=5)


def _anchor(ion, formula, mz=None, mechanism="m-no3", batch_peak_id="bp-1", **kw):
    return SimpleNamespace(
        batch_peak_id=batch_peak_id,
        consensus_ion_formula=ion,
        consensus_formula=formula,
        consensus_role=None,
        ionization_mechanism_id=mechanism,
        mz=ion_mz(ion) if mz is None else mz,
        role="M0",
        isotopologue_of=None,
        provenance={},
        **kw,
    )


def _calibration(*ions):
    return {
        "status": "ok",
        "quality": {
            "points": [
                {"ion": ion, "target_mz": mz, "residual_ppm": 0.1, "retained": True}
                for ion, mz in ions
            ]
        },
    }


TOF_CAL = _calibration(("NO3-", 61.988), ("HNO3NO3-", 124.984), ("C2HF3O2NO3-", 175.98))


# --- the run --------------------------------------------------------------------


def test_a_run_reads_r200_off_its_width_model():
    def resolution(mz):
        return np.asarray(mz, dtype=float) * 0 + 30_000.0

    record = tof_facts.run_instrument_class(resolution, "orbi")
    assert record == instrument_class_record(30_000.0, "orbi")
    assert record["assessed"] is False


def test_a_run_whose_width_model_cannot_be_read_has_no_class():
    def broken(mz):
        raise ValueError("no function")

    assert tof_facts.run_instrument_class(broken, "tof")["class"] is None
    assert tof_facts.run_instrument_class(None, "tof")["class"] is None


def test_the_run_keeps_its_class_in_its_measurement_model_record():
    model = SimpleNamespace(record=lambda: {"version": 2}, version=2)
    record = measurement_model_record(
        model, instrument_class={"class": CLASS_TOF, "r200": 9000.0}
    )
    # Read back by the name the batch reads, not through the constant.
    assert record["instrument_class"] == {"class": CLASS_TOF, "r200": 9000.0}
    assert "instrument_class" not in measurement_model_record(model)


# --- the batch's class ------------------------------------------------------------


def test_an_orbitrap_file_at_r200_30000_is_not_assessed():
    # An Orbitrap file's type, a width under the bar, and no TOF axis: an
    # Orbitrap file is no TOF file, whatever its calibration record holds.
    sample = SimpleNamespace(
        sample_item_id="s1", filename="2026_01_01_a", mz_calibration=TOF_CAL
    )
    classes = {"s1": instrument_class_record(30_000.0, "orbi")}
    axis, axis_record = tof_facts.batch_axis([sample], classes)
    assert axis is None
    assert axis_record["reason"] == "no_fitted_file"
    record = tof_facts.batch_instrument(classes, axis)
    assert record["class"] == CLASS_TOF
    assert record["assessed"] is False
    assert record["tof_test_set"] is False
    assert record["reason"] == "no_tof_axis"


def test_a_tof_batch_with_no_fitted_axis_is_not_assessed():
    samples = [
        SimpleNamespace(
            sample_item_id=f"s{i}",
            filename=f"2026_01_01_{i}",
            mz_calibration={"mode": 1, "par": {}, "verified": True},
        )
        for i in range(2)
    ]
    classes = {
        s.sample_item_id: instrument_class_record(9_000.0, "tof") for s in samples
    }
    axis, axis_record = tof_facts.batch_axis(samples, classes)
    assert axis is None
    assert axis_record["reason"] == "no_points"
    record = tof_facts.batch_instrument(classes, axis)
    assert (record["assessed"], record["reason"]) == (False, "no_tof_axis")


def test_a_tof_batch_with_a_fitted_axis_is_assessed_with_the_test_set(monkeypatch):
    samples = [
        SimpleNamespace(
            sample_item_id=f"s{i}", filename=f"2026_01_01_{i}", mz_calibration=TOF_CAL
        )
        for i in range(2)
    ]
    # One run recorded its file's type; the other's is read off its file.
    monkeypatch.setattr(tof_facts, "get_instrument_type", lambda filename: "tof")
    axis, axis_record = tof_facts.batch_axis(
        samples, {"s0": instrument_class_record(9_000.0, "tof")}
    )
    assert axis is not None and axis_record["fitted"]
    record = tof_facts.batch_instrument(
        {"s0": instrument_class_record(9_000.0, "tof"), "s1": None}, axis
    )
    assert record["assessed"] is True
    assert record["tof_test_set"] is True
    assert (record["samples"], record["samples_unrecorded"]) == (2, 1)
    assert record["by_class"] == {"tof": 1}


def test_an_orbitrap_class_batch_is_assessed_and_a_classless_one_not():
    orbi = tof_facts.batch_instrument(
        {"s1": instrument_class_record(120_000.0, "orbi")}, None
    )
    assert (orbi["class"], orbi["assessed"], orbi["tof_test_set"]) == (
        CLASS_ORBITRAP,
        True,
        False,
    )
    none = tof_facts.batch_instrument(
        {"s1": instrument_class_record(None, "tof"), "s2": None}, AXIS
    )
    assert (none["assessed"], none["reason"]) == (False, "no_width_model")


def test_a_batch_whose_runs_recorded_no_class_says_so():
    # Its samples ran before the record: their width models are not missing,
    # only unread.
    record = tof_facts.batch_instrument({"s1": None, "s2": None}, AXIS)
    assert (record["class"], record["assessed"]) == (None, False)
    assert record["reason"] == "class_unrecorded"
    assert (record["samples"], record["samples_unrecorded"]) == (2, 2)


# --- a batch peak -----------------------------------------------------------------


def _at(mz, *ppm):
    return [mz * (1 + p * 1e-6) for p in ppm]


def test_a_tof_batch_peak_four_sigma_off_the_axis_records_tof_off_window():
    ion = "C2HF3O2NO3-"
    exact = ion_mz(ion)
    # A seeded anchor sits at its ion's exact m/z; its members 4 sigma off.
    anchor = _anchor(ion, "C2HF3O2", mz=exact)
    members = _at(exact, 7.8, 8.0, 8.2)
    # A member with no m/z takes no part.
    record = tof_facts.peak_record(anchor, [*members, None], AXIS, notation="[M+NO3]-")
    assert record["pooled_mz"] == pytest.approx(members[1], abs=1e-6)
    assert record["tof_off_window"] is True
    assert record["z"] == pytest.approx(4.0, abs=0.01)
    # Its position is the members' scatter about their median.
    assert record["position_ppm"] == pytest.approx(1.4826 * 0.2 / np.sqrt(3), abs=1e-3)
    # The reading it was read for, so the consensus keeps it while it stands.
    assert (record["ion_formula"], record["formula"]) == (ion, "C2HF3O2")
    assert record["ionization_mechanism_id"] == "m-no3"
    assert record["members"] == 3


def test_a_peak_minted_off_its_members_reads_where_they_sit():
    ion = "C2HF3O2NO3-"
    exact = ion_mz(ion)
    # Minted 3 ppm under its members (one sample's m/z, corrected), at z
    # -3.5; its members 4 ppm off the ion, z -2: inside.
    anchor = _anchor(ion, "C2HF3O2", mz=exact * (1 - 7e-6))
    record = tof_facts.peak_record(anchor, _at(exact, -4.0, -4.0), AXIS)
    assert record["z"] == pytest.approx(-2.0, abs=0.01)
    assert record["tof_off_window"] is False
    # No member with an m/z: no pooled m/z, no record.
    assert tof_facts.peak_record(anchor, [None], AXIS) is None


def test_the_members_m_z_are_recovered_from_their_offsets():
    anchor = _anchor("C2HF3O2NO3-", "C2HF3O2", mz=200.0)
    members = tof_facts.members_of(
        [anchor],
        [
            ("bp-1", "s0", 5.0, "pa-0"),
            ("bp-1", "s1", None, "pa-1"),
            ("bp-x", "s0", 1.0, None),
        ],
    )
    assert members == {"bp-1": [(200.001, "pa-0"), (200.0, "pa-1")]}


def test_a_peak_record_reads_its_lines_at_the_batchs_r200_and_its_channel():
    anchor = _anchor("C2HF3O2Br-", "C2HF3O2", mechanism="m-br")
    record = tof_facts.peak_record(
        anchor, [anchor.mz], AXIS, notation="[M+HNO3+NO3]-", r200=8_000.0
    )
    m2 = next(line for line in record["lines"] if line["nominal"] == 2)
    assert m2["fact"] is True
    assert "tolerance_da" in m2
    assert record["acid_cluster"] is True
    assert "silicon" not in record and "twins" not in record


# --- silicon: Assigned as facts (1C) ----------------------------------------------


def _row(formula, fit=0.9, mechanism="m-no3", **provenance):
    return {
        "peak_assignment_id": f"pa-{formula}",
        "role": "M0",
        "assigned_formula": formula,
        "ion_formula": None,
        "ionization_mechanism_id": mechanism,
        "fit_score": fit,
        "provenance": provenance,
    }


def test_an_si_reading_with_no_chain_records_it():
    reading = tof_facts.assigned_reading([_row("C3H10OSi")], "[M+NO3]-")
    assert reading["assigned"] is True
    chains = tof_facts.silicon_chains(["C3H10OSi"])
    record = tof_facts.silicon_record("C3H10OSi", reading, chains)
    assert record["chain_assigned"] == 1
    assert record["evidenced"] is False
    assert record["tof_silicon"] is True


def test_an_si_reading_on_a_chain_of_three_assigned_readings_is_on_it():
    d3, d4, d5 = "C6H18O3Si3", "C8H24O4Si4", "C10H30O5Si5"
    chains = tof_facts.silicon_chains([d3, d4, d5, "C9H16O4"])
    record = tof_facts.silicon_record(d4, {"assigned": True}, chains)
    assert record["chain"] == sorted([d3, d4, d5])
    assert (record["evidenced"], record["tof_silicon"]) == (True, False)
    two = tof_facts.silicon_chains([d3, d4])
    assert tof_facts.silicon_record(d4, {}, two)["tof_silicon"] is True


def test_the_evidence_is_the_fit_times_the_plausibility():
    # A formula the rules weigh down: a fit over the bar, an evidence under.
    plausibility = tof_facts.formula_plausibility("C2H8O2Si2")
    assert plausibility < 1
    row = _row("C2H8O2Si2", fit=0.9)
    assert tof_facts.evidence_of(row) == pytest.approx(0.9 * plausibility)
    assert tof_facts.assigned_reading([row], None)["assigned"] is False


def test_the_evidence_is_the_one_the_run_stored():
    # Graded in the run's windows, a formula's plausibility can be under the
    # one read here: the run's number decides, both ways.
    high_fit = _row("C8H24O4Si4", fit=0.95, evidence=0.7)
    assert tof_facts.evidence_of(high_fit) == 0.7
    assert tof_facts.assigned_reading([high_fit], None)["assigned"] is False
    low_fit = _row("C8H24O4Si4", fit=0.5, evidence=0.8)
    assert tof_facts.assigned_reading([low_fit], None)["assigned"] is True
    # A stored evidence that is no number is none: the fit decides.
    for unread in ("x", float("nan")):
        assert (
            tof_facts.evidence_of(_row("C8H24O4Si4", fit=None, evidence=unread)) is None
        )
    bare = {"fit_score": 0.5, "assigned_formula": "C8H24O4Si4", "provenance": None}
    assert tof_facts.evidence_of(bare) == pytest.approx(
        0.5 * tof_facts.formula_plausibility("C8H24O4Si4")
    )


def test_the_floor_reads_the_plausibility_the_run_stored():
    stored = _row("C8H24O4Si4", plausibility=0.05)
    assert tof_facts.setters_of(stored, None) == ["plausibility_floor"]
    assert tof_facts.plausibility_of(_row("C8H24O4Si4", plausibility=0.5)) == 0.5
    assert tof_facts.plausibility_of(_row("C8H24O4Si4")) == pytest.approx(
        tof_facts.formula_plausibility("C8H24O4Si4")
    )


def test_assigned_reads_the_evidence_bar():
    plausibility = tof_facts.formula_plausibility("C8H24O4Si4")
    at = ASSIGNED_EVIDENCE / plausibility
    assert tof_facts.assigned_reading([_row("C8H24O4Si4", fit=at)], None)["assigned"]
    below = tof_facts.assigned_reading([_row("C8H24O4Si4", fit=at - 0.01)], None)
    assert below["assigned"] is False
    assert below["evidence"] == pytest.approx(
        ASSIGNED_EVIDENCE - 0.01 * plausibility, abs=1e-3
    )
    assert tof_facts.assigned_reading([_row("C8H24O4Si4", fit=None)], None) == {
        "assigned": False,
        "members": 0,
        "evidence": None,
        "setters": [],
    }


def test_a_setter_keeps_a_reading_from_counting():
    off = _row("C8H24O4Si4", mass_gate={"mass_z": 6.5})
    reading = tof_facts.assigned_reading([off], None)
    assert reading == {
        "assigned": False,
        "members": 0,
        "evidence": reading["evidence"],
        "setters": ["mass_z"],
    }
    # Where the gate kept none, the row's own z; at 6 it is no setter.
    assert tof_facts.setters_of(_row("C8H24O4Si4", mass_z=-6.2), None) == ["mass_z"]
    assert tof_facts.setters_of(_row("C8H24O4Si4", mass_z=6.0), None) == []
    # A second member the setter does not name counts.
    assert tof_facts.assigned_reading([off, _row("C8H24O4Si4")], None)["members"] == 1


def test_the_setters_are_asked_as_the_exemption_asks_them():
    # An oxygen-free neutral on an oxygen-bound anion: an ion rule, asked of
    # a list-named row too.
    listed = {"reference_identities": [{"name": "x"}]}
    assert tof_facts.setters_of(_row("C10H16"), "[M+NO3]-") == ["oxygen_free_cluster"]
    assert tof_facts.setters_of(_row("C10H16", **listed), "[M+NO3]-") == [
        "oxygen_free_cluster"
    ]
    # A carbon-free formula off the allowlist: a composition rule, spared a
    # list-named row.
    assert "carbon_free" in tof_facts.setters_of(_row("H6O3S2"), None)
    assert "carbon_free" not in tof_facts.setters_of(_row("H6O3S2", **listed), None)


def test_the_plausibility_floor_is_a_setter(monkeypatch):
    monkeypatch.setattr(tof_facts, "formula_plausibility", lambda formula: 0.05)
    assert tof_facts.setters_of(_row("C8H24O4Si4"), None) == ["plausibility_floor"]


def test_a_refuted_cf2_ladder_is_a_setter():
    # MAS-1708's facts on a fluorine row: a ladder a line refuted names the row
    # whose count is in doubt, a list-named one too; a ladder nothing refuted,
    # or none, does not.
    def ladder(refuted_by, formula="C6H10F4OSi", *, unconfirmed=True, **more):
        facts = {
            "fluorine": {"f": 4, "confirmed_by": [], "unconfirmed": unconfirmed},
            "cf2_ladder": {"refuted_by": {"by": refuted_by} if refuted_by else None},
        }
        return _row(formula, peak_facts=facts, **more)

    refuted = ladder("13c_line")
    assert tof_facts.setters_of(refuted, None) == ["refuted_fluorine_ladder"]
    listed = ladder("alias_twin", reference_identities=[{"name": "x"}])
    assert tof_facts.setters_of(listed, None) == ["refuted_fluorine_ladder"]
    assert tof_facts.setters_of(ladder(None), None) == []
    assert tof_facts.setters_of(_row("C6H10F4OSi", peak_facts={}), None) == []
    # A count nothing doubts: a line confirms it, or it is an acid's.
    assert tof_facts.setters_of(ladder("13c_line", unconfirmed=False), None) == []
    assert tof_facts.setters_of(ladder("13c_line", "C4HF7O2"), None) == []
    reading = tof_facts.assigned_reading([refuted], None)
    assert (reading["assigned"], reading["setters"]) == (
        False,
        ["refuted_fluorine_ladder"],
    )
    assert tof_facts.assigned_reading([ladder(None)], None)["assigned"] is True


def test_a_member_commits_the_reading_only_through_its_mechanism():
    anchor = _anchor("C8H24O4Si4NO3-", "C8H24O4Si4")
    assert tof_facts.commits_reading(_row("C8H24O4Si4"), anchor)
    assert not tof_facts.commits_reading(_row("C8H24O4Si4", mechanism="other"), anchor)
    assert not tof_facts.commits_reading(
        {**_row("C8H24O4Si4"), "role": "iso_child"}, anchor
    )
    assert not tof_facts.commits_reading(_row("C9H24O4Si4"), anchor)
    assert not tof_facts.commits_reading(None, anchor)


# --- the HNO3 twins ---------------------------------------------------------------


SPACE = {
    "profile": "NO3",
    "context": None,
    "element_ranges": "C0-40 H0-80 N0-4 O0-20",
    "nox_skeleton": False,
}


def test_the_twins_read_the_ion_through_the_hno3_cluster():
    split = {"ion": "C3H5O7N2-", "channel": "[M+NO3]-", "space": SPACE}
    # A member reading another ion, in a space the twin's neutral is not
    # in: the member reading the ion names the space.
    other = {
        "ion": "C3H5O4-",
        "channel": "[M-H]-",
        "space": {**SPACE, "element_ranges": "C0-1 H0-4 O0-1"},
    }
    record = tof_facts.twins_record("C3H5O7N2-", [split, other], ["[M+NO3]-", "[M-H]-"])
    assert record["channels"] == ["[M+HNO3+NO3]-"]
    [twin] = record["readings"]
    assert twin["mechanism"] == "[M+HNO3+NO3]-"
    # The ion less HNO3 and NO3-: the neutral the twin leaves.
    assert twin["formula"] == "C3H4O"
    assert twin["plausible"] is True
    # No base channel, no space: none.
    assert tof_facts.twins_record("C3H5O7N2-", [split], ["[M-H]-"]) is None
    assert tof_facts.twins_record("C3H5O7N2-", [None], ["[M+NO3]-"]) is None


# --- the carry-over probe ----------------------------------------------------------


def _peak(ion, held):
    return (ion_mz(ion), held)


def test_the_probe_finds_the_nitrate_and_its_clusters():
    peaks = [
        _peak("NO3-", 10),
        _peak("CH2O2NO3-", 6),
        _peak("C2H2O4NO3-", 5),
        _peak("C2HF3O2NO3-", 9),
        _peak("C4H6O4NO3-", 4),
    ]
    record = tof_facts.probe_carryover(AXIS, peaks, 10)
    assert record["occurrence"] == 1.0
    assert record["clusters"] == ["C2H2O4", "C2HF3O2", "CH2O2"]
    assert record["carried"] is True
    # NO3- in 8 of 10 spectra: not carried.
    peaks[0] = _peak("NO3-", 8)
    assert tof_facts.probe_carryover(AXIS, peaks, 10)["carried"] is False


def test_the_probe_looks_in_the_axiss_window():
    exact = ion_mz("NO3-")
    near = exact * (1 + 5.9e-6)
    far = exact * (1 + 6.1e-6)
    assert tof_facts.probe_carryover(AXIS, [(near, 10)], 10)["occurrence"] == 1.0
    assert tof_facts.probe_carryover(AXIS, [(far, 10)], 10)["occurrence"] == 0.0


# --- the step -----------------------------------------------------------------------


@pytest.fixture
def batch(monkeypatch):
    """A bromide TOF batch of two samples, its axis fitted, with two Si
    readings one siloxane unit apart, of which one counts as Assigned, and a
    reading off its window, seeded at its ion's m/z with its member 9 ppm off
    it; the step's reads and write stood in for. Its ``written`` records, and
    its ``occurrences`` a test may move."""
    samples = [
        SimpleNamespace(
            sample_item_id=f"s{i}", filename=f"2026_01_01_{i}", mz_calibration=TOF_CAL
        )
        for i in range(2)
    ]
    si = _anchor("C8H24O4Si4Br-", "C8H24O4Si4", mechanism="m-br", batch_peak_id="bp-si")
    si5 = _anchor(
        "C10H30O5Si5Br-", "C10H30O5Si5", mechanism="m-br", batch_peak_id="bp-si5"
    )
    exact = ion_mz("C2HF3O2Br-")
    off = _anchor(
        "C2HF3O2Br-", "C2HF3O2", mz=exact, mechanism="m-br", batch_peak_id="bp-off"
    )
    bare = _anchor("C2HF3O2Br-", None, batch_peak_id="bp-none")
    # A reading no member holds: no pooled m/z, no record.
    lone = _anchor("C2H4O2Br-", "C2H4O2", mechanism="m-br", batch_peak_id="bp-lone")
    nitrate = _anchor("NO3-", None, batch_peak_id="bp-no3")
    occurrences = [
        ("bp-si", "s0", 0.0, "pa-si-0"),
        ("bp-si", "s1", 0.5, "pa-si-1"),
        ("bp-off", "s0", 9.0, "pa-off"),
        ("bp-si5", "s0", 0.0, "pa-si5"),
        ("bp-no3", "s0", 0.0, None),
        ("bp-no3", "s1", 0.0, None),
    ]
    rows = {
        "pa-si-0": {
            **_row("C8H24O4Si4", mechanism="m-br"),
            "peak_assignment_id": "pa-si-0",
        },
        "pa-si-1": {
            **_row("C8H24O4Si4", mechanism="m-br", fit=0.1),
            "peak_assignment_id": "pa-si-1",
        },
        "pa-off": {**_row("C2HF3O2", mechanism="m-br"), "peak_assignment_id": "pa-off"},
        # Under the evidence bar: no Assigned reading, so no link to bp-si.
        "pa-si5": {
            **_row("C10H30O5Si5", mechanism="m-br", fit=0.1),
            "peak_assignment_id": "pa-si5",
        },
    }
    written = {}

    async def load(sample_batch_id):
        anchors = [si, si5, off, bare, lone, nitrate]
        return samples, anchors, occurrences, {"m-br": "[M+Br]-"}

    async def config_of(sample_item_id):
        model = {"instrument_class": instrument_class_record(9_000.0, "tof")}
        return model, "BR"

    async def member_rows(ids):
        ids = set(ids)
        return {k: v for k, v in rows.items() if k in ids}

    async def write(sample_batch_id, records):
        written.update(records)
        return 0

    monkeypatch.setattr(tof_facts, "_load", load)
    monkeypatch.setattr(tof_facts, "sample_config_of", config_of)
    monkeypatch.setattr(tof_facts, "_member_rows", member_rows)
    monkeypatch.setattr(tof_facts, "_write_records", write)
    return SimpleNamespace(written=written, occurrences=occurrences)


@pytest.mark.asyncio
async def test_the_step_records_the_test_set_on_a_tof_batch(batch):
    outcome = await tof_facts.record_tof_test_set("b-1", batch_peak_run_id="run-1")
    data, batch = outcome["data"], batch.written
    assert data["instrument"]["class"] == CLASS_TOF
    assert data["instrument"]["r200"] == 9_000.0
    assert data["instrument"]["tof_test_set"] is True
    assert data["axis"]["fitted"] is True
    # Only the peaks that read a formula.
    assert sorted(batch) == ["bp-off", "bp-si", "bp-si5"]
    assert batch["bp-off"]["tof_off_window"] is True
    assert batch["bp-off"]["batch_peak_run_id"] == "run-1"
    si = batch["bp-si"]["silicon"]
    assert si["reading"]["assigned"] is True
    assert si["reading"]["members"] == 1
    assert si["tof_silicon"] is True
    # The chains are the Assigned readings': bp-si5 is not one.
    assert batch["bp-si5"]["silicon"]["reading"]["assigned"] is False
    assert data["silicon"] == {"readings": 2, "assigned": 1, "chains": []}
    # Read at the members' median: the seeded peak's one member, 9 ppm off.
    assert batch["bp-off"]["error_ppm"] == pytest.approx(9.0, abs=1e-3)
    # The position over the members (0 and 0.5 ppm off the anchor): their
    # scatter about their median.
    assert batch["bp-si"]["members"] == 2
    assert batch["bp-si"]["position_ppm"] == pytest.approx(
        1.4826 * 0.25 / np.sqrt(2), abs=1e-3
    )
    assert "silicon" not in batch["bp-off"]
    # Its lines at the batch's R(200).
    assert "tolerance_da" in batch["bp-off"]["lines"][0]
    # A bromide batch: the probe, NO3- in both samples and no cluster.
    assert data["carryover"]["occurrence"] == 1.0
    assert data["carryover"]["carried"] is False
    assert data["peaks_recorded"] == 3
    assert outcome["message"].startswith(
        "Recorded the instrument class of 2 of 2 samples: tof"
    )
    assert "1 outside the axis's window" in outcome["message"]


@pytest.mark.asyncio
async def test_the_probe_reads_each_peak_where_its_members_sit(batch):
    # The NO3- peak held by one sample of two: half the spectra.
    batch.occurrences.remove(("bp-no3", "s1", 0.0, None))
    data = (await tof_facts.record_tof_test_set("b-1"))["data"]
    assert data["carryover"]["occurrence"] == 0.5
    # Its members at its anchor and 20 ppm off it: its pooled m/z, 10 ppm off
    # the ion, is outside the window.
    batch.occurrences.append(("bp-no3", "s1", 20.0, None))
    data = (await tof_facts.record_tof_test_set("b-1"))["data"]
    assert data["carryover"]["occurrence"] == 0.0


@pytest.mark.asyncio
async def test_the_message_counts_the_samples_whose_run_recorded_a_class(
    batch, monkeypatch
):
    async def config_of(sample_item_id):
        return {}, "BR"

    monkeypatch.setattr(tof_facts, "sample_config_of", config_of)
    outcome = await tof_facts.record_tof_test_set("b-1")
    assert outcome["message"].startswith(
        "Recorded the instrument class of 0 of 2 samples: none; not assessed"
    )
    assert outcome["data"]["instrument"]["reason"] == "class_unrecorded"


@pytest.mark.asyncio
async def test_the_step_on_another_reagent_runs_no_probe(batch, monkeypatch):
    async def config_of(sample_item_id):
        return {"instrument_class": instrument_class_record(9_000.0, "tof")}, "NO3"

    monkeypatch.setattr(tof_facts, "sample_config_of", config_of)
    data = (await tof_facts.record_tof_test_set("b-1"))["data"]
    assert "carryover" not in data
    assert data["peaks_recorded"] == 3


@pytest.mark.asyncio
async def test_the_step_on_an_orbitrap_batch_records_its_class_alone(
    batch, monkeypatch
):
    async def config_of(sample_item_id):
        return {"instrument_class": instrument_class_record(120_000.0, "orbi")}, "BR"

    monkeypatch.setattr(tof_facts, "sample_config_of", config_of)
    outcome = await tof_facts.record_tof_test_set("b-1")
    data = outcome["data"]
    assert data["instrument"]["class"] == CLASS_ORBITRAP
    assert data["instrument"]["assessed"] is True
    assert "axis" not in data and "carryover" not in data
    assert batch.written == {}
    assert data["peaks_recorded"] == 0


# --- the consensus keeps the record ------------------------------------------------


def _members(formula="C2HF3O2", mechanism="m-no3"):
    return [
        dict(
            sample_item_id=f"s{i}",
            assigned_formula=formula,
            ion_formula="C2HF3O2NO3-",
            ionization_mechanism_id=mechanism,
            tier="assigned",
            fit_score=0.9,
            intensity=1.0,
            role="M0",
        )
        for i in range(3)
    ]


RECORD = {
    "ion_formula": "C2HF3O2NO3-",
    "formula": "C2HF3O2",
    "ionization_mechanism_id": "m-no3",
    "pooled_mz": 175.98,
    "tof_off_window": False,
}


def test_the_consensus_keeps_the_record_while_its_reading_stands():
    consensus = compute_consensus(_members(), tof_test_set=RECORD)
    # By the name the step writes, not through the constant.
    assert consensus.provenance["tof_test_set"] == RECORD
    anchor = SimpleNamespace(provenance={"tof_test_set": RECORD})
    assert tof_test_set_record_of(anchor) == RECORD


def test_another_reading_marks_the_record_stale():
    consensus = compute_consensus(_members(mechanism="m-br"), tof_test_set=RECORD)
    kept = consensus.provenance["tof_test_set"]
    assert is_stale(kept)
    anchor = SimpleNamespace(provenance={"tof_test_set": kept})
    assert tof_test_set_record_of(anchor) is None
    assert tof_test_set_record_of(anchor, stale=True) == kept
    # Anything else under the key is no record.
    assert (
        tof_test_set_record_of(SimpleNamespace(provenance={"tof_test_set": {}})) is None
    )


def test_the_recompute_carries_the_record(monkeypatch):
    from mascope_backend.api.new.peak_assignments import batch_peaks_controller

    seen = {}

    def consensus(members, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(consensus_tier="assigned", provenance={})

    monkeypatch.setattr(batch_peaks_controller, "compute_consensus", consensus)
    bp = SimpleNamespace(
        batch_peak_id="bp-1",
        provenance={"tof_test_set": RECORD},
        consensus_formula="C2HF3O2",
        consensus_ion_formula="C2HF3O2NO3-",
        ionization_mechanism_id="m-no3",
        candidates=None,
        isotopologue_of=None,
    )
    batch_peaks_controller._consensus_of(bp, [], None, None, None)
    assert seen["tof_test_set"] == RECORD
