"""Tests for the name universe (MAS-1706): the compounds known for a neutral
formula across the reference sources, by role, uncapped.

The verdicts are read through the database where what is under test is what
the read takes in (the cap, a source's window, a source not loaded), and off
records built here where it is the counting alone.
"""

import tomllib
from datetime import datetime, timezone

import pytest

from mascope_reference.scope import MIRROR_WINDOW, UNBOUNDED
from mascope_reference.seed import catalogue
from mascope_reference.universe import (
    LABELLED,
    LoadedSource,
    Member,
    NameUniverse,
    normalised_name,
    split_names,
)
from mascope_reference.universe_roles import (
    COUNT,
    LIFT,
    NAMES,
    NONE,
    RECORD,
    RolesError,
    UniverseRoles,
    canonical_toml,
)


# --- roles ----------------------------------------------------------------------

#: A list Mascope ships, as the committed file declares one.
_LIST = {
    "role": LIFT,
    "redistribute": "names",
    "licence": "CC-BY-4.0",
    "licence_evidence": "the list file",
}

#: A universe of four sources, every one of them required but the names.
ROLES = {
    "rule": {"preferred_names": "comptox"},
    "family": {"norman-": {"role": COUNT}},
    "source": {
        "comptox": {"role": NAMES},
        "atmospheric-organics": dict(_LIST),
        "contaminants-keller2008": dict(_LIST),
        "norman": {"role": COUNT},
        "monoterpene-hom-kang2021": {
            "role": RECORD,
            "r2_extra": True,
            "scope": "formula_only",
        },
    },
}


def _roles(drop=(), rule=None, **sources) -> UniverseRoles:
    """:data:`ROLES`, with ``sources`` over its own, ``drop`` left out and
    ``rule`` over its rule."""
    source = {**ROLES["source"], **sources}
    return UniverseRoles(
        {
            "rule": {**ROLES["rule"], **(rule or {})},
            "family": ROLES["family"],
            "source": {k: v for k, v in source.items() if k not in drop},
        }
    )


def _universe(roles=None, loaded=None, **kw) -> NameUniverse:
    roles = roles or _roles()
    names = loaded if loaded is not None else list(roles.sources)
    windows = {"norman": MIRROR_WINDOW, "comptox": MIRROR_WINDOW}
    return NameUniverse(
        roles,
        {
            name: LoadedSource(name, "v1", i, windows.get(name, UNBOUNDED))
            for i, name in enumerate(names, start=1)
        },
        **kw,
    )


def test_each_shipped_list_takes_the_role_decision_mas1711_gives_it():
    roles = UniverseRoles.load()
    expected = {
        "contaminants-keller2008": LIFT,
        "atmospheric-organics": LIFT,
        "perfluorocarboxylic-acids": LIFT,
        "cyclic-siloxanes": LIFT,
        "atmospheric-inorganics": LIFT,
        "caprolactam": LIFT,
        "linear-siloxanes": LIFT,
        "nitroaromatics": LIFT,
        "organophosphate-esters": LIFT,
        "organophosphorus-insecticides": LIFT,
        "reactive-iodine": LIFT,
        "isoprene-oxidation-wennberg2018": COUNT,
        "monoterpene-hom-kang2021": RECORD,
        "monoterpene-ro2-kang2021": RECORD,
    }
    shipped = {peak_list.id for peak_list in catalogue()}
    # Every list Mascope ships is named, so none falls to the default.
    assert shipped == set(expected)
    assert {name: roles.of(name).role for name in shipped} == expected
    assert all(roles.of(name).declared for name in shipped)
    wennberg = roles.of("isoprene-oxidation-wennberg2018")
    assert wennberg.scope == "formula_level"
    for kang in ("monoterpene-hom-kang2021", "monoterpene-ro2-kang2021"):
        assert (roles.of(kang).r2_extra, roles.of(kang).scope) == (True, "formula_only")


def test_the_databases_name_norman_counts_and_a_custom_import_does_nothing():
    roles = UniverseRoles.load()
    for name in ("comptox", "pubchem", "chebi", "hmdb", "lipidmaps", "coconut"):
        assert roles.of(name).role == NAMES
        assert not roles.of(name).required
    assert roles.of("norman").role == COUNT
    assert (roles.of("norman-s28").role, roles.of("norman-s98").role) == (LIFT, LIFT)
    assert roles.of("norman-s22").role == COUNT
    # A NORMAN single list the file does not name counts, as SusDat.
    assert (roles.of("norman-pfas").role, roles.of("norman-pfas").declared) == (
        COUNT,
        False,
    )
    assert roles.of("my-inhouse-list").role == NONE
    assert roles.rule["preferred_names"] == "comptox"


