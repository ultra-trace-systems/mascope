"""The name universe's sources only peaky carries (MAS-1714).

The 28 CompTox lists, CPDat v4.0, peaky's pass-0 registry and Kang 2024 load
universe-only: each ingests with its role and its licence, and its compounds
count and name formulas in the name universe and reach nothing else - no
Stage A identity, no list hit, no annotation, no target. Each is read off a
small fixture of the input peaky's universe README names.
"""

import gzip
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, insert, select

from mascope_reference.adapters.comptox import CompToxAdapter
from mascope_reference.adapters.comptox_list import (
    COMPTOX_LISTS,
    CompToxListAdapter,
    comptox_list_source,
)
from mascope_reference.adapters.cpdat import CpdatAdapter
from mascope_reference.adapters.custom import CustomAdapter
from mascope_reference.adapters.peaky import Kang2024Adapter, PeakyRegistryAdapter
from mascope_reference.ingest import (
    SourceKindConflict,
    UnresolvedSource,
    deactivate,
    ingest,
)
from mascope_reference.peaklist import PeakListError
from mascope_reference.schema import (
    UNIVERSE_KIND,
    reference_compound,
    reference_source,
)
from mascope_reference.scope import UNBOUNDED
from mascope_reference.universe import (
    absent_in,
    absent_sources,
    universe_status,
)
from mascope_reference.universe_roles import (
    COUNT,
    ENTRY_SCOPE_XREF,
    LIFT,
    RECORD,
    UniverseRoles,
)


pytest.importorskip("aiosqlite")

from sqlalchemy.ext.asyncio import (  # noqa: E402
    async_sessionmaker,
    create_async_engine,
)


PINONIC = "AAAAAAAAAAAAAA-UHFFFAOYSA-N"
TFA = "DTQVDTLACAAQTR-UHFFFAOYSA-N"

#: The DSSTox export the lists and CPDat resolve against: pinonic acid, TFA, and
#: a record whose InChIKey is protonated, a charged species.
DSSTOX = (
    "DTXSID,PREFERRED_NAME,CASRN,INCHIKEY,MOLECULAR_FORMULA\n"
    f"DTXSID1,Pinonic acid,473-72-3,{PINONIC},C10H16O3\n"
    f"DTXSID2,Trifluoroacetic acid,76-05-1,{TFA},C2HF3O2\n"
    "DTXSID3,Tetramethylammonium,51-92-3,QEMXHQIAXOOASZ-UHFFFAOYSA-O,C4H12N\n"
)

#: peaky's membership input: every list in one file, DTXSID3 charged, DTXSID9
#: not in DSSTox, DTXSID1 twice; DTXSID8 on another list only.
MEMBERSHIP = (
    "list,dtxsid\n"
    "PESTACTIVES,DTXSID1\n"
    "PESTACTIVES,DTXSID1\n"
    "pestactives,DTXSID2\n"
    "PESTACTIVES,DTXSID3\n"
    "PESTACTIVES,DTXSID9\n"
    "EPAHAPS,DTXSID2\n"
    "EPAHAPS,DTXSID8\n"
    "S13_EUCOSMETICS,DTXSID1\n"
)

#: One list's export from the dashboard: every row is the list's.
DASHBOARD_EXPORT = (
    "DTXSID,PREFERRED_NAME,CASRN,INCHIKEY,MOLECULAR_FORMULA\n"
    f"DTXSID2,Trifluoroacetic acid,76-05-1,{TFA},C2HF3O2\n"
)

#: The members table of a peaky universe bundle: two registry entries (a
#: compound and a generic label), and a row of another source.
MEMBERS = (
    "source_id,entry_id,formula,scope,cid,name,dtxsid,ik14,key_how,"
    "citation_status,show_name,show_from\n"
    "registry,organophosphate|C6H15O4P|triethyl phosphate (TEP),C6H15O4P,compound,"
    "C6H15O4P|n:triethylphosphate,triethyl phosphate,,,none,,triethyl phosphate,registry\n"
    "registry,nitro|C6H5NO3|nitrophenol,C6H5NO3,generic,C6H5NO3|n:nitrophenol,"
    "nitrophenol,DTXSID7,,none,,nitrophenol,registry\n"
    "keller2008,4,C10H16O3,compound,C10H16O3|n:pin,Pin,,,none,,,\n"
)

