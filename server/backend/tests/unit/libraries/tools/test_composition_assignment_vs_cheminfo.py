"""Compare the composition finder's candidates with a recording of ChemInfo's.

ChemInfo (https://info.cheminfo.org) is a public service that lists the
formulas within a mass window, an independent reference for what the finder
(`mascope_tools.composition.finder.find_compositions`) should find. These tests
do not call it: its answers to every case below are recorded once in
`cheminfo_recording.json`, beside this module, and each case compares the
finder's formulas with the recorded ones. The tests open no network connection,
so they run in CI and on every machine.

A case with no entry in the recording, or whose request (mass, ionizations,
precision, ranges) differs from the recorded one, fails: its recording no
longer answers what the case asks.

**Refreshing the recording.** Refresh it when a case is added, or when a
case's request changes (its mass, mechanism or ranges, or the defaults it takes
from `cheminfo_config`). Run this module with `MASCOPE_CHEMINFO_RECORD=1`::

    MASCOPE_CHEMINFO_RECORD=1 uv run pytest \\
        server/backend/tests/unit/libraries/tools/test_composition_assignment_vs_cheminfo.py

It asks the service once per case, rewrites the whole recording (the date
included), and then runs the cases against it. Read the recording's diff
before committing it: a formula the service added or dropped for a case whose
request did not change is the service changing, not the finder, and the
recording is the reference these tests trust. Never write the recording by
hand, and never fill it with the finder's own answers.
"""

import datetime
import json
import os
import socket
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from mascope_backend.api.new.cheminfo.config import cheminfo_config
from mascope_backend.api.new.cheminfo.utils import (
    to_custom_element_format,
    to_explicit_isotope_format,
)
from mascope_tools.composition import CompositionSearchConfig
from mascope_tools.composition.finder import find_compositions
from mascope_tools.composition.mechanism_notation import parse_mechanism
from mascope_tools.composition.utils import (
    normalize_formula_with_isotopes,
    parse_composition,
    to_hill_order,
)


# The service the recording was made from, and how long the refresh waits for
# each answer. Only the refresh reads these.
CHEMINFO_URL = "https://info.cheminfo.org"
CHEMINFO_ENDPOINT = "/v1/mfFromMonoisotopicMass"
REQUEST_TIMEOUT_S = 30.0

RECORDING = Path(__file__).with_name("cheminfo_recording.json")
RECORD_ENV = "MASCOPE_CHEMINFO_RECORD"


@dataclass(frozen=True)
class Case:
    """One comparison: a mass, the formula it was computed from, the
    mechanism, and the element ranges added to the defaults."""

    mz: float
    expected_formula: str
    ionization: str
    formula_ranges_addition: str = ""

    @property
    def key(self) -> str:
        """The case's entry in the recording."""
        return f"{self.ionization} {self.mz} {self.expected_formula}"


# Validate m/z -> formula with the bare electron capture mechanism only, to
# isolate formula finding and parsing from mechanism handling. All masses are
# computed for [M]-.
DIRECT_CASES = [
    # Basic test cases
    Case(46.00603, "CH2O2", "[M]-."),
    Case(62.99619, "HNO3", "[M]-."),
    Case(90.03224, "C3H6O3", "[M]-."),
    Case(227.00313, "C3H5N3O9", "[M]-."),
    Case(317.15923, "C13H23N3O6", "[M]-."),
    Case(323.07322, "C10H15N2O10", "[M]-."),
    Case(456.36089, "C30H48O3", "[M]-."),
    # Extended test cases, covering non-default parameters
    Case(62.9854, "O3^N", "[M]-.", "^N0-1"),
    Case(78.9189, "Br", "[M]-.", "Br0-1"),
    Case(80.9168, "Br", "[M]-.", "[81Br]0-1"),
    Case(96.96010, "HSO4", "[M]-.", "S0-1"),
    Case(141.92850, "CH3I", "[M]-.", "I0-1"),
    Case(195.90023, "CF3I", "[M]-.", "I0-1 F0-3"),
    Case(539.75763, "C15H12Br4O2", "[M]-.", "Br0-4"),
]

