"""
Integration tests: which stored compound a compound sent for creation reuses.

A create reuses a stored compound rather than making a second one. When the
compound sent and a stored one both carry an InChIKey, the key decides: the
same key reuses it, another key never does, whatever the name, formula or
CAS number say. Otherwise a compound is matched as before, by CAS number and
then by name and formula. A CAS number shared with a stored compound of
another InChIKey is a contradiction and refuses the call.

The InChIKeys here are made up per test, in an InChIKey's shape: matching by
key reaches across the whole library, so a real key could meet a compound
another test left.
"""

import random
import string
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from mascope_backend.db import TargetCollection, TargetCompound
from mascope_backend.db.id import gen_id


def _inchikey() -> str:
    letters = random.SystemRandom()

    def block(n: int) -> str:
        return "".join(letters.choice(string.ascii_uppercase) for _ in range(n))

    return f"{block(14)}-{block(10)}-N"


def _cas() -> str:
    return f"{uuid4().int % 10**7:07d}-00-0"


@pytest_asyncio.fixture
async def name(async_session_factory):
    """A compound name no stored compound has; every compound whose name starts
    with it is removed after."""
    name = f"Match test {gen_id()}"

    yield name

    async with async_session_factory() as session:
        await session.execute(
            delete(TargetCompound).where(
                TargetCompound.target_compound_name.startswith(name, autoescape=True)
            )
        )
        await session.commit()


async def _store(async_session_factory, **fields) -> str:
    compound_id = gen_id()
    async with async_session_factory() as session:
        session.add(TargetCompound(target_compound_id=compound_id, **fields))
        await session.commit()
    return compound_id


async def _stored(async_session_factory, name: str) -> list[TargetCompound]:
    async with async_session_factory() as session:
        return (
            await session.scalars(
                select(TargetCompound)
                .where(TargetCompound.target_compound_name == name)
                .order_by(TargetCompound.target_compound_id)
            )
        ).all()


async def _create(client, *compounds: dict):
    return await client.post("/api/target/compounds", json=list(compounds))


def _outcomes(response) -> list[str]:
    logs = response.json()["message-logs"]
    return [logs[str(i + 1)]["outcome"] for i in range(len(logs))]


@pytest.mark.asyncio
async def test_a_row_with_another_inchikey_is_created_beside_the_stored_one(
    editor_client, async_session_factory, name
):
    """The brief's example: "Ethanol" stored with ethanol's key, and a row of
    the same name and formula with dimethyl ether's key."""
    ethanol, ether = _inchikey(), _inchikey()
    stored_id = await _store(
        async_session_factory,
        target_compound_name=name,
        target_compound_formula="C2H6O",
        inchikey=ethanol,
    )

    response = await _create(
        editor_client,
        {
            "target_compound_name": name,
            "target_compound_formula": "C2H6O",
            "inchikey": ether,
        },
    )

    assert response.status_code == 201, response.text
    assert _outcomes(response) == ["created"]
    stored = await _stored(async_session_factory, name)
    assert {compound.inchikey for compound in stored} == {ethanol, ether}
    (created,) = response.json()["data"]["created_compounds"]
    assert created["target_compound_id"] != stored_id
    assert created["inchikey"] == ether


@pytest.mark.asyncio
async def test_the_same_row_sent_again_reuses_the_compound_it_created(
    editor_client, async_session_factory, name
):
    row = {
        "target_compound_name": name,
        "target_compound_formula": "C2H6O",
        "inchikey": _inchikey(),
    }
    await _store(
        async_session_factory,
        target_compound_name=name,
        target_compound_formula="C2H6O",
        inchikey=_inchikey(),
    )

    first = await _create(editor_client, row)
    again = await _create(editor_client, row)

    assert _outcomes(first) == ["created"]
    assert _outcomes(again) == ["reused"]
    (created,) = first.json()["data"]["created_compounds"]
    (reused,) = again.json()["data"]["existing_compounds"]
    assert reused["target_compound_id"] == created["target_compound_id"]
    assert len(await _stored(async_session_factory, name)) == 2