def test_the_sources_only_peaky_carries_are_required_with_peakys_roles():
    roles = UniverseRoles.load()
    peaky_only = {
        name: entry
        for name, entry in roles.sources.items()
        if name.startswith("comptox-")
        or name in {"cpdat", "mcm331", "peaky-registry", "monoterpene-hom-kang2024"}
    }
    assert len(peaky_only) == 32
    assert all(roles.of(name).required for name in peaky_only)
    assert roles.of("monoterpene-hom-kang2024").role == RECORD
    assert roles.of("mcm331").r2_extra
    assert roles.of("peaky-registry").role == LIFT
    # Their terms are read (MAS-1714): each one's licence and where it was
    # read, but MCM's, whose terms forbid this use without permission.
    unread = [name for name, entry in peaky_only.items() if not entry.get("licence")]
    assert unread == ["mcm331"]
    assert all(
        entry.get("licence_evidence")
        for entry in peaky_only.values()
        if entry.get("licence")
    )
    # Peaky's registry names a compound by its label where DSSTox has none.
    assert roles.of("peaky-registry").redistribute == "names"
    assert all(
        roles.of(name).redistribute == "omit"
        for name in peaky_only
        if name != "peaky-registry"
    )
    # Fifty in all: everything but the six names sources.
    assert len(roles.required()) == len(roles.sources) - 6


def test_a_source_shown_by_name_needs_its_licence_recorded():
    with pytest.raises(RolesError, match="licence"):
        _roles(**{"a-list": {"role": LIFT, "redistribute": "names"}})
    with pytest.raises(RolesError, match="licence"):
        _roles(**{"a-list": {"role": LIFT, "redistribute": "names", "licence": "CC0"}})


@pytest.mark.parametrize(
    "source, rule, refused",
    [
        ({"role": "lifts"}, {}, "role 'lifts'"),
        ({"role": LIFT, "assign": "may"}, {}, "unknown keys assign"),
        ({"role": LIFT, "scope": "named"}, {}, "scope 'named'"),
        ({"role": LIFT, "redistribute": "counts"}, {}, "redistribute 'counts'"),
        ({"role": LIFT}, {"gap_policy": "ignore"}, "gap_policy 'ignore'"),
        ({"role": LIFT}, {"default_role": "maybe"}, "default_role 'maybe'"),
        ({"role": LIFT}, {"lift_scopes": ["named"]}, "scope 'named'"),
        ({"role": LIFT}, {"lifts": True}, "rule: unknown keys lifts"),
    ],
)
def test_roles_outside_their_sets_are_refused(source, rule, refused):
    with pytest.raises(RolesError, match=refused):
        _roles(rule=rule, **{"a-list": source})


def test_the_canonical_text_and_its_digest_hold_still():
    # A run records the digest: a change to the canonical form would make
    # every later run's differ from every earlier one's for the same roles.
    roles = UniverseRoles(
        {
            "family": {"norman-": {"role": COUNT}},
            "source": {"a-list": {"role": LIFT, "r2_extra": True}},
        }
    )
    assert roles.sha256 == (
        "bcdff22b11d53856d709e5b2750463a3eac833cf0abe105039e4144d004ce0cc"
    )
    assert roles.toml.endswith('[source."a-list"]\nr2_extra = true\nrole = "lift"\n')
    reread = UniverseRoles(tomllib.loads(roles.toml))
    assert (reread.toml, reread.sha256) == (roles.toml, roles.sha256)


def test_the_digest_reads_the_roles_not_the_files_comments():
    roles = _roles()
    again = UniverseRoles(
        {
            "source": dict(reversed(list(ROLES["source"].items()))),
            "family": ROLES["family"],
            "rule": ROLES["rule"],
        }
    )
    assert (
        canonical_toml(
            {"rule": roles.rule, "family": roles.families, "source": roles.sources}
        )
        == roles.toml
    )
    assert again.sha256 == roles.sha256
    assert _roles(norman={"role": LIFT}).sha256 != roles.sha256
    override = UniverseRoles.load({"source": {"norman": {"role": LIFT}}})
    assert override.of("norman").role == LIFT
    assert override.how == "override"
    assert override.sha256 != UniverseRoles.load().sha256


# --- the verdict ------------------------------------------------------------------


