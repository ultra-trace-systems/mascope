"""
Integration tests: creating a target compound builds its ions.

``create_target_compound`` builds every new compound's ions under every stored
ionization mechanism. It used to take those mechanisms from the listing
controller and rebuild rows from its response, which broke once the response
carried a field that is not a column (``shipped``): every create - every target
collection save that adds a compound, and every formula edit, which recreates
the compound - failed with a TypeError.
"""

from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select

from mascope_backend.db import IonizationMechanism, TargetCompound, TargetIon
from mascope_backend.db.id import gen_id


_NOTATION = "[M+Br2]-"


@pytest_asyncio.fixture
async def mechanism(async_session_factory):
    """A stored mechanism the compound's ions are built under.

    The mechanism column is unique and the notation may be stored already, so
    an existing row is used as it is and only a row created here is removed.
    """
    async with async_session_factory() as session:
        existing = await session.scalar(
            select(IonizationMechanism).where(
                IonizationMechanism.ionization_mechanism == _NOTATION
            )
        )
        if existing is not None:
            yield existing.ionization_mechanism_id
            return
        mechanism_id = gen_id()
        session.add(
            IonizationMechanism(
                ionization_mechanism_id=mechanism_id,
                ionization_mechanism_polarity="-",
                ionization_mechanism=_NOTATION,
            )
        )
        await session.commit()

    yield mechanism_id

    async with async_session_factory() as session:
        await session.execute(
            delete(IonizationMechanism).where(
                IonizationMechanism.ionization_mechanism_id == mechanism_id
            )
        )
        await session.commit()


@pytest_asyncio.fixture
async def compound_name(async_session_factory):
    """A compound name no stored compound has; every compound whose name starts
    with it is removed after."""
    name = f"Create regression {gen_id()}"

    yield name

    async with async_session_factory() as session:
        await session.execute(
            delete(TargetCompound).where(
                TargetCompound.target_compound_name.startswith(name, autoescape=True)
            )
        )
        await session.commit()


async def _ion_formulas(async_session_factory, compound_name, mechanism_id):
    """The ion formulas the named compound holds under one mechanism."""
    async with async_session_factory() as session:
        return (
            await session.scalars(
                select(TargetIon.target_ion_formula)
                .join(TargetCompound)
                .where(
                    TargetCompound.target_compound_name == compound_name,
                    TargetIon.ionization_mechanism_id == mechanism_id,
                )
            )
        ).all()


@pytest.mark.asyncio
async def test_a_created_compound_gets_ions_under_the_stored_mechanisms(
    editor_client, async_session_factory, mechanism, compound_name
):
    response = await editor_client.post(
        "/api/target/compounds",
        json=[
            {
                "target_compound_name": compound_name,
                "target_compound_formula": "CH4N2O",
            }
        ],
    )
    assert response.status_code == 201, response.text
    assert response.json()["result"]["created_compounds_result"] == 1

    assert await _ion_formulas(async_session_factory, compound_name, mechanism) == [
        "CH4Br2N2O-"
    ]


@pytest.mark.asyncio
async def test_a_formula_edit_rebuilds_the_compound_with_ions(
    editor_client, async_session_factory, mechanism, compound_name
):
    """A formula edit deletes the compound and creates it again, inside the
    edit's own session - the other way ``create_target_compound`` is reached."""
    created = await editor_client.post(
        "/api/target/compounds",
        json=[
            {
                "target_compound_name": compound_name,
                "target_compound_formula": "CH4N2O",
            }
        ],
    )
    assert created.status_code == 201, created.text
    (compound,) = created.json()["data"]["created_compounds"]

    response = await editor_client.patch(
        "/api/target/compounds",
        json=[
            {
                "target_compound_id": compound["target_compound_id"],
                "target_compound_name": compound_name,
                "target_compound_formula": "C2H6N2O",
            }
        ],
    )
    assert response.status_code == 200, response.text
    assert response.json()["result"]["updated_compounds_results"] == 1

    assert await _ion_formulas(async_session_factory, compound_name, mechanism) == [
        "C2H6Br2N2O-"
    ]


@pytest.mark.asyncio
async def test_each_compound_is_logged_under_its_own_index(
    editor_client, async_session_factory, compound_name
):
    """A compound that matches two stored ones - one by CAS number, one by name
    and formula - is used as it is, and its log entry is its own: the check for
    duplicates among the matches must not move it onto another compound's."""
    cas_number = f"{uuid4().int % 10**7:07d}-00-0"
    named = f"{compound_name} named"
    async with async_session_factory() as session:
        session.add_all(
            [
                TargetCompound(
                    target_compound_id=gen_id(),
                    target_compound_name=f"{compound_name} by CAS",
                    target_compound_formula="CH4O",
                    cas_number=cas_number,
                ),
                TargetCompound(
                    target_compound_id=gen_id(),
                    target_compound_name=named,
                    target_compound_formula="C2H6O",
                ),
            ]
        )
        await session.commit()

    response = await editor_client.post(
        "/api/target/compounds",
        json=[
            {
                "target_compound_name": f"{compound_name} new",
                "target_compound_formula": "CH2O",
            },
            {
                "target_compound_name": named,
                "target_compound_formula": "C2H6O",
                "cas_number": cas_number,
            },
        ],
    )
    assert response.status_code == 201, response.text

    logs = response.json()["message-logs"]
    assert logs["1"]["status_code"] == 201
    assert len(logs["1"]["messages"]) == 1
    assert logs["2"]["status_code"] == 200
    assert len(logs["2"]["messages"]) == 1


