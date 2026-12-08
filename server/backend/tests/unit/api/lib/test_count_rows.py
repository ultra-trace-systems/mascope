"""Tests: ``count_rows`` counts a list's rows without ordering them.

Every paged list counts its total through ``count_rows``
(``mascope_backend.api.lib.sorting``), before it sorts. The helper drops any
ORDER BY of the statement it is handed all the same, so a list that calls it
after its sort still sends Postgres a count it does not sort for.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from mascope_backend.api.lib.sorting import count_rows
from mascope_backend.db import Dataset


class _Session:
    """Records the statement a count sends, and answers it with a number."""

    def __init__(self):
        self.sent = []

    async def scalar(self, stmt):
        self.sent.append(stmt)
        return 7


def _sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect()))


@pytest.mark.asyncio
async def test_an_ordered_statement_is_counted_without_its_order():
    session = _Session()
    stmt = (
        select(Dataset)
        .where(Dataset.dataset_type == "ANALYSIS")
        .order_by(Dataset.dataset_name.desc())
    )
    assert "ORDER BY" in _sql(stmt)

    assert await count_rows(session, stmt) == 7

    (sent,) = session.sent
    sql = _sql(sent)
    assert sql.lstrip().startswith("SELECT count(*)")
    assert "ORDER BY" not in sql
    # The filter stays: only the order is dropped.
    assert "dataset_type" in sql


@pytest.mark.asyncio
async def test_the_handed_statement_keeps_its_order():
    """Dropping the order for the count leaves the list's own select ordered."""
    stmt = select(Dataset).order_by(Dataset.dataset_name)
    await count_rows(_Session(), stmt)
    assert "ORDER BY" in _sql(stmt)
