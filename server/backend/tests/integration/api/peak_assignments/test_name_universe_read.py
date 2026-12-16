"""Integration: the name universe read on Postgres (MAS-1706).

Seeds a list that lifts, a database that counts with thirty isomers whose
source name sorts before the list's, and the DSSTox mirror the names come from,
each under a name no other test loads, and reads the verdicts through the
library's query on the backend's database: the uncapped count past Stage A's
25 identities, a DTXSID read off a record's JSON cross-references, and a
formula the database's window leaves out.
"""

from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete

from mascope_backend.api.new.reference import service as reference_service
from mascope_backend.db import ReferenceCompound, ReferenceSource
from mascope_reference import canonical_formula, known_listings, monoisotopic_mass
from mascope_reference.scope import MIRROR_WINDOW, UNBOUNDED
from mascope_reference.universe import read_name_universe
from mascope_reference.universe_roles import UniverseRoles


pytestmark = pytest.mark.asyncio

_NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)

#: The sources, by a name no other test loads.
LIST, DATABASE, DSSTOX = "mas1706-list", "mas1706-a-database", "mas1706-dsstox"

ROLES = UniverseRoles(
    {
        "rule": {"preferred_names": DSSTOX},
        "source": {
            DSSTOX: {"role": "names"},
            LIST: {
                "role": "lift",
                "redistribute": "names",
                "licence": "CC-BY-4.0",
                "licence_evidence": "the list file",
            },
            DATABASE: {"role": "count"},
        },
    }
)


def _compound(source_id, formula, native_id, name, inchikey=None, xrefs=None):
    canon = canonical_formula(formula)
    return ReferenceCompound(
        reference_source_id=source_id,
        formula=canon,
        monoisotopic_mass=monoisotopic_mass(canon),
        inchikey=inchikey,
        name=name,
        smiles=None,
        inchi=None,
        source_native_id=native_id,
        xrefs=xrefs or {},
        license="CC-BY-4.0",
    )


def _key(i: int) -> str:
    return f"{'Q' * 12}{chr(65 + i // 26)}{chr(65 + i % 26)}-UHFFFAOYSA-N"


@pytest_asyncio.fixture
async def loaded(async_session_factory):
    """The three sources, each with its records."""
    sources = {
        LIST: (
            UNBOUNDED,
            [
                ("C10H16O3", "1", "Pinonic acid", None, None),
                ("C6H6O2", "2", "Catechol", None, None),
                ("C2HF3O2", "3", "Trifluoroacetic acid", None, None),
            ],
        ),
        DATABASE: (
            MIRROR_WINDOW,
            [("C10H16O3", f"D{i:02d}", f"isomer {i}", _key(i), None) for i in range(30)]
            # Catechol by its DTXSID alone, which the DSSTox record keys.
            + [("C6H6O2", "D99", "1,2-benzenediol", None, {"dtxsid": "DTXSID1"})],
        ),
        DSSTOX: (
            MIRROR_WINDOW,
            [
                (
                    "C6H6O2",
                    "DTXSID1",
                    "Catechol",
                    "YCIMNLLNPGFGHC-UHFFFAOYSA-N",
                    {"dtxsid": "DTXSID1"},
                )
            ],
        ),
    }
    source_ids = []
    async with async_session_factory() as session:
        for name, (window, compounds) in sources.items():
            source = ReferenceSource(
                name=name,
                version="test",
                license="CC-BY-4.0",
                record_count=len(compounds),
                is_active=True,
                ingested_at=_NOW,
                known_window=window.to_json(),
            )
            session.add(source)
            await session.flush()
            source_ids.append(source.reference_source_id)
            for formula, native_id, compound, inchikey, xrefs in compounds:
                session.add(
                    _compound(
                        source.reference_source_id,
                        formula,
                        native_id,
                        compound,
                        inchikey,
                        xrefs,
                    )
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


async def test_the_universe_counts_past_the_cap_and_keys_through_dsstox(
    async_session_factory, loaded
):
    async with async_session_factory() as session:
        listing = (await known_listings(session, ["C10H16O3"]))["C10H16O3"]
        reading = await read_name_universe(
            session, ["C10H16O3", "C6H6O2", "C2HF3O2"], roles=ROLES
        )

    # Stage A's copy fills with the database's isomers before the list's name.
    assert len(listing.identities) == 25
    assert LIST not in {identity.source for identity in listing.identities}

    pinonic = reading.verdicts["C10H16O3"]
    assert (pinonic.evaluable, pinonic.n, pinonic.lift) == (True, 31, False)
    assert pinonic.record()["compounds_total"] == 31
    assert len(pinonic.record()["compounds"]) == 31

    # The database's record and the list's are one compound: the DTXSID on its
    # cross-references finds the DSSTox record, and so does the list's name.
    catechol = reading.verdicts["C6H6O2"]
    assert (catechol.n, catechol.lift) == (1, True)
    assert (catechol.name, catechol.name_from) == ("Catechol", DSSTOX)
    assert catechol.compounds[0].key == "inchikey:YCIMNLLNPGFGHC"
    assert catechol.compounds[0].sources == (LIST, DATABASE)

    tfa = reading.verdicts["C2HF3O2"]
    assert (tfa.evaluable, tfa.coverage_gap) == (False, (DATABASE,))

    record = reading.record()
    assert record["complete"] is True
    assert record["sources"][LIST] == "test"


async def test_the_committed_roles_read_on_the_backends_database(loaded):
    reading = await reference_service.name_universe(["C10H16O3"])
    verdict = reading.verdicts["C10H16O3"]
    # The sources only peaky carries are required and loaded nowhere yet.
    assert verdict.evaluable is False
    assert "comptox-pestactives" in verdict.not_evaluated
    assert reading.record()["roles_sha256"] == UniverseRoles.load().sha256