@pytest.mark.asyncio
async def test_the_same_row_twice_in_one_call_is_created_once(
    editor_client, async_session_factory, name
):
    row = {
        "target_compound_name": name,
        "target_compound_formula": "C2H6O",
        "inchikey": _inchikey(),
    }

    response = await _create(editor_client, row, row)

    assert response.status_code == 201, response.text
    assert _outcomes(response) == ["created", "reused"]
    (stored,) = await _stored(async_session_factory, name)
    logs = response.json()["message-logs"]
    # The key it was reused by is the compound's: nothing of it went unused.
    (message,) = logs["2"]["messages"]
    assert stored.target_compound_id in message


@pytest.mark.asyncio
async def test_a_row_without_a_key_reuses_the_compound_of_its_name_and_formula(
    editor_client, async_session_factory, name
):
    stored_id = await _store(
        async_session_factory,
        target_compound_name=name,
        target_compound_formula="C2H6O",
        inchikey=_inchikey(),
    )

    response = await _create(
        editor_client,
        {"target_compound_name": name.upper(), "target_compound_formula": "C2H6O"},
    )

    assert _outcomes(response) == ["reused"]
    (reused,) = response.json()["data"]["existing_compounds"]
    assert reused["target_compound_id"] == stored_id
    assert len(await _stored(async_session_factory, name)) == 1


@pytest.mark.asyncio
async def test_the_inchikey_decides_over_the_name(
    editor_client, async_session_factory, name
):
    """The same key is the same compound, under another name too."""
    key = _inchikey()
    stored_id = await _store(
        async_session_factory,
        target_compound_name=name,
        target_compound_formula="C2H6O",
        inchikey=key,
    )

    response = await _create(
        editor_client,
        {
            "target_compound_name": f"{name} synonym",
            "target_compound_formula": "C2H6O",
            "inchikey": key,
        },
    )

    assert _outcomes(response) == ["reused"]
    (reused,) = response.json()["data"]["existing_compounds"]
    assert reused["target_compound_id"] == stored_id
    assert await _stored(async_session_factory, f"{name} synonym") == []


@pytest.mark.asyncio
async def test_a_cas_number_of_a_compound_with_another_key_is_refused(
    editor_client, async_session_factory, name
):
    cas, stored_key, sent_key = _cas(), _inchikey(), _inchikey()
    stored_id = await _store(
        async_session_factory,
        target_compound_name=f"{name} stored",
        target_compound_formula="C2H6O",
        cas_number=cas,
        inchikey=stored_key,
    )

    response = await _create(
        editor_client,
        {
            "target_compound_name": f"{name} other",
            "target_compound_formula": "C8H10",
        },
        {
            "target_compound_name": f"{name} sent",
            "target_compound_formula": "C2H6O",
            "cas_number": cas,
            "inchikey": sent_key,
        },
    )

    assert response.status_code == 409, response.text
    for named in (f"{name} stored", f"{name} sent", stored_key, sent_key, stored_id):
        assert named in response.text
    # One transaction: the row before the refused one is not written either.
    assert await _stored(async_session_factory, f"{name} sent") == []
    assert await _stored(async_session_factory, f"{name} other") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("by", ["cas", "name and formula"])
async def test_a_keyed_row_reuses_a_keyless_compound_and_leaves_its_identity(
    editor_client, async_session_factory, name, by
):
    """Filling a stored compound's structure is Find structure in Edit
    compound, not a create's: the compound keeps none, and the log says the
    one sent was not added."""
    cas = _cas()
    stored_id = await _store(
        async_session_factory,
        target_compound_name=name,
        target_compound_formula="C2H6O",
        cas_number=cas,
    )
    sent = {
        "target_compound_formula": "C2H6O",
        "inchikey": _inchikey(),
        "smiles": "CCO",
        **(
            {"target_compound_name": f"{name} by cas", "cas_number": cas}
            if by == "cas"
            else {"target_compound_name": name}
        ),
    }

    response = await _create(editor_client, sent)

    assert _outcomes(response) == ["reused"]
    (stored,) = await _stored(async_session_factory, name)
    assert stored.target_compound_id == stored_id
    assert (stored.inchikey, stored.inchi, stored.smiles) == (None, None, None)
    assert "was not added to it" in response.text