@pytest_asyncio.fixture
async def formulas(async_session_factory):
    """Formulas no stored compound has, one per call; every compound of one
    of them is removed after.

    A compound with no name is found by its formula alone, so a test of one
    takes a formula of its own and cleans up by it."""
    made = []

    def make() -> str:
        formula = f"C{300 + uuid4().int % 600}H{uuid4().int % 50 + 2}N7O9"
        made.append(formula)
        return formula

    yield make

    async with async_session_factory() as session:
        await session.execute(
            delete(TargetCompound).where(
                TargetCompound.target_compound_formula.in_(made)
            )
        )
        await session.commit()


async def _stored_names(async_session_factory, formula):
    async with async_session_factory() as session:
        return (
            await session.scalars(
                select(TargetCompound.target_compound_name).where(
                    TargetCompound.target_compound_formula == formula
                )
            )
        ).all()


@pytest.mark.asyncio
async def test_a_null_name_creates_the_compound_as_no_name_does(
    editor_client, async_session_factory, formulas
):
    """A create that sends ``"target_compound_name": null`` used to answer 500
    (``norm`` called ``.lower()`` on None). The field is nullable and defaults
    to the empty string: a null reads as a name left out."""
    left_out, null = formulas(), formulas()

    omitted = await editor_client.post(
        "/api/target/compounds", json=[{"target_compound_formula": left_out}]
    )
    response = await editor_client.post(
        "/api/target/compounds",
        json=[{"target_compound_name": None, "target_compound_formula": null}],
    )

    assert response.status_code == omitted.status_code == 201, response.text
    assert response.json()["result"] == omitted.json()["result"]
    assert response.json()["message-logs"]["1"]["outcome"] == "created"
    assert await _stored_names(async_session_factory, left_out) == [""]
    assert await _stored_names(async_session_factory, null) == [""]


@pytest.mark.asyncio
async def test_a_null_name_is_reused_by_formula_as_no_name_is(
    editor_client, async_session_factory, formulas
):
    """The lookup for a stored compound reads the null name as no name too:
    a second nameless create of one formula reuses the first."""
    formula = formulas()
    first = await editor_client.post(
        "/api/target/compounds", json=[{"target_compound_formula": formula}]
    )
    assert first.status_code == 201, first.text

    response = await editor_client.post(
        "/api/target/compounds",
        json=[{"target_compound_name": None, "target_compound_formula": formula}],
    )

    assert response.status_code == 201, response.text
    assert response.json()["message-logs"]["1"]["outcome"] == "reused"
    assert await _stored_names(async_session_factory, formula) == [""]


@pytest.mark.asyncio
async def test_a_null_name_with_a_new_formula_recreates_the_compound_nameless(
    editor_client, async_session_factory, compound_name, formulas
):
    """An update's null name clears the name: without a formula change it is
    written as it is. With one, the formula branch used to answer 500; it
    recreates the compound under the new formula with no name."""
    old, new = formulas(), formulas()
    created = await editor_client.post(
        "/api/target/compounds",
        json=[{"target_compound_name": compound_name, "target_compound_formula": old}],
    )
    assert created.status_code == 201, created.text
    (compound,) = created.json()["data"]["created_compounds"]

    response = await editor_client.patch(
        "/api/target/compounds",
        json=[
            {
                "target_compound_id": compound["target_compound_id"],
                "target_compound_name": None,
                "target_compound_formula": new,
            }
        ],
    )

    assert response.status_code == 200, response.text
    assert response.json()["result"]["updated_compounds_results"] == 1
    assert await _stored_names(async_session_factory, old) == []
    assert await _stored_names(async_session_factory, new) == [""]


@pytest.mark.asyncio
async def test_a_null_name_with_a_new_formula_meets_a_nameless_compound(
    editor_client, async_session_factory, compound_name, formulas
):
    """The formula branch's check for a stored compound of the new formula and
    the name reads the null as no name: a nameless compound of that formula
    answers 409, as the same update with an empty name does."""
    old, new = formulas(), formulas()
    created = await editor_client.post(
        "/api/target/compounds",
        json=[
            {"target_compound_name": compound_name, "target_compound_formula": old},
            {"target_compound_formula": new},
        ],
    )
    assert created.status_code == 201, created.text
    named = next(
        c
        for c in created.json()["data"]["created_compounds"]
        if c["target_compound_name"] == compound_name
    )

    response = await editor_client.patch(
        "/api/target/compounds",
        json=[
            {
                "target_compound_id": named["target_compound_id"],
                "target_compound_name": None,
                "target_compound_formula": new,
            }
        ],
    )

    assert response.json()["message-logs"]["1"]["status_code"] == 409, response.text
    assert await _stored_names(async_session_factory, old) == [compound_name]