#: peaky's Kang 2024 snapshot: a closed-shell HOM, a radical, a repeat.
KANG = {
    "schema_version": 1,
    "id": "monoterpene_hom_kang2024",
    "label": "Monoterpene OH-oxidation HOM",
    "references": [
        {
            "authors": "S. Kang",
            "title": "Formation of highly oxygenated organic molecules",
            "isbn": "978-3-95806-596-3",
        }
    ],
    "species": [
        {"formula": "C10H16O7", "radical": False},
        {"formula": "C10H15O8", "radical": True},
        {"formula": "C10H16O7", "conditions": ["NOx"]},
    ],
}


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _dsstox(sync_engine, tmp_path):
    return ingest(
        sync_engine, CompToxAdapter(), _write(tmp_path, "dsstox.csv", DSSTOX), "2025-12"
    )


def _rows(sync_engine, name: str) -> list:
    with sync_engine.connect() as conn:
        return conn.execute(
            select(
                reference_compound.c.formula,
                reference_compound.c.inchikey,
                reference_compound.c.name,
                reference_compound.c.source_native_id,
                reference_compound.c.xrefs,
                reference_compound.c.license,
            )
            .join(
                reference_source,
                reference_source.c.reference_source_id
                == reference_compound.c.reference_source_id,
            )
            .where(reference_source.c.name == name)
            .where(reference_source.c.is_active.is_(True))
            .order_by(reference_compound.c.source_native_id)
        ).all()


def _source_row(sync_engine, name: str):
    with sync_engine.connect() as conn:
        return conn.execute(
            select(reference_source).where(reference_source.c.name == name)
        ).one()


# --- The adapters, each on its input ------------------------------------------


def test_a_comptox_list_reads_its_members_from_the_membership_file(tmp_path):
    adapter = CompToxListAdapter("PESTACTIVES")
    records = list(adapter.parse(_write(tmp_path, "lists.csv", MEMBERSHIP)))
    # Its rows only, a list's name read in any case, each DTXSID once.
    assert [r.source_native_id for r in records] == [
        "DTXSID1",
        "DTXSID2",
        "DTXSID3",
        "DTXSID9",
    ]
    assert all(r.xrefs == {"dtxsid": r.source_native_id} for r in records)
    assert {r.source for r in records} == {"comptox-pestactives"}
    # The formula is DSSTox's, given at ingest.
    assert {r.formula for r in records} == {""}


def test_a_comptox_list_reads_a_dashboard_export_whole(tmp_path):
    adapter = CompToxListAdapter("EPAHAPS")
    path = _write(tmp_path, "epahaps.csv", DASHBOARD_EXPORT)
    assert [r.source_native_id for r in adapter.parse(path)] == ["DTXSID2"]


def test_a_comptox_list_loads_by_its_dashboard_name():
    assert comptox_list_source("PESTACTIVES") == "comptox-pestactives"
    assert comptox_list_source("S13_EUCOSMETICS") == "comptox-s13-eucosmetics"
    assert len(set(COMPTOX_LISTS)) == 28


def test_cpdat_reads_every_dtxsid_of_the_release_once(tmp_path):
    release = tmp_path / "cpdat_v4.0.zip"
    with zipfile.ZipFile(release, "w") as archive:
        archive.writestr(
            "cpdat_v4.0/cpdat_v4.0_fc_vocabulary.csv", "id,function_category\n1,X\n"
        )
        archive.writestr(
            "cpdat_v4.0/cpdat_v4.0_list_presence_data.csv",
            "raw_chemical_name,dtxsid,curated_chemical_name\n"
            "a,DTXSID1,A\nmixture,,\nb,DTXSID2,B\n",
        )
        archive.writestr(
            "cpdat_v4.0/cpdat_v4.0_functional_use_data.csv",
            "﻿data_source,DTXSID\ns,DTXSID2\ns,DTXSID3\n",
        )
    ids = [r.source_native_id for r in CpdatAdapter().parse(release)]
    assert sorted(ids) == ["DTXSID1", "DTXSID2", "DTXSID3"]
    # Or one CSV with a dtxsid column, as peaky's input names it.
    one = _write(tmp_path, "cpdat.csv", "dtxsid,name\nDTXSID2,b\nDTXSID2,b\n")
    assert [r.source_native_id for r in CpdatAdapter().parse(one)] == ["DTXSID2"]


