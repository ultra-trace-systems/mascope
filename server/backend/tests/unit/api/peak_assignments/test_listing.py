"""Unit tests for what a reference list calls a row's formula, flattened.

Step 3.4d of the assignment quality plan: the ledgers show beside the formula
the name and list of the identity a row matched, as the inspector's *listed as*
field shows it. A ledger row serves no provenance, so the row carries one
flattened field; the batch ledger reads the same off the registry entry its
consensus names. See ``listing.py``.
"""

import pytest

from mascope_backend.api.new.peak_assignments.batch_peaks import candidate_index
from mascope_backend.api.new.peak_assignments.fold_view import member_row
from mascope_backend.api.new.peak_assignments.ledger_reads import _provenance_scalars
from mascope_backend.api.new.peak_assignments.listing import (
    consensus_listing,
    consensus_target_id,
    reference_listing,
    target_candidate,
    with_target,
)


def _identity(name, source, tags=None):
    """An identity as a run records it (``asdict(KnownIdentity)``)."""
    return {
        "name": name,
        "source": source,
        "license": "CC0-1.0",
        "inchikey": None,
        "source_native_id": name,
        "xrefs": {"tags": tags} if tags is not None else {},
    }


D5 = _identity("decamethylcyclopentasiloxane", "cyclic-siloxanes", ["background"])
PINENE = _identity("alpha-pinene", "monoterpenes")
CAMPHENE = _identity("camphene", "monoterpenes")


# --- reference_listing ----------------------------------------------------------


def test_the_first_identity_names_the_listing():
    assert reference_listing([PINENE, CAMPHENE]) == {
        "name": "alpha-pinene",
        "source": "monoterpenes",
        "inchikey": None,
        "tags": [],
        "total": 2,
    }


def test_the_first_identitys_inchikey_rides_along():
    """So a ledger's verdict form can offer the compound as the structure a
    confirmation names (identification claims, MAS-359)."""
    keyed = {**PINENE, "inchikey": "GRWFGVWFFZKLTI-UHFFFAOYSA-N"}
    assert reference_listing([keyed, CAMPHENE])["inchikey"] == (
        "GRWFGVWFFZKLTI-UHFFFAOYSA-N"
    )


def test_a_tagged_list_carries_its_tag():
    assert reference_listing([D5]) == {
        "name": "decamethylcyclopentasiloxane",
        "source": "cyclic-siloxanes",
        "inchikey": None,
        "tags": ["background"],
        "total": 1,
    }


def test_the_tags_are_every_listing_lists_each_once():
    """As the inspector unions them: a tag is the list's reading, so a second
    list naming the formula brings its own."""
    other = _identity("D5 (NIST)", "contaminants", ["background", "other"])
    assert reference_listing([PINENE, D5, other])["tags"] == ["background", "other"]


@pytest.mark.parametrize(
    "identities", [None, [], "D5", {"name": "D5"}, [None, "D5"]], ids=repr
)
def test_a_row_no_list_names_has_no_listing(identities):
    assert reference_listing(identities) is None


def test_an_unnamed_record_still_names_its_list():
    listing = reference_listing([_identity(None, "mirror")])
    assert listing["name"] is None and listing["source"] == "mirror"


# --- on the sample ledger -------------------------------------------------------


def test_the_ledger_row_carries_the_listing_of_the_identities_it_matched():
    scalars = _provenance_scalars(
        {"evidence": 0.8, "reference_identities": [D5, PINENE]}, None
    )
    assert scalars["reference_listing"] == {
        "name": "decamethylcyclopentasiloxane",
        "source": "cyclic-siloxanes",
        "inchikey": None,
        "tags": ["background"],
        "total": 2,
    }


@pytest.mark.parametrize(
    "provenance",
    [None, {}, {"evidence": 0.8}, {"reference_identities": None}],
    ids=["no provenance", "empty", "a search's row", "a target-library row"],
)
def test_a_row_no_list_names_carries_none(provenance):
    assert _provenance_scalars(provenance, None)["reference_listing"] is None


# --- on the batch registry --------------------------------------------------------


