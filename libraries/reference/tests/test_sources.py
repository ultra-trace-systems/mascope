"""Source registry tests."""

import pytest

from mascope_reference.adapters.comptox_list import COMPTOX_LISTS
from mascope_reference.schema import UNIVERSE_KIND
from mascope_reference.scope import MIRROR_WINDOW, UNBOUNDED
from mascope_reference.sources import (
    available_sources,
    get_adapter,
    is_universe_only,
)
from mascope_reference.universe_roles import UniverseRoles


#: The sources only peaky carries that Mascope loads (MAS-1714): MCM v3.3.1
#: waits on its terms.
_UNIVERSE_ONLY = {
    "comptox-pestactives",
    "comptox-orgaphospest",
    "comptox-wikiinsecticides",
    "comptox-pyrethroids",
    "comptox-epahaps",
    "comptox-natadb",
    "comptox-mmdbambair",
    "comptox-trirelease",
    "comptox-tirecrumb",
    "comptox-article95",
    "comptox-anitmicrob2",
    "comptox-ubabiocides",
    "comptox-frfulllist",
    "comptox-flameretard",
    "comptox-pahlist",
    "comptox-motorfuels",
    "comptox-thsmoke",
    "comptox-mmdbindoorair",
    "comptox-s13-eucosmetics",
    "comptox-epapestinertfrag",
    "comptox-fragrancebb",
    "comptox-wikisolvents",
    "comptox-c10chloroparaff",
    "comptox-parisiii",
    "comptox-pfasstructv6",
    "comptox-epahfr",
    "comptox-prodwater",
    "comptox-naphtha",
    "cpdat",
    "peaky-registry",
    "monoterpene-hom-kang2024",
}


def test_registry_lists_expected_sources():
    assert set(available_sources()) == {
        "pubchem",
        "comptox",
        "chebi",
        "hmdb",
        "lipidmaps",
        "coconut",
        "norman",
        "custom",
        "peaklist",
        *_UNIVERSE_ONLY,
    }
    assert len(COMPTOX_LISTS) == 28


def test_the_sources_only_peaky_carries_load_universe_only_with_peakys_roles():
    roles = UniverseRoles.load()
    assert {name for name in available_sources() if is_universe_only(name)} == (
        _UNIVERSE_ONLY
    )
    peaky_ids = {name: roles.sources[name]["peaky"] for name in _UNIVERSE_ONLY}
    for name in _UNIVERSE_ONLY:
        adapter = get_adapter(name)
        assert (adapter.name, adapter.kind) == (name, UNIVERSE_KIND)
        # Each is declared by its own name, required, and its terms recorded.
        role = roles.of(name)
        assert role.declared and role.required, name
        entry = roles.sources[name]
        assert entry["licence"] and entry["licence_evidence"], name
        # The records carry the licence the roles record.
        assert adapter.license == entry["licence"], name
    # A CompTox list loads by its dashboard name, as peaky's id names it.
    assert peaky_ids["comptox-s13-eucosmetics"] == "s13_eucosmetics"
    assert get_adapter("comptox-s13-eucosmetics").list_name == "S13_EUCOSMETICS"
    assert {
        get_adapter(name).list_name for name in _UNIVERSE_ONLY if "comptox-" in name
    } == (set(COMPTOX_LISTS))
    # Every required source has an adapter or ships with Mascope, but MCM,
    # whose terms wait on a decision.
    assert "mcm331" in roles.required()
    assert "mcm331" not in available_sources()
    assert not is_universe_only("comptox")


def test_get_adapter_returns_named_adapter():
    adapter = get_adapter("pubchem")
    assert adapter.name == "pubchem"
    assert adapter.license == "public-domain"


def test_unknown_source_raises_with_choices():
    with pytest.raises(KeyError) as excinfo:
        get_adapter("nope")
    assert "Available" in str(excinfo.value)


#: The registered sources a person authors rather than downloads, and the
#: lists that load universe-only, whose every formula the universe covers.
_LISTS = {"custom", "peaklist", *_UNIVERSE_ONLY}


@pytest.mark.parametrize("name", available_sources())
def test_a_database_loads_at_the_mirror_window_and_a_list_unbounded(name):
    # A cited or hand-authored list is its own bound; a database mirror holds
    # formulas no sample carries, so it loads at the window every source was
    # matched inside before a source carried its own.
    expected = UNBOUNDED if name in _LISTS else MIRROR_WINDOW
    assert get_adapter(name).known_window == expected
