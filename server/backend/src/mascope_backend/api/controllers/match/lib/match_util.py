from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import Select, case

from mascope_backend.db import TargetCollection


def sort_and_paginate_match_sample_df(
    df: pd.DataFrame,
    order: str,
    page: int | None = None,
    limit: int | None = None,
) -> pd.DataFrame:
    """
    Sorts and optionally paginates the DataFrame for match sample data. Used in endpoints match_sample_targets_controller.
    Handles NaN values by treating them as -1 for sorting purposes and ensures JSON compatibility.

    Steps:
    - Validate pagination parameters: both 'page' and 'limit' must be provided together or both omitted.
    - Replace NaN values in 'match_score' and 'match_category' with -1 for sorting purposes.
    - Convert 'match_category' to integer type.
    - Sort the DataFrame by 'target_collection_id', 'match_category', and 'match_score'.
    - If pagination parameters are provided, paginate the sorted DataFrame based on the 'page' and 'limit' parameters.
    - Replace -1 back to None for 'match_score' and 'match_category'.
    - Replace all other NaN and NaT values with None for JSON compatibility.

    :param df: DataFrame containing the match sample data to be sorted and optionally paginated.
    :type df: pd.DataFrame
    :param order: Sorting order ('asc' or 'desc')
    :type order: str
    :param page: Page number for pagination, defaults to None (no pagination).
    :type page: int | None, optional
    :param limit: Number of items per page, defaults to None (no pagination).
    :type limit: int | None, optional
    :return: Sorted and optionally paginated DataFrame with JSON compatible values.
    :rtype: pd.DataFrame
    """
    # Validate pagination parameters
    if (page is None) != (limit is None):
        raise ValueError(
            "Both 'page' and 'limit' must be provided together or both omitted."
        )

    # Replace match_score and match_category NaN for sorting and ensure match_category remains integer
    # The option_context is used to avoid FutureWarning in pandas 3, where silent downcasting is deprecated.
    with pd.option_context("future.no_silent_downcasting", True):
        df["match_score"] = df["match_score"].fillna(-1)
        df["match_category"] = df["match_category"].fillna(-1).astype(int)

    # Sorting data
    sort_ascending = [(order != "desc"), (order != "desc"), (order != "desc")]
    df = df.sort_values(
        by=["target_collection_id", "match_category", "match_score"],
        ascending=sort_ascending,
    )

    # Pagination logic (conditional)
    if page is not None and limit is not None:
        df = df.iloc[page * limit : (page + 1) * limit]

    # Replace -1 back to None for match_category and match_score if it was originally NaN
    df["match_score"] = df["match_score"].replace(-1, None)
    df["match_category"] = df["match_category"].replace(-1, None)

    # Replace all other NaN and NaT with None for JSON compatibility
    df = df.replace([np.nan, pd.NaT], None)

    return df


#: Which collection a match listed under several is shown with: the lowest wins.
_COLLECTION_TYPE_PRIORITY = {"TARGETS": 1, "DIAGNOSTICS": 2, "CALIBRANTS": 3}


def one_collection_per_match(stmt: Select, *keys: Any) -> Select:
    """
    Keep one row per ``keys`` of a match list that is joined to its collections.

    The join lists a match once per collection of the batch that holds its
    target. The row kept is the one of the collection whose type comes first
    in TARGETS > DIAGNOSTICS > CALIBRANTS, any other type last, and of the
    lowest ``target_collection_id`` among collections of one type, so every
    page and every call picks the same one.

    The pick is a ``DISTINCT ON`` in the statement, so a list counts and pages
    what is left after it. The statement comes back ordered by ``keys``, a
    total order of the rows it keeps. To sort by another column, pass it
    through :func:`~mascope_backend.api.lib.sorting.order_distinct_on`.

    :param stmt: A select joined to ``TargetCollection``, with no DISTINCT and
        no ORDER BY of its own.
    :param keys: The columns that tell one match from another: the target's id
        and the sample item's.
    :return: The select of one row per match, ordered by ``keys``.
    """
    priority = case(
        _COLLECTION_TYPE_PRIORITY,
        value=TargetCollection.target_collection_type,
        else_=len(_COLLECTION_TYPE_PRIORITY) + 1,
    )
    return stmt.distinct(*keys).order_by(
        *keys, priority, TargetCollection.target_collection_id
    )