LISTED = reference_listing([D5])


def test_a_new_entry_records_the_listing_its_member_brought():
    registry = []
    index = candidate_index(
        registry, "C10H30O5Si5", "C9H27O5Si5+", "m-ch3", "database", listing=LISTED
    )
    assert registry[index]["listing"] == LISTED


def test_an_entry_the_search_brought_gains_the_listing_a_list_match_brings():
    """The search's member reached the identity first; a later member matched it
    from a list, which says the list holds it. The entry is replaced, not
    written into, so a registry copied out of a loaded row leaves the row's own
    value alone and compares unequal to it - which is how the fold knows to
    write it back."""
    stored = [
        {
            "formula": "C10H30O5Si5",
            "ion_formula": "C9H27O5Si5+",
            "ionization_mechanism_id": "m-ch3",
            "source": "untargeted",
        }
    ]
    registry = list(stored)
    index = candidate_index(
        registry, "C10H30O5Si5", "C9H27O5Si5+", "m-ch3", "database", listing=LISTED
    )
    assert index == 0
    assert registry[0]["listing"] == LISTED
    # The source stays the first member's.
    assert registry[0]["source"] == "untargeted"
    assert "listing" not in stored[0]
    assert registry != stored


def test_an_entry_keeps_the_listing_it_has():
    first = reference_listing([PINENE])
    registry = [
        {
            "formula": "C10H16",
            "ion_formula": "C10H17+",
            "ionization_mechanism_id": "m-h",
            "listing": first,
        }
    ]
    candidate_index(registry, "C10H16", "C10H17+", "m-h", listing=LISTED)
    assert registry[0]["listing"] == first


def test_a_member_with_no_listing_leaves_the_registry_as_it_was():
    stored = [
        {
            "formula": "C10H16",
            "ion_formula": "C10H17+",
            "ionization_mechanism_id": "m-h",
        }
    ]
    registry = list(stored)
    candidate_index(registry, "C10H16", "C10H17+", "m-h", "untargeted")
    assert registry == stored


# --- the listing a consensus shows -------------------------------------------------


def _entry(formula, ion, mechanism, listing=None):
    entry = {
        "formula": formula,
        "ion_formula": ion,
        "ionization_mechanism_id": mechanism,
    }
    if listing is not None:
        entry["listing"] = listing
    return entry


def test_the_consensus_shows_its_own_entrys_listing():
    other = reference_listing([_identity("D5 (NIST)", "contaminants")])
    registry = [
        _entry("C10H30O5Si5", "C10H31O5Si5+", "m-h", other),
        _entry("C10H30O5Si5", "C9H27O5Si5+", "m-ch3", LISTED),
    ]
    assert consensus_listing(registry, "C10H30O5Si5", "C9H27O5Si5+", "m-ch3") == LISTED


def test_a_list_names_the_formula_whichever_channel_matched_it():
    """The consensus reads the methyl-loss ion; the one member that matched the
    compound from the list did so through proton transfer. The list holds the
    formula all the same."""
    registry = [
        _entry("C10H30O5Si5", "C9H27O5Si5+", "m-ch3"),
        _entry("C10H30O5Si5", "C10H31O5Si5+", "m-h", LISTED),
    ]
    assert consensus_listing(registry, "C10H30O5Si5", "C9H27O5Si5+", "m-ch3") == LISTED


def test_another_formulas_listing_is_not_the_consensus_one():
    registry = [_entry("C10H16", "C10H17+", "m-h", reference_listing([PINENE]))]
    assert consensus_listing(registry, "C9H14O", "C9H15O+", "m-h") is None


@pytest.mark.parametrize("candidates", [None, [], "x", [None, 3]], ids=repr)
def test_a_registry_with_nothing_to_read_names_no_listing(candidates):
    assert consensus_listing(candidates, "C10H16") is None


def test_an_unassigned_consensus_names_no_listing():
    registry = [_entry("C10H16", "C10H17+", "m-h", LISTED)]
    assert consensus_listing(registry, None) is None


# --- on a row derived from the batch ledger ---------------------------------------


