"""
Integration: the reference sources API says which sources are loaded and what
one of them holds.

Seeds a shipped list's source in two versions (the older one replaced), a
custom source under another licence, a source that was deactivated and a
spectral library's load, which neither route serves as a list, then reads
both routes through the HTTP stack as a signed-in user who is a member
of no workspace: reference data belongs to the deployment, not to one.
"""

from datetime import datetime, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, update

from mascope_backend.api.new.auth.config import auth_settings
from mascope_backend.app.fast import fast
from mascope_backend.db import ReferenceCompound, ReferenceSource, User
from mascope_backend.db.id import gen_id
from mascope_backend.runtime import runtime
from mascope_reference import canonical_formula, catalogue, monoisotopic_mass
from mascope_reference.adapters.peaklist import list_citations
from mascope_reference.schema import COMPOUND_KIND, SPECTRUM_KIND


_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)

#: A list Mascope ships, so its source carries the list's label. Its label
#: ("Mass spectrometry ...") sorts after the custom source's, its name before.
_SHIPPED = next(p for p in catalogue() if p.id == "contaminants-keller2008")

_CUSTOM = "d-test-custom-list"
_RETIRED = "d-test-retired-list"
#: An active MS/MS library: it holds spectra, so it is no compound list.
_SPECTRA = "d-test-spectral-library"

_HOM = ("C10H16O3", "C10H16O4", "C10H16O5")

#: What the custom source's load recorded it cites.
_CUSTOM_CITATIONS = [{"citation": "A. Author, A paper.", "doi": "10.1234/t.1"}]

#: The regimes the custom source's load recorded it is read for.
_CUSTOM_REGIMES = ["monoterpene_ox", "biogenic_soa"]


def _compound(source_id: int, formula: str, native_id: str, license: str):
    canon = canonical_formula(formula)
    return ReferenceCompound(
        reference_source_id=source_id,
        formula=canon,
        monoisotopic_mass=monoisotopic_mass(canon),
        inchikey=None,
        name=f"compound {native_id}",
        smiles=None,
        inchi=None,
        source_native_id=native_id,
        xrefs={"reference": "10.1000/test", "tags": ["test-tag"]},
        license=license,
    )


@pytest_asyncio.fixture
async def sources(async_session_factory):
    """The five source rows and their compounds, removed afterwards."""
    source_ids = []
    async with async_session_factory() as session:
        for name, version, license, active, formulas in (
            (_SHIPPED.id, "old", "CC-BY-4.0", False, _HOM[:1]),
            (_SHIPPED.id, "new", "CC-BY-4.0", True, _HOM),
            (_CUSTOM, "1", "restricted", True, _HOM[:2]),
            (_RETIRED, "1", "CC-BY-4.0", False, _HOM[:1]),
            (_SPECTRA, "1", "CC-BY-4.0", True, ()),
        ):
            source = ReferenceSource(
                name=name,
                version=version,
                license=license,
                # The spectral library counts its spectra.
                record_count=5 if name == _SPECTRA else len(formulas),
                is_active=active,
                # The shipped list's row takes the column's default kind.
                kind={_SPECTRA: SPECTRUM_KIND, _CUSTOM: COMPOUND_KIND}.get(name),
                ingested_at=_NOW,
                known_window={"c_max": 20},
                allow_radicals=name == _CUSTOM,
                polarity="negative" if name == _CUSTOM else None,
                # The shipped list's rows predate the column.
                citations=_CUSTOM_CITATIONS if name == _CUSTOM else None,
                # The custom source records which samples read it; the
                # shipped list's rows record nothing.
                applies_to_contexts=_CUSTOM_REGIMES if name == _CUSTOM else None,
                always_active=True if name == _CUSTOM else None,
            )
            session.add(source)
            await session.flush()
            source_ids.append(source.reference_source_id)
            session.add_all(
                _compound(
                    source.reference_source_id, formula, f"{version}-{i}", license
                )
                for i, formula in enumerate(formulas)
            )
        await session.commit()

    yield

    async with async_session_factory() as session:
        await session.execute(
            delete(ReferenceCompound).where(
                ReferenceCompound.reference_source_id.in_(source_ids)
            )
        )
        await session.execute(
            delete(ReferenceSource).where(
                ReferenceSource.reference_source_id.in_(source_ids)
            )
        )
        await session.commit()