def test_the_registry_reads_its_rows_of_a_bundles_members_table(tmp_path):
    path = tmp_path / "members.csv.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(MEMBERS)
    records = list(PeakyRegistryAdapter().parse(path))
    assert [(r.formula, r.name) for r in records] == [
        ("C6H15O4P", "triethyl phosphate"),
        ("C6H5NO3", "nitrophenol"),
    ]
    # Each entry keeps its scope for the universe, and a DTXSID the build found.
    assert records[0].xrefs == {ENTRY_SCOPE_XREF: "compound"}
    assert records[1].xrefs == {ENTRY_SCOPE_XREF: "generic", "dtxsid": "DTXSID7"}
    assert records[0].source_native_id.startswith("organophosphate|")


def test_kang_2024_reads_every_formula_of_the_snapshot_once(tmp_path):
    path = _write(tmp_path, "monoterpene_hom_kang2024.json", json.dumps(KANG))
    adapter = Kang2024Adapter()
    # Formula-only membership: the radical too, as peaky's import keeps it.
    assert [r.formula for r in adapter.parse(path)] == ["C10H16O7", "C10H15O8"]
    assert adapter.citations(path) == ({"isbn": "978-3-95806-596-3"},)
    other = _write(tmp_path, "other.json", json.dumps({**KANG, "id": "keller"}))
    with pytest.raises(PeakListError, match="not peaky's Kang 2024 snapshot"):
        list(adapter.parse(other))


# --- Ingest: kind, role, licence, DTXSIDs resolved ---------------------------


def test_a_comptox_list_ingests_universe_only_resolved_against_dsstox(
    sync_engine, tmp_path
):
    _dsstox(sync_engine, tmp_path)
    result = ingest(
        sync_engine,
        CompToxListAdapter("PESTACTIVES"),
        _write(tmp_path, "lists.csv", MEMBERSHIP),
        "2026-12",
    )
    # The charged record and the DTXSID DSSTox lacks are skipped, as peaky
    # refuses them.
    assert (result.ingested, result.skipped) == (2, 2)
    assert result.kind == UNIVERSE_KIND
    assert (result.resolved_by.source, result.resolved_by.version) == (
        "comptox",
        "2025-12",
    )
    rows = _rows(sync_engine, "comptox-pestactives")
    assert [(r.formula, r.inchikey, r.name, r.source_native_id) for r in rows] == [
        ("C10H16O3", PINONIC, "Pinonic acid", "DTXSID1"),
        ("C2HF3O2", TFA, "Trifluoroacetic acid", "DTXSID2"),
    ]
    assert {r.license for r in rows} == {"public-domain"}
    assert rows[0].xrefs == {"dtxsid": "DTXSID1"}
    source = _source_row(sync_engine, "comptox-pestactives")
    assert (source.kind, source.license, source.is_active) == (
        UNIVERSE_KIND,
        "public-domain",
        True,
    )
    # Unbounded: the universe reads every formula it holds.
    assert source.known_window == UNBOUNDED.to_json()
    assert UniverseRoles.load().of("comptox-pestactives").role == LIFT


def test_cpdat_ingests_universe_only_with_its_role_and_licence(sync_engine, tmp_path):
    _dsstox(sync_engine, tmp_path)
    path = _write(tmp_path, "cpdat.csv", "dtxsid\nDTXSID2\nDTXSID9\n")
    result = ingest(sync_engine, CpdatAdapter(), path, "4.0")
    assert (result.ingested, result.skipped, result.kind) == (1, 1, UNIVERSE_KIND)
    (row,) = _rows(sync_engine, "cpdat")
    assert (row.formula, row.license) == ("C2HF3O2", "CC0")
    source = _source_row(sync_engine, "cpdat")
    assert (source.kind, source.license) == (UNIVERSE_KIND, "CC0")
    assert source.citations == [
        {
            "citation": (
                "US EPA, The Chemical and Products Database (CPDat) v4.0, EPA "
                "figshare, 2025."
            ),
            "doi": "10.23645/epacomptox.5352997",
        }
    ]
    assert UniverseRoles.load().of("cpdat").role == COUNT