class _Member:
    batch_peak_id = "bp-1"
    sample_item_id = "si-1"
    sample_peak_id = "p1"
    mz_delta_ppm = 0.0
    intensity = 100.0
    tier = 0
    role = 1
    fit_score = 0.9
    candidate = 0
    owner_batch_peak_id = None
    p_correct = None


class _Anchor:
    mz = 371.1012
    candidates = [_entry("C10H30O5Si5", "C10H31O5Si5+", "m-h", LISTED)]
    consensus_formula = "C10H30O5Si5"
    ionization_mechanism_id = "m-h"
    engine_tier = None
    engine_level = None


def test_a_derived_row_carries_its_entrys_listing():
    assert member_row(_Member(), _Anchor())["reference_listing"] == LISTED


def test_a_derived_row_whose_entry_names_no_list_carries_none():
    anchor = _Anchor()
    anchor.candidates = [_entry("C10H16", "C10H17+", "m-h")]
    assert member_row(_Member(), anchor)["reference_listing"] is None


# --- the target's declaration beside the listing (identification claims 4.2) -------

GLUCOSE = "WQZGKKKJIJFFOK-GASJEMHNSA-N"


def test_a_target_whose_key_a_list_carries_is_listed():
    assert target_candidate("glucose", GLUCOSE, {GLUCOSE}) == {
        "label": "target",
        "name": "glucose",
        "inchikey": GLUCOSE,
        "listed": True,
    }


def test_a_target_whose_key_no_list_carries_is_unlisted():
    assert target_candidate("glucose", GLUCOSE, set())["listed"] is False


@pytest.mark.parametrize("inchikey", [None, ""], ids=repr)
def test_a_target_with_no_structure_is_neither(inchikey):
    """Nothing to look up, so nothing is said of the lists."""
    candidate = target_candidate("glucose", inchikey, {GLUCOSE})
    assert (candidate["name"], candidate["inchikey"], candidate["listed"]) == (
        "glucose",
        None,
        None,
    )


@pytest.mark.parametrize("name", [None, ""], ids=repr)
@pytest.mark.parametrize("inchikey", [None, ""], ids=repr)
def test_a_target_that_declares_neither_name_nor_key_is_no_candidate(name, inchikey):
    assert target_candidate(name, inchikey, {GLUCOSE}) is None


def test_a_target_with_a_key_and_no_name_is_a_candidate():
    assert target_candidate("", GLUCOSE, {GLUCOSE})["inchikey"] == GLUCOSE


def test_a_target_nobody_asked_the_lists_about_says_nothing_of_them():
    assert target_candidate(None, GLUCOSE)["listed"] is None


def test_the_target_rides_beside_a_listing():
    target = target_candidate("glucose", GLUCOSE, {GLUCOSE})
    assert with_target(LISTED, target) == {**LISTED, "target": target}
    assert "target" not in LISTED


def test_a_target_no_list_names_still_has_a_listing():
    target = target_candidate("glucose", None)
    assert with_target(None, target) == {
        "name": None,
        "source": None,
        "inchikey": None,
        "tags": [],
        "total": 0,
        "target": target,
    }


@pytest.mark.parametrize("listing", [None, LISTED], ids=["none", "listed"])
def test_a_row_with_no_target_reads_as_it_did(listing):
    assert with_target(listing, None) is listing


def test_a_new_entry_records_the_target_its_member_was_matched_to():
    registry = []
    index = candidate_index(
        registry, "C6H12O6", "C6H13O6+", "m-h", "database", target_compound_id="tc-1"
    )
    assert registry[index]["target_compound_id"] == "tc-1"


def test_an_entry_gains_the_target_a_later_member_brings_and_keeps_it():
    stored = [_entry("C6H12O6", "C6H13O6+", "m-h", LISTED)]
    registry = list(stored)
    candidate_index(registry, "C6H12O6", "C6H13O6+", "m-h", target_compound_id="tc-1")
    assert registry[0] == {**stored[0], "target_compound_id": "tc-1"}
    assert "target_compound_id" not in stored[0]
    candidate_index(registry, "C6H12O6", "C6H13O6+", "m-h", target_compound_id="tc-2")
    assert registry[0]["target_compound_id"] == "tc-1"