@pytest_asyncio.fixture
async def outsider_client(async_session_factory, roles, create_jwt_auth_token):
    """A signed-in guest who is a member of no workspace."""
    async with async_session_factory() as session:
        user = User(
            email=f"reference-outsider-{gen_id(8)}@test.com",
            username=f"reference_outsider_{gen_id(8)}",
            hashed_password="123456",
            is_active=True,
            is_verified=False,
            role_id=roles["guest"].role_id,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
    async with AsyncClient(
        transport=ASGITransport(app=fast),
        base_url="http://test",
        cookies={auth_settings.COOKIE_NAME: create_jwt_auth_token(user)},
    ) as client:
        yield client
    async with async_session_factory() as session:
        await session.execute(delete(User).where(User.id == user.id))
        await session.commit()


async def _sources(client) -> list[dict]:
    response = await client.get("/api/reference/sources")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == len(body["data"])
    return [
        s
        for s in body["data"]
        if s["name"] in (_SHIPPED.id, _CUSTOM, _RETIRED, _SPECTRA)
    ]


@pytest.mark.asyncio
async def test_the_active_sources_are_listed_by_label(outsider_client, sources):
    custom, shipped = await _sources(outsider_client)
    ingested_at = datetime.fromisoformat(shipped.pop("ingested_at"))
    assert ingested_at == _NOW
    assert shipped == {
        "name": _SHIPPED.id,
        "version": "new",
        "label": _SHIPPED.label,
        # Its row records no citations, and the version loaded is not the
        # installed file's, so nothing is read from the file either.
        "references": [],
        "license": "CC-BY-4.0",
        "polarity": None,
        "allow_radicals": False,
        "known_window": {"c_max": 20},
        "record_count": 3,
        "admitted": True,
        # Its row records no regimes and no always-active flag: null, not
        # an empty list or false.
        "applies_to_contexts": None,
        "always_active": None,
    }
    # A source no shipped list names is labelled by its name.
    assert (custom["name"], custom["label"]) == (_CUSTOM, _CUSTOM)
    assert (custom["polarity"], custom["allow_radicals"]) == ("negative", True)
    # Which samples read it, as its row recorded.
    assert custom["applies_to_contexts"] == _CUSTOM_REGIMES
    assert custom["always_active"] is True


@pytest.mark.asyncio
async def test_a_source_is_cited_as_its_load_recorded(outsider_client, sources):
    custom, _ = await _sources(outsider_client)
    assert custom["references"] == [
        {
            "citation": "A. Author, A paper.",
            "doi": "10.1234/t.1",
            "isbn": None,
            "note": None,
        }
    ]


async def _load_shipped_version(session_factory, **values) -> None:
    """Make the shipped list's active row the installed file's version."""
    async with session_factory() as session:
        await session.execute(
            update(ReferenceSource)
            .where(ReferenceSource.name == _SHIPPED.id)
            .where(ReferenceSource.is_active.is_(True))
            .values(version=_SHIPPED.data_version, **values)
        )
        await session.commit()


@pytest.mark.asyncio
async def test_a_row_predating_citations_is_cited_from_the_installed_list(
    outsider_client, sources, async_session_factory
):
    await _load_shipped_version(async_session_factory)
    _, shipped = await _sources(outsider_client)
    expected = [
        {key: ref.get(key) for key in ("citation", "doi", "isbn", "note")}
        for ref in list_citations(_SHIPPED)
    ]
    assert expected
    assert shipped["references"] == expected


@pytest.mark.asyncio
async def test_what_a_row_recorded_is_cited_over_the_installed_list(
    outsider_client, sources, async_session_factory
):
    # A load that recorded no citations cites none, whatever the file says.
    await _load_shipped_version(async_session_factory, citations=[])
    _, shipped = await _sources(outsider_client)
    assert shipped["references"] == []


@pytest.mark.asyncio
async def test_a_list_cited_by_isbn_gives_its_isbn_and_note(
    outsider_client, sources, async_session_factory
):
    """A thesis is cited by ISBN with a note on where it is open; no DOI."""
    thesis = next(p for p in catalogue() if p.id == "monoterpene-hom-kang2021")
    await _load_shipped_version(
        async_session_factory, citations=list(list_citations(thesis))
    )
    _, shipped = await _sources(outsider_client)
    [reference] = shipped["references"]
    assert reference["doi"] is None
    assert reference["isbn"] == "978-3-95806-596-3"
    assert reference["citation"] == thesis.references[0]["citation"]
    assert reference["note"] == thesis.references[0]["note"]


@pytest.mark.asyncio
async def test_the_list_is_sorted_by_label_not_name(outsider_client, sources):
    assert [s["name"] for s in await _sources(outsider_client)] == [
        _CUSTOM,
        _SHIPPED.id,
    ]
    response = await outsider_client.get("/api/reference/sources")
    labels = [s["label"].casefold() for s in response.json()["data"]]
    assert labels == sorted(labels)


@pytest.mark.asyncio
async def test_a_source_outside_the_licence_gate_is_not_admitted(
    outsider_client, sources, monkeypatch
):
    monkeypatch.setattr(
        runtime.full_config.backend, "reference_licenses", ["CC-BY-4.0"]
    )
    custom, shipped = await _sources(outsider_client)
    assert shipped["admitted"] is True
    assert custom["admitted"] is False


@pytest.mark.asyncio
async def test_with_no_gate_every_source_is_admitted(outsider_client, sources):
    assert runtime.full_config.backend.reference_licenses is None
    assert all(s["admitted"] for s in await _sources(outsider_client))


@pytest.mark.asyncio
async def test_the_compounds_of_the_active_version(outsider_client, sources):
    response = await outsider_client.get(
        f"/api/reference/sources/{_SHIPPED.id}/compounds"
    )
    assert response.status_code == 200
    body = response.json()
    assert (body["name"], body["version"], body["total"]) == (_SHIPPED.id, "new", 3)
    first = body["data"][0]
    assert first == {
        "name": "compound new-0",
        "formula": canonical_formula("C10H16O3"),
        "monoisotopic_mass": pytest.approx(
            monoisotopic_mass(canonical_formula("C10H16O3"))
        ),
        "inchikey": None,
        "source_native_id": "new-0",
        "reference": "10.1000/test",
        "tags": ["test-tag"],
    }
    # By mass: one oxygen more each.
    assert [c["source_native_id"] for c in body["data"]] == ["new-0", "new-1", "new-2"]


@pytest.mark.asyncio
async def test_the_compounds_page(outsider_client, sources):
    url = f"/api/reference/sources/{_SHIPPED.id}/compounds"
    pages = [
        (await outsider_client.get(url, params={"page": page, "limit": 2})).json()
        for page in (0, 1)
    ]
    assert [[c["source_native_id"] for c in p["data"]] for p in pages] == [
        ["new-0", "new-1"],
        ["new-2"],
    ]
    assert {p["total"] for p in pages} == {3}


@pytest.mark.asyncio
async def test_a_named_version_is_served_even_when_replaced(outsider_client, sources):
    response = await outsider_client.get(
        f"/api/reference/sources/{_SHIPPED.id}/compounds", params={"version": "old"}
    )
    assert response.status_code == 200
    body = response.json()
    assert (body["version"], body["total"]) == ("old", 1)
    assert [c["source_native_id"] for c in body["data"]] == ["old-0"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name, params",
    [
        (_SHIPPED.id, {"version": "missing"}),
        (_RETIRED, {}),
        # A spectral library holds no compounds to page through.
        (_SPECTRA, {}),
        (_SPECTRA, {"version": "1"}),
        ("no-such-source", {}),
    ],
)
async def test_no_such_version_is_not_found(outsider_client, sources, name, params):
    response = await outsider_client.get(
        f"/api/reference/sources/{name}/compounds", params=params
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_a_page_past_the_cap_is_refused(outsider_client, sources):
    response = await outsider_client.get(
        f"/api/reference/sources/{_SHIPPED.id}/compounds", params={"limit": 1001}
    )
    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    ["/api/reference/sources", f"/api/reference/sources/{_SHIPPED.id}/compounds"],
)
async def test_both_routes_need_a_signed_in_user(sources, path):
    async with AsyncClient(
        transport=ASGITransport(app=fast), base_url="http://test"
    ) as client:
        response = await client.get(path)
    assert response.status_code == 401