def test_the_registry_and_kang_2024_ingest_with_their_roles_and_licences(
    sync_engine, tmp_path
):
    members = tmp_path / "members.csv.gz"
    with gzip.open(members, "wt", encoding="utf-8") as handle:
        handle.write(MEMBERS)
    kang = _write(tmp_path, "monoterpene_hom_kang2024.json", json.dumps(KANG))
    registry = ingest(sync_engine, PeakyRegistryAdapter(), members, "0.11.0b1")
    snapshot = ingest(sync_engine, Kang2024Adapter(), kang, "2024.2")
    assert (registry.ingested, registry.kind) == (2, UNIVERSE_KIND)
    assert (snapshot.ingested, snapshot.kind) == (2, UNIVERSE_KIND)
    assert {r.license for r in _rows(sync_engine, "peaky-registry")} == {"Apache-2.0"}
    assert {r.license for r in _rows(sync_engine, "monoterpene-hom-kang2024")} == {
        "CC-BY-4.0"
    }
    assert _source_row(sync_engine, "monoterpene-hom-kang2024").citations == [
        {"isbn": "978-3-95806-596-3"}
    ]
    roles = UniverseRoles.load()
    assert roles.of("peaky-registry").role == LIFT
    kang_role = roles.of("monoterpene-hom-kang2024")
    assert (kang_role.role, kang_role.r2_extra, kang_role.scope) == (
        RECORD,
        True,
        "formula_only",
    )


def test_a_list_named_by_dtxsid_needs_dsstox_loaded_first(sync_engine, tmp_path):
    path = _write(tmp_path, "lists.csv", MEMBERSHIP)
    with pytest.raises(UnresolvedSource, match="'comptox'"):
        ingest(sync_engine, CompToxListAdapter("PESTACTIVES"), path, "2026-12")
    # Nothing is written.
    with sync_engine.connect() as conn:
        assert (
            conn.execute(select(func.count()).select_from(reference_source)).scalar()
            == 0
        )
    # A DSSTox load taken out resolves nothing either.
    _dsstox(sync_engine, tmp_path)
    deactivate(sync_engine, "comptox")
    with pytest.raises(UnresolvedSource):
        ingest(sync_engine, CpdatAdapter(), path, "4.0")


def test_a_universe_only_load_and_a_compound_load_never_share_a_name(
    sync_engine, tmp_path
):
    _dsstox(sync_engine, tmp_path)
    path = _write(tmp_path, "lists.csv", MEMBERSHIP)
    # A list loaded under the DSSTox export's name would take it out of
    # annotation and Stage A.
    with pytest.raises(SourceKindConflict, match="universe-only compounds"):
        ingest(
            sync_engine,
            CompToxListAdapter("PESTACTIVES"),
            path,
            "2026-12",
            source_name="comptox",
        )
    ingest(sync_engine, CompToxListAdapter("EPAHAPS"), path, "2026-12")
    custom = _write(tmp_path, "custom.csv", "name,formula\nGlucose,C6H12O6\n")
    with pytest.raises(SourceKindConflict, match="'comptox-epahaps' holds universe"):
        ingest(sync_engine, CustomAdapter(), custom, "1", source_name="comptox-epahaps")


# --- Universe-only: nothing but the universe reads them ---------------------


def _load_every_peaky_source(sync_engine, tmp_path) -> None:
    """DSSTox, then the 31 sources only peaky carries that have an adapter."""
    _dsstox(sync_engine, tmp_path)
    lists = _write(
        tmp_path,
        "lists.csv",
        "list,dtxsid\n"
        + "".join(
            f"{name},DTXSID{1 + i % 2}\n" for i, name in enumerate(COMPTOX_LISTS)
        ),
    )
    for name in COMPTOX_LISTS:
        ingest(sync_engine, CompToxListAdapter(name), lists, "2026-12")
    ingest(
        sync_engine,
        CpdatAdapter(),
        _write(tmp_path, "c.csv", "dtxsid\nDTXSID2\n"),
        "4.0",
    )
    members = tmp_path / "members.csv.gz"
    with gzip.open(members, "wt", encoding="utf-8") as handle:
        handle.write(MEMBERS)
    ingest(sync_engine, PeakyRegistryAdapter(), members, "0.11.0b1")
    ingest(
        sync_engine,
        Kang2024Adapter(),
        _write(tmp_path, "monoterpene_hom_kang2024.json", json.dumps(KANG)),
        "2024.2",
    )