def _targeted(formula, ion, mechanism, target=None):
    entry = _entry(formula, ion, mechanism)
    if target is not None:
        entry["target_compound_id"] = target
    return entry


def test_the_consensus_names_the_target_its_members_agree_on():
    registry = [
        _targeted("C6H12O6", "C6H13O6+", "m-h", "tc-1"),
        _targeted("C6H12O6", "C6H12O6NO3-", "m-no3"),
    ]
    # Each member names its own; one that names none does not dissent.
    members = [(0, "tc-1", False), (1, "tc-1", False), (1, None, False)]
    assert consensus_target_id(registry, "C6H12O6", members) == "tc-1"


def test_isomers_matched_by_two_members_leave_the_consensus_naming_none():
    """MAS-992: glucose and fructose through one ion share the entry, which
    keeps the first; the members keep their own, and disagree."""
    registry = [_targeted("C6H12O6", "C6H13O6+", "m-h", "tc-glucose")]
    members = [(0, "tc-glucose", False), (0, "tc-fructose", False)]
    assert consensus_target_id(registry, "C6H12O6", members) is None


def test_a_member_naming_no_target_of_its_own_names_its_entrys():
    """A member folded before members kept a target answers off its entry, as
    every member did before: alone it names the entry's compound, and beside a
    member that matched the isomer it disagrees."""
    registry = [
        _targeted("C6H12O6", "C6H12O6NO3-", "m-no3"),
        _targeted("C6H12O6", "C6H13O6+", "m-h", "tc-glucose"),
    ]
    assert consensus_target_id(registry, "C6H12O6", [(1, None, False)]) == "tc-glucose"
    # Through another channel of the formula: a target compound is a neutral.
    assert (
        consensus_target_id(registry, "C6H12O6", [(0, None, False), (1, None, False)])
        == "tc-glucose"
    )
    assert (
        consensus_target_id(registry, "C6H12O6", [(1, None, False), (0, "tc-x", False)])
        is None
    )
    # No member names one, and neither does its entry.
    assert (
        consensus_target_id(registry, "C6H12O6", [(0, None, False), (0, "", False)])
        is None
    )


def test_a_member_the_fold_read_names_its_own_target_or_none():
    """MAS-1218: a member the fold wrote reads its own target, None included.
    Sample A brought glucose to the entry, then folded again with no target;
    sample B matched fructose through the same ion. The entry still keeps
    glucose, but no member names it any more: the consensus names fructose."""
    registry = [_targeted("C6H12O6", "C6H13O6+", "m-h", "tc-glucose")]
    a_refolded, b = (0, None, True), (0, "tc-fructose", True)
    assert consensus_target_id(registry, "C6H12O6", [a_refolded, b]) == "tc-fructose"
    # Alone, A names none, not the entry's glucose.
    assert consensus_target_id(registry, "C6H12O6", [a_refolded]) is None
    # A member the fold did not read (folded before the flag, or re-pointed)
    # still answers off its entry, and so disagrees with B as before.
    assert consensus_target_id(registry, "C6H12O6", [(0, None, False), b]) is None


def test_a_member_of_another_formula_is_not_the_consensuss():
    registry = [
        _targeted("C6H12O6", "C6H13O6+", "m-h", "tc-1"),
        _targeted("C7H14O6", "C7H15O6+", "m-h"),
    ]
    assert (
        consensus_target_id(registry, "C7H14O6", [(0, "tc-1", False), (1, None, False)])
        is None
    )
    assert consensus_target_id(
        registry, "C6H12O6", [(1, "tc-2", False), (0, "tc-1", False)]
    ) == ("tc-1")
    # An index the registry does not hold, or none, reads no entry.
    assert (
        consensus_target_id(
            registry, "C6H12O6", [(5, "tc-2", False), (None, "tc-3", False)]
        )
        is None
    )
    assert consensus_target_id(registry, None, [(0, "tc-1", False)]) is None
    assert consensus_target_id(None, "C6H12O6", [(0, "tc-1", False)]) is None