def test_one_compound_named_by_a_lifting_list_lifts():
    verdict = _universe().verdict(
        "C10H16O3", [Member("atmospheric-organics", "1", "Pinonic acid")]
    )
    assert (verdict.evaluable, verdict.n, verdict.lift) == (True, 1, True)
    assert (verdict.name, verdict.name_from) == ("Pinonic acid", "atmospheric-organics")
    assert verdict.lift_sources == ("atmospheric-organics",)
    record = verdict.record()
    assert record["detail"].startswith("one compound known for the formula: Pinonic")
    assert record["compounds"] == [
        {
            "key": "name:pinonicacid",
            "name": "Pinonic acid",
            "name_from": "atmospheric-organics",
            "sources": ["atmospheric-organics"],
        }
    ]


def test_a_verdict_lists_forty_compounds_and_counts_them_all():
    isomers = [
        Member(
            "norman",
            f"N{i}",
            f"isomer {i}",
            f"{'A' * 12}{chr(65 + i // 26)}{chr(65 + i % 26)}-UHFFFAOYSA-N",
        )
        for i in range(45)
    ]
    record = _universe().verdict("C10H16O3", isomers).record()
    assert (record["n"], record["compounds_total"]) == (45, 45)
    assert len(record["compounds"]) == 40


def test_a_second_compound_in_a_counting_database_counts_two_and_lifts_none():
    verdict = _universe().verdict(
        "C10H16O3",
        [
            Member("atmospheric-organics", "1", "Pinonic acid"),
            Member(
                "norman", "NS1", "Caronaldehyde acid", "AAAAAAAAAAAAAA-UHFFFAOYSA-N"
            ),
        ],
    )
    assert (verdict.n, verdict.lift, verdict.name) == (2, False, "")
    assert verdict.lists == ("atmospheric-organics", "norman")
    assert verdict.detail() == "2 compounds known for the formula"


def test_one_compound_in_two_lists_is_one_compound():
    # Joined by its name, as peaky joins a keyless entry; the database's
    # record of the same compound joins through the preferred name its key
    # finds.
    verdict = _universe().verdict(
        "CH2O2",
        [
            Member("atmospheric-organics", "1", "Formic acid"),
            Member("contaminants-keller2008", "7", "Formic acid"),
            Member("norman", "NS9", "methanoic acid", "BDAGIHXWWSANSR-UHFFFAOYSA-N"),
        ],
        [Member("comptox", "DTXSID1", "Formic acid", "BDAGIHXWWSANSR-UHFFFAOYSA-N")],
    )
    assert (verdict.n, verdict.lift) == (1, True)
    # The preferred name outranks a list's own text.
    assert (verdict.name, verdict.name_from) == ("Formic acid", "comptox")
    assert verdict.lift_sources == ("atmospheric-organics", "contaminants-keller2008")
    (compound,) = verdict.compounds
    assert compound.key == "inchikey:BDAGIHXWWSANSR"


def test_a_compound_only_counting_sources_name_does_not_lift():
    verdict = _universe().verdict(
        "C6H6O2",
        [Member("norman", "NS1", "Catechol", "YCIMNLLNPGFGHC-UHFFFAOYSA-N")],
        [Member("comptox", "DTXSID2", "Catechol", "YCIMNLLNPGFGHC-UHFFFAOYSA-N")],
    )
    assert (verdict.n, verdict.lift) == (1, False)
    assert verdict.detail() == (
        "one compound known for the formula, named only by counting sources: "
        "Catechol (norman)"
    )


def test_a_lifting_list_whose_text_may_not_be_shown_does_not_lift():
    roles = _roles(**{"norman-s28": {"role": LIFT}})
    verdict = _universe(roles).verdict(
        "C8H8O3", [Member("norman-s28", "S1", "Methylparaben")]
    )
    assert (verdict.n, verdict.lift) == (1, False)
    assert verdict.detail().endswith("with no name a lifting source may show")


def test_a_name_comes_only_from_a_record_the_licence_gate_admits():
    members = [Member("atmospheric-organics", "1", "Pinonic acid", license="CC-BY-4.0")]
    assert _universe(licenses=["CC-BY-4.0"]).verdict("C10H16O3", members).lift
    gated = _universe(licenses=["public-domain"]).verdict("C10H16O3", members)
    # Still known, and still one compound: the gate only withholds the name.
    assert (gated.n, gated.lift, gated.compounds[0].name) == (1, False, "")


