"""The aggregate routes read a partial ``match_params`` set as the keys it holds
(#3766): what it leaves out is the ion's stored parameter, else the default of
the sample's own instrument, here an Orbitrap. An empty object is no object.
"""

import pytest
import pytest_asyncio
from sqlalchemy import select, update

from mascope_backend.api.controllers.match.aggregate.sample import (
    match_aggregate_sample_controller as sample_controller,
)
from mascope_backend.db import IonizationMechanism, MatchIon, TargetIon
from mascope_match.params import OrbiMatchParams, TofMatchParams

from .test_unmatched_isotopes_fetch import (  # noqa: F401  (fixture)
    make_match_isotope_row,
    match_chain,
)


#: Accepted on an Orbitrap (ratio tolerance 0.2), refused under the TOF set's 0.15.
RATIO_ERROR = 0.18
SCORE = 0.9


@pytest_asyncio.fixture
async def matched(match_chain, async_session_factory):  # noqa: F811
    """Each ion's main line matched: 4 ppm off, its ratio 0.18 off."""
    async with async_session_factory() as session:
        for isotope_id in (match_chain.iso1a, match_chain.iso2a):
            row = make_match_isotope_row(match_chain.item, isotope_id, SCORE)
            row.sample_peak_intensity = 1000.0
            row.match_mz_error = 4.0
            row.match_abundance_error = RATIO_ERROR
            session.add(row)
        # Ion 2 stores a probable threshold above the score.
        await session.execute(
            update(TargetIon)
            .where(TargetIon.target_ion_id == match_chain.ion2)
            .values(
                filter_params={
                    "test-orbion": OrbiMatchParams(
                        probable_match_threshold=0.95
                    ).model_dump()
                }
            )
        )
        await session.commit()
    return match_chain


@pytest_asyncio.fixture
async def matchable(match_chain, async_session_factory):  # noqa: F811
    """The chain with a mechanism a formula's ions can be made with, for the
    test's time: its name is unique in a database the tests share."""

    async def rename(name):
        async with async_session_factory() as session:
            await session.execute(
                update(IonizationMechanism)
                .where(
                    IonizationMechanism.ionization_mechanism_id == match_chain.mechanism
                )
                .values(ionization_mechanism=name)
            )
            await session.commit()

    await rename("[M+Ga]+")
    yield match_chain
    await rename(f"[M+Ga]+ {match_chain.mechanism}")


#: ``match_params`` to the category of ion 1 (nothing stored) and of ion 2.
CASES = [
    (None, (2, 1)),
    ({}, (2, 1)),
    ({"mz_tolerance": 5}, (2, 1)),
    ({"mz_tolerance": 3}, (0, 0)),
    ({"probable_match_threshold": 0.85}, (2, 2)),
    (OrbiMatchParams().model_dump(), (2, 2)),
    (TofMatchParams().model_dump(), (0, 0)),
]


def _body(params, **rest):
    return rest if params is None else {"match_params": params, **rest}


@pytest.mark.asyncio
@pytest.mark.parametrize("params, expected", CASES)
@pytest.mark.parametrize("scope", ["sample", "batch"])
async def test_the_runs_and_the_isotopes(
    scope, params, expected, matched, owner_client
):
    scope_id = matched.item if scope == "sample" else matched.batch
    url = f"/api/match/aggregate/{scope}/{scope_id}"

    run = await owner_client.post(url, json=_body(params))
    assert run.status_code == 200, run.text
    category = {
        ion["target_ion_id"]: ion["match_category"]
        for ion in run.json()["data"]["match_ions"]
    }
    assert (category[matched.ion1], category[matched.ion2]) == expected

    isotopes = await owner_client.post(f"{url}/isotope", json=_body(params))
    assert isotopes.status_code == 200, isotopes.text
    category = {
        row["target_isotope_id"]: row["match_category"]
        for row in isotopes.json()["data"]
    }
    assert (category[matched.iso1a], category[matched.iso2a]) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("params, expected", CASES)
async def test_the_ion_route(params, expected, matched, owner_client):
    for ion, category in zip((matched.ion1, matched.ion2), expected):
        response = await owner_client.post(
            f"/api/match/aggregate/sample/{matched.item}/ion",
            json=_body(
                params, target_ion_id=ion, target_collection_id=matched.collection
            ),
        )
        assert response.status_code == 200, response.text
        (row,) = response.json()["data"]["match_ions"]
        assert row["match"]["match_category"] == category


@pytest.mark.asyncio
@pytest.mark.parametrize("params, expected", CASES)
@pytest.mark.parametrize(
    "path", ["sample/{item}/save", "batch/{batch}/save", "batch/{batch}/resave"]
)
async def test_what_the_saves_store(
    path, params, expected, matched, owner_client, async_session_factory
):
    response = await owner_client.post(
        "/api/match/aggregate/" + path.format(item=matched.item, batch=matched.batch),
        json=_body(params),
    )
    assert response.status_code in (200, 201), response.text

    async with async_session_factory() as session:
        rows = await session.execute(
            select(MatchIon.target_ion_id, MatchIon.match_category).where(
                MatchIon.sample_item_id == matched.item
            )
        )
        category = dict(rows.all())
    assert (category[matched.ion1], category[matched.ion2]) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params, kept",
    [
        (None, True),
        ({}, True),
        ({"mz_tolerance": 5}, True),
        ({"mz_tolerance": 3}, False),
        ({"isotope_ratio_tolerance": 0.1}, False),
        (TofMatchParams().model_dump(), False),
    ],
)
@pytest.mark.parametrize(
    "path, formula",
    [
        ("compound", {"target_compound": {"target_compound_formula": "C6H12O6"}}),
        ("compounds", {"target_compound_formulas": ["C6H12O6"]}),
    ],
)
async def test_the_compound_routes(
    path,
    formula,
    params,
    kept,
    matchable,
    owner_client,
    monkeypatch,
):
    async def match(*, filename, target_isotopes_df, match_params, polarity):
        # The matcher leaves out the isotopes of the other resolution.
        frame = target_isotopes_df.query("resolution == 'HIGH'").reset_index(drop=True)
        return frame.assign(
            match_mz_error=4.0,
            match_abundance_error=RATIO_ERROR,
            sample_peak_intensity=1000.0,
            match_score=SCORE,
        )

    monkeypatch.setattr(sample_controller, "compute_match_isotopes", match)

    response = await owner_client.post(
        f"/api/match/aggregate/sample/{matchable.item}/{path}",
        json=_body(params, **formula),
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    compound = data["match_compounds"][0] if path == "compound" else data[0]
    assert (compound["match_score"] > 0) is kept
