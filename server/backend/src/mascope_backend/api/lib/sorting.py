"""
Sorting a list endpoint by a caller-named column.

A list endpoint's ``sort`` query parameter names the column to order by. Each
endpoint spells its sortable columns once, as a ``Literal`` alias next to its
query-params model (``UserSortColumn = Literal["id", "username", ...]``), and
that alias is the only thing a ``sort`` value is resolved against:

- the query-params model types ``sort`` with the alias, so request validation
  refuses any other value with a 422 and the OpenAPI document lists the
  accepted ones;
- the controller orders through :func:`order_by_column` (or
  :func:`order_distinct_on`) with the same alias, which checks the value again
  before touching the model, so a caller that reaches the controller without
  the query-params model still cannot name an attribute outside it.

The allowlist is explicit rather than "any mapped column": a column added to a
model - a credential, a secret, an internal flag - is not sortable, and so is
no ordering oracle over values the caller cannot read, until it is added to the
alias on purpose. Non-orderable columns (JSON) and non-column attributes
(relationships, methods, dunder names) stay out of reach.

A paged list counts its total through :func:`count_rows`, before it sorts,
and orders through :func:`order_by_clauses`, which follows the sort column
with the row's own key: rows that tie on the sort column would otherwise come
back in no fixed order from one query to the next, so consecutive pages could
repeat one row and skip another.
"""

from collections.abc import Sequence
from typing import Any, get_args

from sqlalchemy import Select, func, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement


def sortable_columns(sort_column: Any) -> tuple[str, ...]:
    """
    The column names a ``Literal`` sort alias accepts.

    :param sort_column: An endpoint's alias, e.g. ``Literal["id", "username"]``.
    :return: Its values, in declaration order.
    """
    return get_args(sort_column)


async def count_rows(session: AsyncSession, stmt: Select) -> int:
    """
    The number of rows ``stmt`` returns: a paged list's total.

    A count needs no order, and Postgres does not pull up a subquery that has
    an ORDER BY: counting an ordered statement sorts every row it keeps only
    to count them. A list counts before it sorts, and the ``order_by(None)``
    here drops any ORDER BY of the statement it is handed all the same, so a
    list that calls this after its sort still counts without sorting.

    :param session: The session the list runs its own query in.
    :param stmt: The list's select, filtered and joined, not yet paged.
    :return: The count of its rows.
    """
    count_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
    return await session.scalar(count_stmt)


def order_by_column(
    model: Any, sort: str | None, order: str | None, sort_column: Any
) -> ColumnElement:
    """
    The ORDER BY clause for ``sort`` on ``model``, if ``sort`` is sortable.

    :param model: The mapped class, or an alias of it, the column belongs to.
    :param sort: The column name the caller asked to sort by.
    :param order: ``"desc"`` for descending; anything else sorts ascending.
    :param sort_column: The endpoint's ``Literal`` alias of sortable columns.
    :raises ValueError: If ``sort`` is not one of the alias's values (a 400
        through ``process_exception``). The rejected value is not echoed back.
    :return: The ascending or descending clause for the column.
    """
    sortable = sortable_columns(sort_column)
    if sort not in sortable:
        # No trailing period: process_exception adds one.
        raise ValueError(
            f"Unsupported sort column. Sortable columns: {', '.join(sortable)}"
        )
    return _directed(getattr(model, sort), order)


def _directed(column: Any, order: str | None) -> ColumnElement:
    return column.desc() if order == "desc" else column.asc()


def order_by_clauses(
    model: Any,
    sort: str | None,
    order: str | None,
    sort_column: Any,
    extra: Sequence[Any] = (),
) -> list[ColumnElement]:
    """
    The ORDER BY clauses of a list: the sort column, then a tie-breaker.

    The tie-breaker is ``model``'s primary key columns, then ``extra`` (a
    column the list's joins make part of what tells one row from another, such
    as the collection a compound is listed under once per collection), all in
    the sort's direction. With them every row has a place of its own in the
    order, so pages of rows that share a value of the sort column neither
    repeat nor skip any. A primary key column the list already sorts by is left
    out: it would add nothing. With no ``sort`` the tie-breaker orders alone.

    A list orders by these whenever it is sorted or paged. A request with
    neither keeps the order it had before, with no ORDER BY.

    :param model: The mapped class, or an alias of it, the columns belong to.
    :param sort: The column name the caller asked to sort by, or ``None``.
    :param order: ``"desc"`` for descending; anything else sorts ascending.
    :param sort_column: The endpoint's ``Literal`` alias of sortable columns.
    :param extra: Columns that follow the primary key in the tie-breaker.
    :raises ValueError: As :func:`order_by_column`, for a ``sort`` that is not
        one of the alias's values.
    :return: The clauses, to be passed to ``order_by`` in this order.
    """
    clauses = [] if sort is None else [order_by_column(model, sort, order, sort_column)]
    mapper = inspect(model).mapper
    keys = [mapper.get_property_by_column(column).key for column in mapper.primary_key]
    tiebreak = [getattr(model, key) for key in keys if key != sort]
    return clauses + [_directed(column, order) for column in [*tiebreak, *extra]]


def order_distinct_on(
    stmt: Select, model: type, sort: str | None, order: str | None, sort_column: Any
) -> Select:
    """
    Order a ``DISTINCT ON`` select of ``model`` by one of its sortable columns.

    Postgres requires the ``DISTINCT ON`` expressions to lead the ``ORDER BY``,
    so ordering such a select by any other column is an error. The select
    becomes a subquery - which keeps exactly the rows it picked - and an outer
    select orders them. The outer select exposes ``model`` under its class name
    and every other selected column under its own key, so result rows read the
    same as the inner select's. The outer select is ordered by
    :func:`order_by_clauses`, so the primary key breaks ties; the select keeps
    one row per primary key, which the key alone tells apart.

    :param stmt: A select of ``model`` (plus any added columns) with ``DISTINCT ON``.
    :param model: The mapped class the select loads and ``sort`` names a column of.
    :param sort: The column name the caller asked to sort by.
    :param order: ``"desc"`` for descending; anything else sorts ascending.
    :param sort_column: The endpoint's ``Literal`` alias of sortable columns.
    :raises ValueError: As :func:`order_by_column`, before any select is built.
    :return: The ordered outer select.
    """
    order_by_clauses(model, sort, order, sort_column)
    inner = stmt.subquery()
    entity = aliased(model, inner, name=model.__name__)
    model_columns = {column.name for column in inspect(model).columns}
    added = [column for column in inner.c if column.name not in model_columns]
    return select(entity, *added).order_by(
        *order_by_clauses(entity, sort, order, sort_column)
    )