def test_a_preferred_name_the_licence_gate_declines_gives_way_to_the_lists():
    key = "JXIFBCQTAWWCQF-UHFFFAOYSA-N"
    members = [
        Member("atmospheric-organics", "1", "Pinic acid", key, license="CC-BY-4.0")
    ]
    preferred = [
        Member(
            "comptox",
            "DTXSID5",
            "3-Carboxy-2,2-dimethylcyclobutaneacetic acid",
            key,
            license="public-domain",
        )
    ]
    admitted = _universe().verdict("C9H14O4", members, preferred)
    assert (admitted.lift, admitted.name_from) == (True, "comptox")
    assert admitted.name == "3-Carboxy-2,2-dimethylcyclobutaneacetic acid"
    # A gate that admits the list's licence alone still lifts, by its name.
    gated = _universe(licenses=["CC-BY-4.0"]).verdict("C9H14O4", members, preferred)
    assert (gated.lift, gated.name, gated.name_from) == (
        True,
        "Pinic acid",
        "atmospheric-organics",
    )
    assert gated.compounds[0].key == "inchikey:JXIFBCQTAWWCQF"


def test_a_formula_only_a_kang_2021_list_holds_counts_the_r2_extra_and_no_lift():
    verdict = _universe().verdict(
        "C10H16O7", [Member("monoterpene-hom-kang2021", "C10H16O7")]
    )
    assert (verdict.evaluable, verdict.n, verdict.n_counted) == (True, 1, 0)
    assert verdict.r2_from == ("monoterpene-hom-kang2021",)
    assert (verdict.lift, verdict.compounds) == (False, ())
    assert verdict.lists == ("monoterpene-hom-kang2021",)
    assert "by R2 on monoterpene-hom-kang2021" in verdict.detail()


def test_r2_keeps_a_lists_compound_from_lifting_unless_the_r2_source_holds_it():
    kang = Member("monoterpene-hom-kang2021", "C9H14O4")
    pinic = Member(
        "atmospheric-organics", "1", "Pinic acid", "JXIFBCQTAWWCQF-UHFFFAOYSA-N"
    )
    held = _universe().verdict("C9H14O4", [pinic, kang])
    assert (held.n, held.n_counted, held.lift) == (2, 1, False)
    # An R2 source that holds the one counted compound adds none.
    roles = _roles(mcm331={"role": COUNT, "r2_extra": True})
    mcm = Member("mcm331", "PINIC", None, "JXIFBCQTAWWCQF-UHFFFAOYSA-N")
    alone = _universe(roles).verdict("C9H14O4", [pinic, mcm])
    assert (alone.n, alone.r2_from, alone.lift) == (1, (), True)


def test_a_required_source_not_loaded_leaves_every_formula_unevaluated():
    loaded = ["comptox", "atmospheric-organics", "contaminants-keller2008", "norman"]
    universe = _universe(loaded=loaded)
    assert (universe.complete, universe.absent) == (
        False,
        ("monoterpene-hom-kang2021",),
    )
    for formula, members in (
        ("C10H16O3", [Member("atmospheric-organics", "1", "Pinonic acid")]),
        ("C6H6O2", []),
    ):
        verdict = universe.verdict(formula, members)
        assert (verdict.evaluable, verdict.n, verdict.lift) == (False, None, False)
        assert verdict.not_evaluated == (
            "the reference data lacks monoterpene-hom-kang2021"
        )
    # The compounds are listed all the same.
    assert verdict.record()["detail"].startswith("not evaluated: the reference data")
    assert universe.verdict("C10H16O3", members[:0]).compounds == ()


def test_a_counting_source_that_did_not_cover_the_formula_is_named():
    universe = _universe()
    # Silicon is past the mirror window SusDat loads at.
    verdict = universe.verdict(
        "C10H30O5Si5", [Member("atmospheric-organics", "1", "D5")]
    )
    assert (verdict.evaluable, verdict.coverage_gap) == (False, ("norman",))
    assert verdict.not_evaluated == "norman did not cover the formula"
    assert [c.name for c in verdict.compounds] == ["D5"]
    tagged = _roles(rule={"gap_policy": "tag"})
    verdict = _universe(tagged).verdict(
        "C10H30O5Si5", [Member("atmospheric-organics", "1", "D5")]
    )
    assert (verdict.evaluable, verdict.lift, verdict.coverage_gap) == (
        True,
        True,
        ("norman",),
    )


