"""The tables of the MS2 core as DataFrames, with fixed column dtypes.

The readings core returns :class:`~.readings.Reading` rows so that it needs
nothing but numpy; a caller that tabulates them - a notebook, peaky, an export -
builds the frame here. One row per reading, in the readings' order, and the
columns of :data:`READINGS_COLUMNS` whatever the content: an empty table has
them too. The attribution (:mod:`.attribute`) builds its tables here as well:
the peaks' roles (:data:`ROLES_COLUMNS`), the calls
(:data:`ATTRIBUTION_COLUMNS`), a window's fragments (:data:`FRAGMENTS_COLUMNS`)
and the branching (:data:`BRANCHING_COLUMNS`), each with its columns and dtypes
whatever the content.
"""

from collections.abc import Iterable, Mapping

import pandas as pd

from mascope_tools.composition.ms2.readings import Reading


#: The readings table: every scalar field of :class:`Reading`, in its order, by
#: dtype. ``str`` is whatever pandas makes of ``dtype="str"`` (its string dtype
#: on pandas 3). The ``pieces`` tuple is left out: ``loss_name`` spells it.
READINGS_COLUMNS: dict[str, str] = {
    "spectrum": "str",
    "peak": "int64",
    "mz": "float64",
    "mz_cal": "float64",
    "intensity": "float64",
    "parent": "str",
    "parent_ion": "str",
    "formula": "str",
    "parity": "str",
    "dbe": "float64",
    "ppm": "float64",
    "loss": "str",
    "loss_pieces": "int64",
    "loss_name": "str",
    "unnamed_pieces": "int64",
    "radical_loss": "bool",
    "is_precursor": "bool",
    "rank": "int64",
    "n_candidates": "int64",
    "n_parents": "int64",
    "ladder_support": "str",
    "role": "str",
    "flag_note": "str",
}


def readings_frame(readings: Iterable[Reading]) -> pd.DataFrame:
    """The readings as a DataFrame with the columns and dtypes of
    :data:`READINGS_COLUMNS`."""
    rows = list(readings)
    return pd.DataFrame(
        {
            column: pd.Series([getattr(r, column) for r in rows], dtype=dtype)
            for column, dtype in READINGS_COLUMNS.items()
        }
    )


#: One row per (spectrum, peak) of a window and its role (:func:`.attribute.peak_roles`).
ROLES_COLUMNS: dict[str, str] = {
    "spectrum": "str",
    "peak": "int64",
    "mz": "float64",
    "mz_cal": "float64",
    "intensity": "float64",
    "role": "str",
    "ion": "str",
    "key": "str",
    "candidates": "str",
    "formulas": "str",
    "losses": "str",
}
#: One row per fragment and who takes it (:func:`.attribute.attribute_fragments`);
#: ``weights`` holds a dict, candidate -> weight.
ATTRIBUTION_COLUMNS: dict[str, str] = {
    "key": "str",
    "candidates": "str",
    "n_candidates": "int64",
    "call": "str",
    "basis": "str",
    "weights": "object",
    "weight_source": "str",
    "excluded": "str",
    "test_note": "str",
}
#: A window's fragments (:func:`.attribute.attribute_window`): the calls, where
#: each fragment sits and what it can be there, and each candidate's loss.
FRAGMENTS_COLUMNS: dict[str, str] = {
    "key": "str",
    "mz": "float64",
    "mz_theo": "float64",
    "compositions": "str",
    "candidates": "str",
    "n_candidates": "int64",
    "losses": "str",
    "call": "str",
    "basis": "str",
    "weights": "object",
    "weight_source": "str",
    "excluded": "str",
    "test_note": "str",
}
#: Branching of each window ion into each fragment it is given, per energy
#: above the lowest (:func:`.attribute.branching`).
BRANCHING_COLUMNS: dict[str, str] = {
    "spectrum": "str",
    "ion": "str",
    "key": "str",
    "weight": "float64",
    "frag_gain": "float64",
    "ion_loss": "float64",
    "branching": "float64",
}


def table_frame(rows, columns: Mapping[str, str]) -> pd.DataFrame:
    """``rows`` - a list of row dicts, a dict of columns or a DataFrame - as a
    DataFrame with exactly ``columns`` (name -> dtype), in their order, on a
    fresh index. An empty table has every column.

    :raises KeyError: For rows that lack one of ``columns``.
    """
    df = rows if isinstance(rows, pd.DataFrame) else pd.DataFrame(rows)
    if not len(df):
        return pd.DataFrame({c: pd.Series([], dtype=t) for c, t in columns.items()})
    return pd.DataFrame(
        {c: pd.Series(df[c].to_list(), dtype=t) for c, t in columns.items()}
    )
