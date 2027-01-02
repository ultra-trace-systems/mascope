"""The name universe of each formula a run commits, recorded as a fact.

The name universe (``mascope_reference.universe``) counts the compounds the
reference sources know for a neutral formula, each source by its role and with
no cap, and says whether exactly one is counted and a lifting source names it:
what level 3c reads (peaky's contract, section 7.0;
``docs/dev/assignment_levels.md``, "The fact map", step 3). A fact
(:mod:`peak_facts`): what the reference data holds, with no verdict on the
row's level.

Each committed monoisotopic row carries the verdict on its neutral formula as
:data:`peak_facts.NAME_UNIVERSE`, and the run records the universe it was read
in (``row_terms.NAME_UNIVERSE_KEY``): the digest of the roles, the reference
data's version and each source's, and the required sources that were not
loaded. It is read apart from the 25 identities Stage A copies onto a row
(``reference_identities``), which the lists' reasons and the inspector keep
reading. The identification level reads the verdict for 3c
(``level_inputs.universe_of``).
"""

from __future__ import annotations

from mascope_backend.api.new.peak_assignments.peak_facts import (
    NAME_UNIVERSE,
    record_fact,
)
from mascope_backend.api.new.peak_assignments.row_terms import ROLE_M0
from mascope_backend.api.new.reference import service as reference_service
from mascope_backend.api.new.reference.licenses import reference_license_gate


def _committed(rows: list[dict]) -> list[dict]:
    """The rows that commit a neutral formula: the monoisotopic ones."""
    return [
        row
        for row in rows
        if row.get("role") == ROLE_M0 and row.get("assigned_formula")
    ]


async def record_name_universe(rows: list[dict]) -> dict | None:
    """Record the universe's verdict on each committed monoisotopic row.

    Read once for the run's formulas, under the deployment's licence gate,
    which keeps a record it declines from naming a compound
    (``reference_service.name_universe``).

    :param rows: The run's committed rows.
    :return: What the run records of the universe it read; None where the run
        commits no formula, which reads nothing.
    """
    committed = _committed(rows)
    if not committed:
        return None
    reading = await reference_service.name_universe(
        sorted({row["assigned_formula"] for row in committed}),
        licenses=reference_license_gate(),
    )
    for row in committed:
        verdict = reading.verdicts[row["assigned_formula"]]
        record_fact(row, NAME_UNIVERSE, verdict.record())
    return reading.record()


def describe(record: dict) -> str:
    """The run's universe in one line, for the run's log."""
    text = (
        f"name universe: {record['evaluated']} of {record['formulas']} formulas "
        f"evaluated, {record['lifted']} lifted"
    )
    if record["absent"]:
        text += f" ({len(record['absent'])} required sources not loaded)"
    return text


__all__ = ["describe", "record_name_universe"]