def test_a_record_with_a_dtxsid_or_a_name_takes_the_dsstox_key():
    dsstox = [Member("comptox", "DTXSID9", "Catechol", "YCIMNLLNPGFGHC-UHFFFAOYSA-N")]
    verdict = _universe().verdict(
        "C6H6O2",
        [
            # Its DTXSID alone finds the DSSTox record, and so its key.
            Member("norman", "NS1", "1,2-benzenediol", dtxsid="DTXSID9"),
            # Its name is the DSSTox preferred name.
            Member("atmospheric-organics", "1", "catechol"),
        ],
        dsstox,
    )
    assert (verdict.n, verdict.lift, verdict.name) == (1, True, "Catechol")
    assert verdict.compounds[0].key == "inchikey:YCIMNLLNPGFGHC"


def test_a_name_two_dsstox_records_share_finds_no_key():
    dsstox = [
        Member("comptox", "DTXSID1", "Hydroxy acid", "AAAAAAAAAAAAAA-UHFFFAOYSA-N"),
        Member("comptox", "DTXSID2", "Hydroxy acid", "BBBBBBBBBBBBBB-UHFFFAOYSA-N"),
    ]
    verdict = _universe().verdict(
        "C5H8O3", [Member("atmospheric-organics", "1", "Hydroxy acid")], dsstox
    )
    assert verdict.compounds[0].key == "name:hydroxyacid"
    # So the list's own text names it.
    assert (verdict.lift, verdict.name_from) == (True, "atmospheric-organics")


def test_two_skeletons_are_two_compounds_whatever_their_names():
    verdict = _universe().verdict(
        "C10H16O3",
        [
            Member("norman", "N1", "Pinonic acid", "AAAAAAAAAAAAAA-UHFFFAOYSA-N"),
            Member("norman", "N2", "Pinonic acid", "BBBBBBBBBBBBBB-UHFFFAOYSA-N"),
            # A keyless record joins the first it shares a name with, and
            # never both: no compound holds two skeletons (peaky's grouping).
            Member("atmospheric-organics", "1", "Pinonic acid"),
        ],
    )
    assert verdict.n == 2
    assert [(c.key, c.sources) for c in verdict.compounds] == [
        ("inchikey:AAAAAAAAAAAAAA", ("atmospheric-organics", "norman")),
        ("inchikey:BBBBBBBBBBBBBB", ("norman",)),
    ]
    # A stereoisomer shares its skeleton: one compound.
    same = _universe().verdict(
        "C10H16O3",
        [
            Member("norman", "N1", "a", "AAAAAAAAAAAAAA-UHFFFAOYSA-N"),
            Member("norman", "N2", "b", "AAAAAAAAAAAAAA-RKDXNWHRSA-N"),
            Member("norman", "N3", "c", "not-a-key"),
        ],
    )
    assert [c.key for c in same.compounds] == ["inchikey:AAAAAAAAAAAAAA", "name:c"]


def test_a_record_with_neither_name_nor_key_is_its_sources_own_compound():
    verdict = _universe().verdict(
        "C10H16O3", [Member("norman", "N1"), Member("norman", "N2")]
    )
    assert [c.key for c in verdict.compounds] == ["norman:N1", "norman:N2"]
    assert verdict.n == 2


def test_a_lift_needs_a_lift_scope_and_a_count_at_formula_level_counts():
    roles = _roles(
        **{
            "wennberg": {"role": COUNT, "scope": "formula_level"},
            "atmospheric-organics": {**_LIST, "scope": "formula_level"},
        }
    )
    counted = _universe(roles).verdict(
        "C5H8O", [Member("wennberg", "1", "Methyl vinyl ketone")]
    )
    assert (counted.n, counted.lift) == (1, False)
    held = _universe(roles).verdict(
        "C10H16O3", [Member("atmospheric-organics", "1", "Pinonic acid")]
    )
    assert (held.n, held.lift) == (1, False)
    assert held.detail().endswith("with no name a lifting source may show")


def test_show_source_names_lets_any_lifting_source_name_it():
    roles = _roles(rule={"show_source_names": True}, **{"norman-s28": {"role": LIFT}})
    verdict = _universe(roles).verdict(
        "C8H8O3", [Member("norman-s28", "S1", "Methylparaben")]
    )
    assert (verdict.lift, verdict.name, verdict.name_from) == (
        True,
        "Methylparaben",
        "norman-s28",
    )


def test_the_reference_version_names_each_load():
    one = _universe()
    assert one.reference_version() == _universe().reference_version()
    other = NameUniverse(
        one.roles,
        {
            **one.loaded,
            "norman": LoadedSource("norman", "v2", 4, MIRROR_WINDOW),
        },
    )
    assert other.reference_version() != one.reference_version()
    assert other.record()["sources"]["norman"] == "v2"