async def _session_read(db_path, read):
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    try:
        async with async_sessionmaker(engine)() as session:
            return await read(session)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_no_universe_only_compound_reaches_stage_a_a_list_or_a_target(
    sync_engine, db_path, tmp_path
):
    from mascope_reference.known import (
        iter_known_compositions,
        known_listings,
        known_state_fingerprint,
    )
    from mascope_reference.query import (
        active_sources,
        annotate_formulas,
        by_mass_window,
        listed_inchikeys,
        source_compounds,
        structures_by_formula,
    )

    _load_every_peaky_source(sync_engine, tmp_path)
    # Only the universe-only loads stay active: whatever they hold, every read
    # but the universe's sees nothing.
    deactivate(sync_engine, "comptox")
    formulas = ["C10H16O3", "C2HF3O2", "C6H15O4P", "C10H16O7"]

    async def _reads(session):
        return {
            "fingerprint": await known_state_fingerprint(session),
            "known": await iter_known_compositions(session),
            "listings": await known_listings(session, formulas),
            "annotations": await annotate_formulas(session, formulas),
            "by_mass": await by_mass_window(session, 184.11, 1000),
            "keys": await listed_inchikeys(session, [PINONIC, TFA]),
            "structures": (await structures_by_formula(session, "C10H16O3")).total,
            "sources": await active_sources(session),
            "page": await source_compounds(session, "comptox-pestactives"),
        }

    reads = await _session_read(db_path, _reads)
    # Stage A's identities (``reference_identities``) and its cache key.
    assert reads["fingerprint"] == ()
    assert reads["known"] == []
    # A run's list hits and the lists' reasons.
    assert reads["listings"] == {}
    # Annotation of a formula, and the keys a target's structure is read against.
    assert reads["annotations"] == {formula: [] for formula in formulas}
    assert reads["by_mass"] == []
    assert reads["keys"] == set()
    # Neither a structure to give a target, nor a list to build one from.
    assert reads["structures"] == 0
    assert reads["sources"] == []
    assert reads["page"] is None


@pytest.mark.asyncio
async def test_the_stage_a_copy_is_unchanged_by_a_universe_only_load(
    sync_engine, db_path, tmp_path
):
    from mascope_reference.known import iter_known_compositions

    async def _known(session):
        return await iter_known_compositions(session)

    _dsstox(sync_engine, tmp_path)
    before = await _session_read(db_path, _known)
    _load_every_peaky_source(sync_engine, tmp_path)
    after = await _session_read(db_path, _known)
    assert after == before
    assert {i.source for k in after for i in k.identities} == {"comptox"}


# --- The universe reads them ------------------------------------------------


def _load_the_rest(sync_engine, *, mcm: bool) -> None:
    """Every other required source: an active load each, empty but for
    atmospheric-organics; MCM v3.3.1 as a universe-only load made by hand,
    as the adapter its decision may bring would make it."""
    roles = UniverseRoles.load()
    with sync_engine.connect() as conn:
        loaded = set(
            conn.execute(
                select(reference_source.c.name).where(reference_source.c.is_active)
            ).scalars()
        )
    with sync_engine.begin() as conn:
        for name in roles.required():
            if name in loaded or (name == "mcm331" and not mcm):
                continue
            conn.execute(
                insert(reference_source).values(
                    name=name,
                    version="v1",
                    license="CC-BY-4.0",
                    record_count=0,
                    is_active=True,
                    ingested_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    known_window=UNBOUNDED.to_json(),
                    allow_radicals=False,
                    kind=UNIVERSE_KIND if name == "mcm331" else None,
                )
            )


async def _universe(db_path, formulas):
    from mascope_reference.universe import read_name_universe

    async def _read(session):
        return await read_name_universe(session, formulas)

    return await _session_read(db_path, _read)


@pytest.mark.asyncio
async def test_with_every_required_source_loaded_the_universe_reads_complete(
    sync_engine, db_path, tmp_path
):
    _load_every_peaky_source(sync_engine, tmp_path)
    _load_the_rest(sync_engine, mcm=True)
    with sync_engine.connect() as conn:
        assert absent_in(conn) == ()
    reading = await _universe(db_path, ["C6H15O4P", "C6H5NO3", "C10H16O3", "C10H16O7"])
    record = reading.record()
    assert (record["complete"], record["absent"]) == (True, [])
    assert record["sources"]["comptox-pestactives"] == "2026-12"

    # The registry's compound lifts by its label: no DSSTox record names it.
    tep = reading.verdicts["C6H15O4P"]
    assert (tep.evaluable, tep.n, tep.lift) == (True, 1, True)
    assert (tep.name, tep.name_from) == ("triethyl phosphate", "peaky-registry")
    # A generic label counts, and never lifts.
    nitrophenol = reading.verdicts["C6H5NO3"]
    assert (nitrophenol.n, nitrophenol.lift) == (1, False)
    # The CompTox lists and CPDat hold DSSTox's compounds: pinonic acid lifts on
    # a lifting list, by its DSSTox name.
    pinonic = reading.verdicts["C10H16O3"]
    assert (pinonic.n, pinonic.lift, pinonic.name) == (1, True, "Pinonic acid")
    assert pinonic.name_from == "comptox"
    assert {"comptox-pestactives", "comptox-s13-eucosmetics"} <= set(pinonic.lists)
    # Kang 2024 holds a formula no list names: one unnamed compound by R2.
    hom = reading.verdicts["C10H16O7"]
    assert (hom.n, hom.n_counted, hom.r2_from, hom.lift) == (
        1,
        0,
        ("monoterpene-hom-kang2024",),
        False,
    )


