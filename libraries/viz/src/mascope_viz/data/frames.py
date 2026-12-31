"""A scope's tables held in memory: the campaign store's reading side over
frames a server already holds.

A server draws a chart kind over a batch, or a window inside one, from the
answers the two compact series routes give (``POST /api/figures``,
``docs/dev/time_scopes.md`` section 4.4). It reads them in process, not over
HTTP, and needs no parquet cache: :func:`frame_store` builds the store's
tables from those answers with the code a sync builds them with
(:func:`~.store.batch_tables`), and :class:`FrameStore` serves them to the
views and the chart kinds as a :class:`~.store.CampaignStore` would, so a
chart kind runs the same code on both sides.

What it does not hold:

- **Rollups.** A day's scope is binned from its rows, which the rollups
  only ever stand in for (:func:`~.views.series` says when they may): its
  ``meta`` says ``"rollups": False`` and the views never read them.
- **Files** unless given: a chart of species reads none, and the display
  zone comes from ``timezone``.

:func:`narrow` is the window's rule over a samples listing: a sample is in a
window when its start, its file's start plus its own ``t0``, falls in it, the
rule the sample finder and the charts share (decision 17 of
``docs/dev/sample_filters_and_metadata.md``).
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pyarrow as pa

from .store import (
    BATCH_TABLES,
    CATEGORICAL,
    FORMAT,
    SCHEMAS,
    StoreStatus,
    _frame,
    _iso,
    batch_tables,
    status_of,
)


@dataclass(frozen=True)
class BatchFrames:
    """What a server holds of one batch, in the shapes the SDK gives them.

    :ivar batch: The batch: ``sample_batch_id``, ``sample_batch_name``,
        ``dataset_id``, ``polarity`` and ``sample_batch_utc_modified``.
    :ivar samples: The samples the store holds of it, as the samples
        listing gives them (``sample_item_id``, ``sample_batch_id``,
        ``sample_file_id``, ``datetime_utc``, ``t0``, ``t1``, ``tic``,
        ``polarity``, ``instrument``, ``instrument_type``, ``filename``,
        ``ionization_mode_id``): already narrowed to the scope
        (:func:`narrow`), since only these samples' series rows are kept.
    :ivar ions: Its ion series as ``batches.ion_series`` gives them; None
        for none.
    :ivar points: Its batch-peak series as ``batch_peaks.series`` gives
        them; None for none.
    :ivar anchors: Its batch peaks: ``batch_peak_id``,
        ``consensus_formula``, ``consensus_ion_formula``,
        ``ionization_mechanism_id``, ``isotopologue_of`` and ``mz``.
    :ivar run: Its current ledger run (``run_id``, ``engine``,
        ``engine_version``, ``config``); None without a ledger.
    """

    batch: Mapping[str, Any]
    samples: pd.DataFrame
    ions: pd.DataFrame | None = None
    points: pd.DataFrame | None = None
    anchors: pd.DataFrame | None = None
    run: Mapping[str, Any] | None = None


def narrow(
    samples: pd.DataFrame,
    *,
    start: Any = None,
    end: Any = None,
    instruments: Collection[str] | None = None,
    modes: Collection[str] | None = None,
    polarity: str | None = None,
) -> pd.DataFrame:
    """The samples of a listing a scope keeps.

    :param samples: A samples listing: ``datetime_utc`` (its file's start)
        and ``t0`` (the sample's own start in it, seconds), and for the
        filters ``instrument_id``, ``ionization_mode_id`` and ``polarity``.
    :param start: Keep the samples that start at this time or later.
    :param end: Keep the samples that start before this time: the window is
        ``[start, end)``, as the sample finder's time range is.
    :param instruments: Keep the samples of these instruments, by ID; None
        or empty for every one.
    :param modes: Keep the samples of these ionization modes, by ID; None or
        empty for every one.
    :param polarity: Keep the samples of this polarity, ``+`` or ``-``; a
        polarity-switching sample (``+-``) is of both. None for every one.
    :return: The kept rows, in the listing's order.
    """
    kept = pd.Series(True, index=samples.index)
    if start is not None or end is not None:
        file_start = pd.to_datetime(samples["datetime_utc"], utc=True)
        offset = pd.to_numeric(samples["t0"], errors="coerce").fillna(0.0)
        begins = file_start + pd.to_timedelta(offset, unit="s")
        if start is not None:
            kept &= begins >= _utc(start)
        if end is not None:
            kept &= begins < _utc(end)
    if instruments:
        kept &= samples["instrument_id"].isin(list(instruments))
    if modes:
        kept &= samples["ionization_mode_id"].isin(list(modes))
    if polarity is not None:
        kept &= samples["polarity"].map(
            lambda value: isinstance(value, str) and polarity in value
        )
    return samples[kept.to_numpy(dtype=bool)]


def _utc(moment: Any) -> pd.Timestamp:
    """A moment in UTC; one without a zone is read as UTC."""
    stamp = pd.Timestamp(moment)
    return stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")


def _typed(frame: pd.DataFrame, table: str) -> pd.DataFrame:
    """*frame* with *table*'s columns and the types a store reads it back
    with: through Arrow with the table's schema, as parquet would."""
    arrow = pa.Table.from_pandas(
        _frame(frame, table), schema=SCHEMAS[table], preserve_index=False
    )
    return arrow.to_pandas()


def _categorical(frame: pd.DataFrame, table: str) -> pd.DataFrame:
    for column in CATEGORICAL.get(table, ()):
        frame[column] = frame[column].astype("category")
    return frame


class FrameStore:
    """A scope's tables held in memory, read as a
    :class:`~.store.CampaignStore` is read (:meth:`table`, :attr:`meta`,
    :meth:`status`). Made by :func:`frame_store`.

    :ivar path: None: it has no directory.
    """

    path = None

    def __init__(
        self,
        tables: Mapping[str, Mapping[str, pd.DataFrame]],
        files: pd.DataFrame,
        meta: dict[str, Any],
    ):
        self._tables = {name: dict(by_batch) for name, by_batch in tables.items()}
        self._files = files
        self._meta = meta

    def __repr__(self) -> str:
        return f"FrameStore(batches={self.batch_ids()!r})"

    @property
    def meta(self) -> dict[str, Any]:
        """What a store's ``store.json`` would say: the scope, the zone, the
        provenance and each batch's stamp."""
        return self._meta

    def exists(self) -> bool:
        return True

    def batch_ids(self) -> list[str]:
        """The batches it holds, oldest first."""
        stamps = self._meta["batches"]
        return sorted(
            stamps, key=lambda b: (stamps[b].get("first_datetime_utc") or "", b)
        )

    def table(
        self,
        name: str,
        *,
        batches: Iterable[str] | None = None,
        keys: Iterable[str] | None = None,
    ) -> pd.DataFrame:
        """One of its tables, every batch's rows together, as
        :meth:`~.store.CampaignStore.table` gives it: the same columns and
        types, ``rollups`` empty."""
        if name not in SCHEMAS:
            raise ValueError(f"No table {name!r}: the tables are {', '.join(SCHEMAS)}")
        if batches is not None and name not in BATCH_TABLES:
            raise ValueError(f"Table {name!r} is not kept per batch")
        if keys is not None and "series_key" not in SCHEMAS[name].names:
            raise ValueError(f"Table {name!r} has no series keys")
        if name == "files":
            frame = self._files.copy()
        elif name == "rollups":
            frame = _typed(pd.DataFrame(), "rollups")
        else:
            by_batch = self._tables[name]
            ids = self.batch_ids() if batches is None else list(batches)
            frames = [by_batch[b] for b in ids if b in by_batch]
            frame = (
                pd.concat(frames, ignore_index=True)
                if len(frames) > 1
                else frames[0].copy()
                if frames
                else _typed(pd.DataFrame(), name)
            )
        if keys is not None:
            frame = frame[frame["series_key"].isin(list(keys))].reset_index(drop=True)
        frame = _categorical(frame, name)
        if name == "species":
            # A key read in several batches: its newest batch's row
            frame = frame.drop_duplicates("series_key", keep="last", ignore_index=True)
        provenance = self._meta.get("provenance")
        if provenance:
            frame.attrs["provenance"] = provenance
        return frame

    def status(self) -> StoreStatus:
        """What it holds and which runs read it, as a store's status says."""
        return status_of(
            self._meta, self.batch_ids(), path=None, n_rollups=0, size_bytes=0
        )


def frame_store(
    batches: Sequence[BatchFrames],
    *,
    mechanisms: Mapping[str, str],
    modes: Mapping[str, str] | None = None,
    timezone: str | None = None,
    files: pd.DataFrame | None = None,
    scope: Mapping[str, Any] | None = None,
    provenance: Mapping[str, Any] | None = None,
) -> FrameStore:
    """A store over what a server holds of some batches.

    :param batches: Each batch's frames (:class:`BatchFrames`).
    :param mechanisms: The ionization mechanisms' names by ID, which name a
        batch peak's mechanism in its formula key.
    :param modes: The ionization modes' names by ID; a sample of a mode not
        in it has its mode's ID alone.
    :param timezone: The instrument's acquisition zone, which ``tz:
        "instrument"`` shows times in; UTC when None and no file names one.
    :param files: The files table (:data:`~.store.SCHEMAS`), for coverage;
        none by default.
    :param scope: What the store is of, as its ``meta`` records it.
    :param provenance: The provenance block of the server's answers.
    """
    now = _iso(pd.Timestamp.now(tz="UTC"))
    tables: dict[str, dict[str, pd.DataFrame]] = {name: {} for name in BATCH_TABLES}
    stamps: dict[str, dict[str, Any]] = {}
    for held in batches:
        batch = dict(held.batch)
        batch_id = str(batch["sample_batch_id"])
        starts = pd.to_datetime(held.samples.get("datetime_utc"), utc=True)
        row = SimpleNamespace(
            sample_batch_id=batch_id,
            sample_batch_name=batch.get("sample_batch_name"),
            dataset_id=batch.get("dataset_id"),
            polarity=batch.get("polarity"),
            n_samples=len(held.samples),
            sample_batch_utc_modified=batch.get("sample_batch_utc_modified"),
            first_datetime_utc=starts.min() if len(starts) else None,
            last_datetime_utc=starts.max() if len(starts) else None,
        )
        run = dict(held.run) if held.run is not None else None
        made, stamp = batch_tables(
            row,
            held.samples,
            held.ions,
            held.points,
            held.anchors,
            run,
            dict(mechanisms),
            dict(modes or {}),
            provenance=dict(provenance) if provenance else None,
        )
        for name, frame in made.items():
            tables[name][batch_id] = _typed(frame, name)
        stamps[batch_id] = {**stamp, "synced_utc": now}
    files = _typed(files if files is not None else pd.DataFrame(), "files")
    meta = {
        "format": FORMAT,
        "rollups": False,
        "scope": dict(scope or {}),
        "timezone": timezone,
        "provenance": dict(provenance) if provenance else None,
        "synced_utc": now,
        "sync_started_utc": now,
        "files": {
            "rows": len(files),
            "unfiled": int((~files["in_batch"].fillna(True).astype(bool)).sum()),
        },
        "batches": stamps,
    }
    return FrameStore(tables, files, meta)


__all__ = ["BatchFrames", "FrameStore", "frame_store", "narrow"]