def test_sources_are_listed_in_the_files_order_then_by_name():
    verdict = _universe(loaded=[*_roles().sources, "norman-pfas"]).verdict(
        "C10H16O7",
        [
            Member("norman-pfas", "P1", "a", "AAAAAAAAAAAAAA-UHFFFAOYSA-N"),
            Member("monoterpene-hom-kang2021", "C10H16O7"),
            Member("norman", "N1", "b", "BBBBBBBBBBBBBB-UHFFFAOYSA-N"),
        ],
    )
    # norman before Kang as the roles name them; a family's source after both.
    assert verdict.lists == ("norman", "monoterpene-hom-kang2021", "norman-pfas")


def test_a_dsstox_name_with_no_key_joins_the_lists_name():
    # The DSSTox record has no InChIKey, so neither record takes a skeleton;
    # the database's joins the list's by the preferred name its DTXSID found.
    dsstox = [Member("comptox", "DTXSID9", "Catechol")]
    verdict = _universe().verdict(
        "C6H6O2",
        [
            Member("norman", "NS1", "1,2-benzenediol", dtxsid="DTXSID9"),
            Member("atmospheric-organics", "1", "Catechol"),
        ],
        dsstox,
    )
    assert (verdict.n, verdict.lift, verdict.name_from) == (1, True, "comptox")


def test_a_compound_is_shown_by_its_dsstox_name_before_a_lists_own():
    dsstox = [
        Member(
            "comptox",
            "DTXSID3",
            "Cyclobutaneacetic acid",
            "AAAAAAAAAAAAAA-UHFFFAOYSA-N",
        )
    ]
    verdict = _universe().verdict(
        "C10H16O3",
        [
            # The list's name is no DSSTox name; it joins the database's record
            # by its own, and the database's record took the DSSTox name.
            Member("atmospheric-organics", "1", "Pinonic acid"),
            Member("norman", "N1", "Pinonic acid", "AAAAAAAAAAAAAA-UHFFFAOYSA-N"),
        ],
        dsstox,
    )
    (compound,) = verdict.compounds
    assert (compound.name, compound.name_from) == ("Cyclobutaneacetic acid", "comptox")
    # The lift reads only the lifting list's own name.
    assert (verdict.lift, verdict.name) == (True, "Pinonic acid")


def test_a_formula_only_record_is_listed_as_no_compound():
    universe = _universe(loaded=["comptox", "atmospheric-organics", "norman"])
    verdict = universe.verdict(
        "C10H16O7", [Member("monoterpene-hom-kang2021", "C10H16O7")]
    )
    assert verdict.evaluable is False
    assert (verdict.compounds, verdict.lists) == ((), ("monoterpene-hom-kang2021",))


def test_only_a_counting_source_at_a_counted_scope_counts():
    roles = _roles(
        rule={"counted_scopes": ["compound"]},
        wennberg={"role": COUNT, "scope": "formula_level"},
        **{"a-record": {"role": RECORD}},
    )
    universe = _universe(roles)
    assert universe.verdict("C5H8O", [Member("wennberg", "1", "MVK")]).n == 0
    # A record source counts nothing, whatever its scope.
    assert universe.verdict("C5H8O", [Member("a-record", "1", "MVK")]).n == 0


def test_a_custom_import_and_a_names_source_count_for_nothing():
    universe = _universe(loaded=[*_roles().sources, "my-list"])
    assert universe.roles.of("my-list").role == NONE
    assert not universe.roles.of("my-list").member
    assert universe.complete


def test_names_split_and_compare_as_peakys_do():
    assert split_names(
        "2-Methylglyceric acid / MVK hydroxy-hydroperoxide (isomers)"
    ) == [
        ("2-Methylglyceric acid", []),
        ("MVK hydroxy-hydroperoxide", ["isomers"]),
    ]
    assert split_names("Isoprene epoxydiol (IEPOX)") == [
        ("Isoprene epoxydiol", ["IEPOX"])
    ]
    assert normalised_name("cis-Pinonic acid") == normalised_name("Pinonic Acid")
    verdict = _universe().verdict(
        "C5H10O3",
        [
            Member("atmospheric-organics", "1", "Isoprene epoxydiol (IEPOX)"),
            Member("contaminants-keller2008", "2", "IEPOX"),
        ],
    )
    assert (verdict.n, verdict.lift) == (1, True)


# --- read through the database ------------------------------------------------------

pytest.importorskip("aiosqlite")

from sqlalchemy import insert  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    async_sessionmaker,
    create_async_engine,
)