@pytest.mark.asyncio
async def test_with_one_source_missing_every_formula_names_it_unevaluated(
    sync_engine, db_path, tmp_path
):
    _load_every_peaky_source(sync_engine, tmp_path)
    # MCM v3.3.1 waits on its terms (MAS-1731).
    _load_the_rest(sync_engine, mcm=False)
    with sync_engine.connect() as conn:
        assert absent_in(conn) == ("mcm331",)
    reading = await _universe(db_path, ["C6H15O4P", "C10H16O3"])
    assert reading.record()["absent"] == ["mcm331"]
    for verdict in reading.verdicts.values():
        assert verdict.evaluable is False
        assert verdict.not_evaluated == "the reference data lacks mcm331"
    # One CompTox list taken out is named the same way.
    deactivate(sync_engine, "comptox-naphtha")
    with sync_engine.connect() as conn:
        assert absent_in(conn) == ("comptox-naphtha", "mcm331")
    reading = await _universe(db_path, ["C10H16O3"])
    assert reading.verdicts["C10H16O3"].not_evaluated == (
        "the reference data lacks comptox-naphtha, mcm331"
    )


def test_an_operator_is_told_what_the_universe_lacks():
    roles = UniverseRoles.load()
    assert absent_sources(roles.required(), roles) == ()
    assert universe_status(()) == "Name universe: every source it requires is loaded."
    assert universe_status(("mcm331",)) == (
        "Name universe: lacks 1 required source (mcm331); until they are loaded, "
        "no formula is evaluated."
    )
    absent = absent_sources([name for name in roles.required() if name != "cpdat"])
    assert absent == ("cpdat",)


def test_a_load_of_another_kind_is_refused_before_anything_is_written(
    sync_engine, tmp_path
):
    class _Library(CustomAdapter):
        kind = "spectrum"

    path = _write(tmp_path, "custom.csv", "name,formula\nGlucose,C6H12O6\n")
    with pytest.raises(ValueError, match="not compounds"):
        ingest(sync_engine, _Library(), path, "1")
    with sync_engine.connect() as conn:
        assert (
            conn.execute(select(func.count()).select_from(reference_source)).scalar()
            == 0
        )


def test_a_scope_the_roles_declare_is_every_entrys_over_the_records_own():
    from mascope_reference.universe import LoadedSource, Member, NameUniverse

    roles = UniverseRoles(
        {
            "rule": {"preferred_names": "comptox"},
            "source": {
                "a-list": {
                    "role": LIFT,
                    "scope": "formula_level",
                    "redistribute": "names",
                    "licence": "CC0",
                    "licence_evidence": "the list",
                },
                "b-list": {
                    "role": LIFT,
                    "redistribute": "names",
                    "licence": "CC0",
                    "licence_evidence": "the list",
                },
            },
        }
    )
    universe = NameUniverse(
        roles,
        {
            name: LoadedSource(name, "v1", i, UNBOUNDED)
            for i, name in enumerate(roles.sources, start=1)
        },
    )
    # A record that says it is a compound, of a source declared formula level:
    # its name counts and never lifts.
    declared = universe.verdict(
        "C6H15O4P", [Member("a-list", "1", "triethyl phosphate", scope="compound")]
    )
    assert (declared.n, declared.lift) == (1, False)
    # Undeclared, the record's own scope holds: a generic label never lifts,
    # and a record with none is a compound, which does.
    generic = universe.verdict(
        "C6H5NO3", [Member("b-list", "1", "nitrophenol", scope="generic")]
    )
    assert (generic.n, generic.lift) == (1, False)
    compound = universe.verdict("C6H5NO3", [Member("b-list", "1", "nitrophenol")])
    assert (compound.n, compound.lift, compound.name) == (1, True, "nitrophenol")
