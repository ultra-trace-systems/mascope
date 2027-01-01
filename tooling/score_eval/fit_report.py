"""The readings of the fit score three ways, from a table of re-scored rows
(MAS-1888).

``fit_rows.py`` writes one row per committed monoisotopic row of a bench
run, with the run's set, instrument class and arm (``control`` or a decoy
arm's name), the row's formula, the score the run stored, the three
scores of ``fit_three_ways`` and whether the reference or the set's authors'
list confirms the formula. This turns that table into the report the brief
asks for, per set and instrument class and per scorer:

* how well the score separates the control's rows from each decoy arm's:
  the share of decoy rows above the control's median, and the area under the
  ROC curve, the chance a control row outscores a decoy row (ties count
  half; Hanley & McNeil 1982), also with the confirmed control rows alone;
* the share of control rows under each band the tier and the level read,
  0.75 and 0.45 (``PeakAssignmentConfig``), of all of them and of those the
  reference confirms;
* the control rows that change side of a band against the shipped score,
  with their formulas and what confirms them.

First it says how well the lines were read again, per set and arm: the rows
whose re-read lines do not give the fit the run stored, and the rows whose
lines could not be read. An unread row has no score, so no reading counts it.

    uv run python tooling/score_eval/fit_report.py <rows.parquet> [--out report.md] [--all-crossings]

The table holds formulas and numbers only: no sample, file or run names.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

import numpy as np
import pandas as pd


sys.path.insert(0, str(Path(__file__).resolve().parent))

from fit_rows import STORED_ROUNDING  # noqa: E402


#: The bands the tier and the level read on the evidence scale, whose fit
#: half these are measured against.
BANDS = (0.75, 0.45)

#: The scorers, in the order the report prints them (``fit_three_ways``).
SCORERS = ("as_shipped", "summed", "censored")

CONTROL = "control"


def auc(control: Sequence[float], decoy: Sequence[float]) -> float:
    """The chance a control row outscores a decoy row, ties counting half.

    :return: The area under the ROC curve, NaN when either side is empty.
    """
    a = np.asarray(control, float)
    b = np.asarray(decoy, float)
    if a.size == 0 or b.size == 0:
        return float("nan")
    ranks = pd.Series(np.concatenate([a, b])).rank(method="average").to_numpy()
    u = ranks[: a.size].sum() - a.size * (a.size + 1) / 2
    return float(u / (a.size * b.size))


def share_above_median(control: Sequence[float], decoy: Sequence[float]) -> float:
    """The share of decoy rows strictly above the control's median.

    :return: The share, NaN when either side is empty.
    """
    a = np.asarray(control, float)
    b = np.asarray(decoy, float)
    if a.size == 0 or b.size == 0:
        return float("nan")
    return float((b > np.median(a)).mean())


def share_under(scores: Sequence[float], band: float) -> float:
    """The share of rows strictly under a band.

    :return: The share, NaN for no rows.
    """
    values = np.asarray(scores, float)
    return float((values < band).mean()) if values.size else float("nan")


def reread(rows: pd.DataFrame) -> pd.DataFrame:
    """Per set, class and arm: how many rows were read again as the run read
    them.

    :param rows: The re-scored table, unread rows included.
    :return: Columns ``set``, ``instrument_class``, ``arm``, ``rows``,
        ``differ`` (read, but the lines' shipped score is not the stored fit to
        ``STORED_ROUNDING``) and ``not_read``.
    """
    read = rows["read"].astype(bool)
    same = (rows["stored"] - rows["rescored"]).abs() <= STORED_ROUNDING
    return (
        rows.assign(differ=read & ~same, not_read=~read)
        .groupby(["set", "instrument_class", "arm"])
        .agg(
            rows=("formula", "size"),
            differ=("differ", "sum"),
            not_read=("not_read", "sum"),
        )
        .reset_index()
    )


def _confirmations(values: pd.Series) -> str:
    """What confirms a formula's rows: an unconfirmed row holds ``""``."""
    return ", ".join(sorted({v for v in values if v}))


def crossings(
    rows: pd.DataFrame, scorer: str, bands: Iterable[float] = BANDS
) -> pd.DataFrame:
    """The rows on the other side of a band under ``scorer`` than under the
    shipped score.

    :param rows: Rows with ``as_shipped`` and ``scorer`` columns.
    :return: One line per row and band it crosses, with ``band`` and
        ``direction`` (``down`` when the scorer puts it under the band,
        ``up`` when over).
    """
    found = []
    for band in bands:
        shipped_under = rows["as_shipped"] < band
        other_under = rows[scorer] < band
        moved = rows[shipped_under != other_under].copy()
        moved["band"] = band
        moved["direction"] = np.where(other_under[moved.index], "down", "up")
        found.append(moved)
    if not found:
        return rows.iloc[0:0].assign(band=[], direction=[])
    return pd.concat(found)