# Validate m/z -> neutral formula with various mechanisms. The masses are
# computed from known neutral masses with the case's mechanism.
MECHANISM_CASES = [
    # protonation, [M+H]+
    Case(47.01276, "CH2O2", "[M+H]+"),
    Case(64.00292, "HNO3", "[M+H]+"),
    Case(64.99995, "[15N]HO3", "[M+H]+", "[15N]0-1"),
    Case(91.03897, "C3H6O3", "[M+H]+"),
    # electron loss, [M]+.
    Case(46.00493, "CH2O2", "[M]+."),
    Case(47.00829, "[13C]H2O2", "[M]+.", "[13C]0-1"),
    Case(62.99509, "HNO3", "[M]+."),
    # H removal, [M-H]-
    Case(89.02441, "C3H6O3", "[M-H]-"),
    # bromide adduct, [M+Br]-
    Case(124.92437, "CH2O2", "[M+Br]-"),
    # nitrate adduct, [M+NO3]-
    Case(107.99384, "CH2O2", "[M+NO3]-"),
    # uronium adduct, [M+CH4N2O+H]+
    Case(124.03528, "HNO3", "[M+CH4N2O+H]+"),
]

ALL_CASES = DIRECT_CASES + MECHANISM_CASES


def _cheminfo_ionization(mechanism: str) -> str:
    """A mechanism as ChemInfo's ``ionizations`` parameter writes it.

    ``<ion polarity>(<moiety>)<operation>``, the operation ``-1`` for a moiety
    removed and empty for one added: ``[M+H]+`` is ``+(H)``, ``[M-H]-`` is
    ``-(H)-1``, ``[M+Br]-`` is ``-(Br)`` and ``[M]+.`` is ``+()``.
    """
    parts = parse_mechanism(mechanism)
    if parts.electron_transfer:
        return f"{parts.polarity}()"
    moiety, _ = to_explicit_isotope_format(parts.moiety)
    return f"{parts.polarity}({moiety}){'' if parts.addition else '-1'}"


def _normalize_formula(formula: str) -> str:
    """Normalize formulas for cross-system comparisons."""
    if formula is None or formula == "":
        return "()"

    custom_formula = to_custom_element_format(formula)
    normalized_formula = normalize_formula_with_isotopes(custom_formula)
    return to_hill_order(parse_composition(normalized_formula))


def _formula_ranges(case: Case) -> str:
    """The case's element ranges: the defaults plus the case's additions."""
    formula_ranges = cheminfo_config.DEFAULT_FORMULA_RANGE
    if case.formula_ranges_addition:
        formula_ranges = f"{formula_ranges} {case.formula_ranges_addition}"
    return formula_ranges


def _cheminfo_request(case: Case) -> dict:
    """The query parameters ChemInfo is (or was) asked for the case."""
    explicit_ranges, _ = to_explicit_isotope_format(_formula_ranges(case))
    return {
        "mass": case.mz,
        "ionizations": _cheminfo_ionization(case.ionization),
        "precision": cheminfo_config.DEFAULT_MZ_PRECISION,
        "ranges": explicit_ranges,
        "allowNeutral": "false",
    }


def _load_recording() -> dict:
    with RECORDING.open(encoding="utf-8") as handle:
        return json.load(handle)


def _recorded_formulas(case: Case, recording: dict) -> set[str]:
    """The formulas the recording holds for the case, normalized.

    Fails the test when the case has no entry, or when its entry answers a
    request other than the one the case makes now.
    """
    entry = recording["cases"].get(case.key)
    if entry is None:
        pytest.fail(
            f"The ChemInfo recording has no entry for case {case.key!r}: "
            f"refresh it ({RECORD_ENV}=1, see the module docstring)."
        )
    request = _cheminfo_request(case)
    if entry["request"] != request:
        pytest.fail(
            f"Case {case.key!r} asks {request}, but the recording answers "
            f"{entry['request']}: refresh it ({RECORD_ENV}=1, see the module "
            "docstring)."
        )
    return {_normalize_formula(mf) for mf in entry["formulas"]}


def _finder_formulas(case: Case) -> set[str]:
    """The composition finder's formulas for the case, normalized."""
    explicit_ranges, _ = to_explicit_isotope_format(_formula_ranges(case))
    config = CompositionSearchConfig(
        ionizations=case.ionization,
        mass_range_ppm=cheminfo_config.DEFAULT_MZ_PRECISION,
        element_count_ranges=explicit_ranges,
        max_result_rows=1000,
    )
    results = find_compositions(case.mz, config)
    return {_normalize_formula(result.get("formula", "")) for result in results}