@pytest.mark.asyncio
async def test_a_keyed_row_with_the_cas_of_a_keyless_compound_reuses_it(
    editor_client, async_session_factory, name
):
    """A keyless stored compound contradicts no key: the CAS number decides."""
    cas = _cas()
    stored_id = await _store(
        async_session_factory,
        target_compound_name=f"{name} stored",
        target_compound_formula="C2H6O",
        cas_number=cas,
    )

    response = await _create(
        editor_client,
        {
            "target_compound_name": f"{name} sent",
            "target_compound_formula": "C2H6O",
            "cas_number": cas,
            "inchikey": _inchikey(),
        },
    )

    assert response.status_code == 201, response.text
    (reused,) = response.json()["data"]["existing_compounds"]
    assert reused["target_compound_id"] == stored_id


@pytest.mark.asyncio
async def test_two_isomers_of_one_generic_name_from_one_paste_are_both_created(
    editor_client, async_session_factory, name
):
    first, second = _inchikey(), _inchikey()

    response = await _create(
        editor_client,
        {
            "target_compound_name": name,
            "target_compound_formula": "C8H10",
            "inchikey": first,
        },
        {
            "target_compound_name": name,
            "target_compound_formula": "C8H10",
            "inchikey": second,
        },
    )

    assert response.status_code == 201, response.text
    assert _outcomes(response) == ["created", "created"]
    stored = await _stored(async_session_factory, name)
    assert {compound.inchikey for compound in stored} == {first, second}


@pytest.mark.asyncio
async def test_a_collection_save_says_what_it_did_with_each_row(
    owner_client, async_session_factory, name
):
    """The dialog sends its Create rows with the collection; the save answers
    which it created and which it reused, and its message counts them apart."""
    cas = _cas()
    stored_id = await _store(
        async_session_factory,
        target_compound_name=name,
        target_compound_formula="C2H6O",
        cas_number=cas,
        inchikey=_inchikey(),
    )

    response = await owner_client.post(
        "/api/target/collections",
        json={
            "target_collection_name": f"{name} collection",
            "target_collection_type": "TARGETS",
            "target_compounds_create": [
                {
                    "target_compound_name": name,
                    "target_compound_formula": "C2H6O",
                    "inchikey": _inchikey(),
                },
                {
                    "target_compound_name": name,
                    "target_compound_formula": "C2H6O",
                    "cas_number": cas,
                },
            ],
        },
    )

    try:
        assert response.status_code == 201, response.text
        body = response.json()
        outcomes = body["target_compounds_create"]
        assert [outcome["outcome"] for outcome in outcomes] == ["created", "reused"]
        assert outcomes[1]["target_compound_id"] == stored_id
        assert outcomes[0]["target_compound_id"] != stored_id
        assert "1 target compound created" in body["message"]
        assert "1 target compound already in the library reused" in body["message"]
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(TargetCollection).where(
                    TargetCollection.target_collection_name == f"{name} collection"
                )
            )
            await session.commit()


@pytest.mark.asyncio
async def test_a_collection_update_says_what_it_did_with_each_row(
    owner_client, async_session_factory, name
):
    cas = _cas()
    stored_id = await _store(
        async_session_factory,
        target_compound_name=name,
        target_compound_formula="C2H6O",
        cas_number=cas,
    )
    created = await owner_client.post(
        "/api/target/collections",
        json={
            "target_collection_name": f"{name} collection",
            "target_collection_type": "TARGETS",
        },
    )
    assert created.status_code == 201, created.text
    collection_id = created.json()["data"]["target_collection_id"]

    try:
        response = await owner_client.patch(
            f"/api/target/collections/{collection_id}",
            json={
                "target_compound_ids": [],
                "target_compounds_create": [
                    {
                        "target_compound_name": name,
                        "target_compound_formula": "C2H6O",
                        "cas_number": cas,
                    }
                ],
            },
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["target_compounds_create"] == [
            {"target_compound_id": stored_id, "outcome": "reused"}
        ]
        assert "created" not in body["message"].removeprefix(
            f"Target collection '{name} collection' was updated"
        )
        assert "1 target compound already in the library reused" in body["message"]
    finally:
        async with async_session_factory() as session:
            await session.execute(
                delete(TargetCollection).where(
                    TargetCollection.target_collection_id == collection_id
                )
            )
            await session.commit()