def separation(rows: pd.DataFrame) -> pd.DataFrame:
    """Per set, class, decoy arm and scorer: the AUC and the share of decoy
    rows above the control's median.

    :param rows: The re-scored table.
    :return: Columns ``set``, ``instrument_class``, ``arm``, ``scorer``,
        ``control``, ``decoy``, ``auc``, ``above_median``, and
        ``auc_confirmed``: the AUC of the control's confirmed rows alone
        against the arm's, right formulas against wrong ones.
    """
    out = []
    for (set_name, klass), group in rows.groupby(["set", "instrument_class"]):
        control = group[group["arm"] == CONTROL]
        confirmed = control[control["confirmed"].astype(bool)]
        for arm, decoys in group[group["arm"] != CONTROL].groupby("arm"):
            for scorer in SCORERS:
                out.append(
                    {
                        "set": set_name,
                        "instrument_class": klass,
                        "arm": arm,
                        "scorer": scorer,
                        "control": len(control),
                        "decoy": len(decoys),
                        "auc": auc(control[scorer], decoys[scorer]),
                        "above_median": share_above_median(
                            control[scorer], decoys[scorer]
                        ),
                        "auc_confirmed": auc(confirmed[scorer], decoys[scorer]),
                    }
                )
    return pd.DataFrame(out)


def bands(rows: pd.DataFrame) -> pd.DataFrame:
    """Per set, class and scorer: the share of control rows under each band.

    :param rows: The re-scored table.
    :return: Columns ``set``, ``instrument_class``, ``scorer``, ``rows``,
        ``under_<band>`` for each band, ``confirmed`` (the rows the reference
        or an authors' list confirms) and ``confirmed_under_<band>``.
    """
    out = []
    control = rows[rows["arm"] == CONTROL]
    for (set_name, klass), group in control.groupby(["set", "instrument_class"]):
        for scorer in SCORERS:
            line = {
                "set": set_name,
                "instrument_class": klass,
                "scorer": scorer,
                "rows": len(group),
            }
            confirmed = group[group["confirmed"].astype(bool)]
            for band in BANDS:
                line[f"under_{band}"] = share_under(group[scorer], band)
            line["confirmed"] = len(confirmed)
            for band in BANDS:
                line[f"confirmed_under_{band}"] = share_under(confirmed[scorer], band)
            out.append(line)
    return pd.DataFrame(out)


def _markdown(frame: pd.DataFrame, floats: str = "{:.3f}") -> str:
    if frame.empty:
        return "(none)\n"
    shown = frame.copy()
    for column in shown.columns:
        if shown[column].dtype.kind == "f":
            shown[column] = shown[column].map(
                lambda v: "" if pd.isna(v) else floats.format(v)
            )
    head = "| " + " | ".join(map(str, shown.columns)) + " |"
    rule = "|" + "|".join(" -- " for _ in shown.columns) + "|"
    body = ["| " + " | ".join(map(str, r)) + " |" for r in shown.to_numpy()]
    return "\n".join([head, rule, *body]) + "\n"


def report(rows: pd.DataFrame, *, crossing_limit: int | None = 10) -> str:
    """The whole report as Markdown.

    :param rows: The re-scored table.
    :param crossing_limit: The most formulas listed per scorer, set, band and
        direction, those with the most rows first; None lists them all. The
        counts always cover every row.
    """
    again = reread(rows)
    total, differ, unread = (
        int(again[c].sum()) for c in ("rows", "differ", "not_read")
    )
    parts = [
        "## Rows read again\n",
        f"{total - differ - unread} of {total} rows "
        f"({(total - differ - unread) / total:.3%}) give the stored fit; "
        f"{differ} differ; {unread} could not be read and are left out below.\n\n",
        _markdown(again),
    ]
    rows = rows[rows["read"].astype(bool)]
    parts += [
        "\n## Separation of control and decoy rows\n",
        _markdown(separation(rows)),
    ]
    parts += ["\n## Control rows under the bands\n", _markdown(bands(rows))]
    control = rows[rows["arm"] == CONTROL]
    for scorer in SCORERS[1:]:
        moved = crossings(control, scorer)
        parts.append(f"\n## Control rows that change side against `{scorer}`\n")
        if moved.empty:
            parts.append("(none)\n")
            continue
        counts = (
            moved.groupby(["set", "band", "direction"])
            .agg(rows=("formula", "size"), confirmed=("confirmed", "sum"))
            .reset_index()
        )
        parts.append(_markdown(counts, "{:g}"))
        listed = (
            moved.groupby(["set", "band", "direction", "formula"])
            .agg(
                rows=("as_shipped", "size"),
                confirmed=("confirmed", "sum"),
                as_shipped=("as_shipped", "median"),
                score=(scorer, "median"),
                confirmed_by=("confirmed_by", _confirmations),
            )
            .reset_index()
            .sort_values(
                ["set", "band", "direction", "rows", "formula"],
                ascending=[True, True, True, False, True],
            )
        )
        if crossing_limit is not None:
            listed = listed.groupby(["set", "band", "direction"]).head(crossing_limit)
        parts.append(
            "\nBy formula (median scores, and how many rows are confirmed):\n\n"
        )
        parts.append(_markdown(listed))
    return "".join(parts)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("rows", help="the re-scored table (parquet)")
    parser.add_argument("--out", help="write the report here instead of stdout")
    parser.add_argument(
        "--all-crossings",
        action="store_true",
        help="list every formula that changes side of a band, not the ten with "
        "the most rows per set and band",
    )
    args = parser.parse_args(argv)
    text = report(
        pd.read_parquet(args.rows),
        crossing_limit=None if args.all_crossings else 10,
    )
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