from mascope_reference.schema import reference_compound, reference_source  # noqa: E402
from mascope_reference.universe import read_name_universe  # noqa: E402


def _seed(sync_engine, sources):
    """Insert ``(name, window, [compound, ...])`` loads, each active."""
    with sync_engine.begin() as conn:
        for name, window, compounds in sources:
            source_id = conn.execute(
                insert(reference_source)
                .values(
                    name=name,
                    version="v1",
                    license="CC-BY-4.0",
                    record_count=len(compounds),
                    is_active=True,
                    ingested_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    known_window=window.to_json(),
                    allow_radicals=False,
                    polarity=None,
                )
                .returning(reference_source.c.reference_source_id)
            ).scalar_one()
            for compound in compounds:
                conn.execute(
                    insert(reference_compound).values(
                        reference_source_id=source_id,
                        formula=compound["formula"],
                        monoisotopic_mass=compound.get("mass"),
                        charge=compound.get("charge"),
                        inchikey=compound.get("inchikey"),
                        name=compound.get("name"),
                        source_native_id=compound["id"],
                        xrefs=compound.get("xrefs", {}),
                        license=compound.get("license", "CC-BY-4.0"),
                    )
                )


async def _read(db_path, formulas, roles=None, **kw):
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    try:
        async with async_sessionmaker(engine)() as session:
            return await read_name_universe(
                session, formulas, roles=roles or _roles(), **kw
            )
    finally:
        await engine.dispose()


def _every_source(sync_engine, extra=(), comptox=()):
    _seed(
        sync_engine,
        [
            ("comptox", MIRROR_WINDOW, list(comptox)),
            ("contaminants-keller2008", UNBOUNDED, []),
            ("monoterpene-hom-kang2021", UNBOUNDED, []),
            *extra,
        ],
    )


@pytest.mark.asyncio
async def test_thirty_database_records_sorting_first_do_not_hide_a_lists_compound(
    sync_engine, db_path
):
    # Stage A's copy is ordered by source name, so a database whose name sorts
    # first fills its 25 identities before a list's name arrives (MAS-1267).
    roles = _roles(**{"aaa-database": {"role": COUNT}})
    isomers = [
        {
            "formula": "C10H16O3",
            "mass": 184.11,
            "id": f"A{i:02d}",
            "name": f"isomer {i}",
            "inchikey": f"{'A' * 12}{chr(65 + i // 26)}{chr(65 + i % 26)}-UHFFFAOYSA-N",
        }
        for i in range(30)
    ]
    _every_source(
        sync_engine,
        [
            ("aaa-database", MIRROR_WINDOW, isomers),
            (
                "atmospheric-organics",
                UNBOUNDED,
                [
                    {
                        "formula": "C10H16O3",
                        "mass": 184.11,
                        "id": "1",
                        "name": "Pinonic acid",
                    }
                ],
            ),
            ("norman", MIRROR_WINDOW, []),
        ],
    )
    from mascope_reference.known import known_listings

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    try:
        async with async_sessionmaker(engine)() as session:
            listing = (await known_listings(session, ["C10H16O3"]))["C10H16O3"]
    finally:
        await engine.dispose()
    # Stage A's copy stops at 25 and never reaches the list.
    assert len(listing.identities) == 25
    assert "atmospheric-organics" not in {i.source for i in listing.identities}

    reading = await _read(db_path, ["C10H16O3"], roles)
    verdict = reading.verdicts["C10H16O3"]
    assert (verdict.evaluable, verdict.n, verdict.lift) == (True, 31, False)
    assert "atmospheric-organics" in verdict.lists
    assert {"Pinonic acid"} <= {c.name for c in verdict.compounds}
    assert verdict.record()["compounds_total"] == 31