def _record(cases: list[Case]) -> None:
    """Ask ChemInfo for every case and rewrite the recording.

    The formulas are kept as the service wrote them, in its order; the tests
    normalize them when they read them.
    """
    entries = {}
    with httpx.Client(timeout=REQUEST_TIMEOUT_S) as client:
        for case in cases:
            request = _cheminfo_request(case)
            response = client.get(f"{CHEMINFO_URL}{CHEMINFO_ENDPOINT}", params=request)
            response.raise_for_status()
            rows = response.json().get("result", [])
            entries[case.key] = {
                "request": request,
                "formulas": [row.get("mf") or "" for row in rows],
            }
    recording = {
        "service": CHEMINFO_URL,
        "endpoint": CHEMINFO_ENDPOINT,
        "recorded": datetime.date.today().isoformat(),
        "cases": entries,
    }
    RECORDING.write_text(
        json.dumps(recording, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _recording() -> dict:
    """The recording the cases compare against, refreshed first when asked."""
    if os.environ.get(RECORD_ENV) == "1":
        _record(ALL_CASES)
    return _load_recording()


@pytest.fixture(scope="module")
def recording() -> dict:
    """The recording, read (and refreshed, when asked) once for the module."""
    return _recording()


def _compare(case: Case, recording: dict) -> None:
    """Assert that the finder finds what the recording holds for the case."""
    cheminfo_formulas = _recorded_formulas(case, recording)
    mascope_formulas = _finder_formulas(case)
    expected = _normalize_formula(case.expected_formula)

    assert expected in cheminfo_formulas, (
        f"Expected formula {case.expected_formula!r} is missing from the"
        f" ChemInfo recording for m/z {case.mz} with {case.ionization!r}."
    )
    assert expected in mascope_formulas, (
        f"Expected formula {case.expected_formula!r} is missing from the"
        f" finder's results for m/z {case.mz} with {case.ionization!r}."
    )

    missing_from_mascope = sorted(cheminfo_formulas - mascope_formulas)
    extra_in_mascope = sorted(mascope_formulas - cheminfo_formulas)
    assert mascope_formulas == cheminfo_formulas, (
        f"Formula set mismatch for m/z {case.mz} with {case.ionization!r}. "
        f"Missing in Mascope: {missing_from_mascope}. "
        f"Extra in Mascope: {extra_in_mascope}."
    )


class TestDirectCompositionAssignment:
    """Validate m/z -> formula with '[M]-.' (electron capture) only."""

    @pytest.mark.parametrize("case", DIRECT_CASES, ids=lambda case: case.key)
    def test_composition_set_matches_cheminfo(self, case: Case, recording: dict):
        _compare(case, recording)


class TestIonizationMechanismCompositionAssignment:
    """Validate m/z -> neutral formula with various ionization mechanisms."""

    @pytest.mark.parametrize("case", MECHANISM_CASES, ids=lambda case: case.key)
    def test_composition_set_matches_cheminfo(self, case: Case, recording: dict):
        _compare(case, recording)


def test_every_case_has_its_own_recording_entry():
    """Two cases sharing a key would share one recorded answer."""
    keys = [case.key for case in ALL_CASES]
    assert len(set(keys)) == len(keys)


def test_cases_open_no_network_connection(monkeypatch):
    """Without the refresh asked, comparing every case opens no HTTP client
    and no socket."""
    monkeypatch.delenv(RECORD_ENV, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a ChemInfo case opened a network connection")

    monkeypatch.setattr(httpx.Client, "__init__", refuse)
    monkeypatch.setattr(httpx.AsyncClient, "__init__", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)

    recording = _recording()
    for case in ALL_CASES:
        _recorded_formulas(case, recording)
        _finder_formulas(case)


def _hand_recording(case: Case, request: dict) -> dict:
    """A recording of one entry for the case, built in memory."""
    return {"cases": {case.key: {"request": request, "formulas": ["CH2O2"]}}}


def test_matching_entry_gives_its_formulas():
    """An entry whose request is the case's own is read, not refused."""
    case = DIRECT_CASES[0]
    recording = _hand_recording(case, _cheminfo_request(case))
    assert _recorded_formulas(case, recording) == {_normalize_formula("CH2O2")}


@pytest.mark.parametrize(
    "field", ["mass", "ionizations", "precision", "ranges", "allowNeutral"]
)
def test_entry_answering_another_request_fails(field: str):
    """A case whose request no longer matches its entry in one field fails,
    rather than comparing the finder with an answer to another question."""
    case = DIRECT_CASES[0]
    request = _cheminfo_request(case)
    changed = {**request, field: f"{request[field]}-changed"}
    with pytest.raises(pytest.fail.Exception, match="refresh it"):
        _recorded_formulas(case, _hand_recording(case, changed))


def test_case_without_entry_fails():
    """A case the recording has no entry for fails with a refresh hint."""
    case = DIRECT_CASES[0]
    other = DIRECT_CASES[1]
    recording = _hand_recording(other, _cheminfo_request(other))
    with pytest.raises(pytest.fail.Exception, match="has no entry.*refresh it"):
        _recorded_formulas(case, recording)