@pytest.mark.asyncio
async def test_a_formula_read_past_the_mirror_window_is_not_evaluated(
    sync_engine, db_path
):
    acid = {"formula": "C2HF3O2", "mass": 113.99, "name": "Trifluoroacetic acid"}
    _every_source(
        sync_engine,
        [
            ("atmospheric-organics", UNBOUNDED, [{**acid, "id": "1"}]),
            # SusDat holds the record, but outside the window it loads at.
            ("norman", MIRROR_WINDOW, [{**acid, "id": "N1"}]),
        ],
        # The preferred names source names a formula wherever it holds it,
        # outside its own window too (ingest keeps such records).
        comptox=[
            {
                **acid,
                "id": "DTXSID9",
                "inchikey": "DTQVDTLACAAQTR-UHFFFAOYSA-N",
                "license": "public-domain",
            }
        ],
    )
    reading = await _read(db_path, ["C2HF3O2", "C10H16O3", "CF3COOH"])
    tfa = reading.verdicts["C2HF3O2"]
    # Asked in another notation, the same formula, read in Hill order.
    assert reading.verdicts["CF3COOH"] == tfa
    assert tfa.formula == "C2HF3O2"
    assert (tfa.evaluable, tfa.coverage_gap) == (False, ("norman",))
    assert tfa.record()["detail"] == "not evaluated: norman did not cover the formula"
    # SusDat's record outside its window is no member.
    assert tfa.lists == ("atmospheric-organics",)
    # The list's compound takes the DSSTox record's key and name.
    (compound,) = tfa.compounds
    assert (compound.key, compound.name, compound.name_from) == (
        "inchikey:DTQVDTLACAAQTR",
        "Trifluoroacetic acid",
        "comptox",
    )
    nothing = reading.verdicts["C10H16O3"]
    assert (nothing.evaluable, nothing.n) == (True, 0)
    assert nothing.detail() == "no compound known for the formula"


@pytest.mark.asyncio
async def test_with_a_required_source_not_loaded_every_formula_is_not_evaluated(
    sync_engine, db_path
):
    _seed(
        sync_engine,
        [
            (
                "atmospheric-organics",
                UNBOUNDED,
                [{"formula": "C10H16O3", "mass": 184.11, "id": "1", "name": "Pin"}],
            ),
            ("norman", MIRROR_WINDOW, []),
        ],
    )
    reading = await _read(db_path, ["C10H16O3", "C9H14O4", "C10H15^NO6"])
    for formula in ("C10H16O3", "C9H14O4"):
        verdict = reading.verdicts[formula]
        assert verdict.evaluable is False
        assert verdict.not_evaluated == (
            "the reference data lacks contaminants-keller2008, monoterpene-hom-kang2021"
        )
    assert reading.verdicts["C10H15^NO6"].not_evaluated == LABELLED
    record = reading.record()
    assert record["complete"] is False
    assert record["absent"] == ["contaminants-keller2008", "monoterpene-hom-kang2021"]
    assert (record["formulas"], record["evaluated"], record["lifted"]) == (3, 0, 0)
    assert record["sources"] == {"atmospheric-organics": "v1", "norman": "v1"}
    assert record["roles_sha256"] == _roles().sha256
    assert len(record["reference_version"]) == 64


@pytest.mark.asyncio
async def test_the_committed_roles_leave_a_shipped_seed_unevaluated(
    sync_engine, db_path
):
    _seed(
        sync_engine,
        [
            (
                "atmospheric-organics",
                UNBOUNDED,
                [{"formula": "C10H16O3", "mass": 184.11, "id": "1", "name": "Pin"}],
            )
        ],
    )
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    try:
        async with async_sessionmaker(engine)() as session:
            reading = await read_name_universe(session, ["C10H16O3"])
    finally:
        await engine.dispose()
    verdict = reading.verdicts["C10H16O3"]
    # Until the sources only peaky carries are loaded (MAS-1714).
    assert verdict.evaluable is False
    assert "comptox-pestactives" in verdict.not_evaluated
    assert "norman" in reading.record()["absent"]


@pytest.mark.asyncio
async def test_a_load_and_a_charged_record_count_only_where_active_and_neutral(
    sync_engine, db_path
):
    _every_source(
        sync_engine,
        [
            (
                "atmospheric-organics",
                UNBOUNDED,
                [
                    {"formula": "C10H16O3", "mass": 184.11, "id": "1", "name": "Pin"},
                    {
                        "formula": "C10H16O3",
                        "mass": 184.11,
                        "id": "2",
                        "name": "Charged",
                        "charge": 1,
                    },
                ],
            ),
            ("norman", MIRROR_WINDOW, []),
        ],
    )
    from sqlalchemy import update

    with sync_engine.begin() as conn:
        conn.execute(
            update(reference_source)
            .where(reference_source.c.name == "norman")
            .values(is_active=False)
        )
    reading = await _read(db_path, ["C10H16O3"])
    # An inactive load is not loaded: the universe lacks it.
    assert reading.universe.absent == ("norman",)
    reading = await _read(db_path, ["C10H16O3"], _roles(drop=("norman",)))
    verdict = reading.verdicts["C10H16O3"]
    assert (verdict.n, verdict.lift, verdict.name) == (1, True, "Pin")
