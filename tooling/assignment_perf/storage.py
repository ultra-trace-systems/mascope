"""What peak assignment keeps on disk, and what a pass writes to get there.

``perf.py`` beside this file times a pass; this reads the database it
leaves. Four questions. Per table of the assignment ledger:

1. **What is stored**: the rows, the heap, each index with the scans it has
   served, the TOAST relation, and each column's stored bytes, with a JSON
   column's text length beside it and its top-level keys ranked by bytes.
2. **What a step wrote**: between two snapshots, the rows inserted, updated
   (and how many of those in place, "HOT") and deleted, the dead rows left
   behind, each table's growth, and the WAL the cluster wrote.

And of the batch peak table, which a pass writes over and over (MAS-1929):

3. **What moved in its records**: between two dumps of a batch's records,
   how many of each stage's differ as stored, and how many still do once the
   id of the run that wrote them, and then its version, are set aside.
4. **Who writes and reads it**: during a pass, the rows each stage updates
   and the whole rows it selects, by the function that asked.

Everything is read from the env's own database through the backend's
engine, so it runs wherever ``perf.py`` does, and on a copy that holds
nothing but the runs being measured.

Usage (from a checkout, ``MASCOPE_ENV`` naming the env)::

    uv run python tooling/assignment_perf/storage.py snapshot OUT.json [--batch BATCH]
    uv run python tooling/assignment_perf/storage.py table OUT.json
    uv run python tooling/assignment_perf/storage.py diff BEFORE.json AFTER.json
    uv run python tooling/assignment_perf/storage.py keys TABLE COLUMN [--path a.b]
    uv run python tooling/assignment_perf/storage.py records BATCH OUT.json
    uv run python tooling/assignment_perf/storage.py moved BEFORE.json AFTER.json
    uv run python tooling/assignment_perf/storage.py touches {whole,again,foldin} BATCH OUT.json

``README.md`` beside this file has the recipe.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Optional


#: The assignment ledger's tables: the ones whose columns are read one by
#: one. Every other table is a row in the totals, so the ledger's share of
#: the database reads off the same snapshot.
LEDGER_TABLES = (
    "peak_assignment_run",
    "peak_assignment",
    "sample_measurement_model",
    "batch_peak",
    "batch_peak_occurrence",
    "batch_peak_run",
    "batch_peak_run_anchor",
    "batch_peak_stage",
    "batch_peak_verification",
    "assignment_verification",
    "assignment_calibration",
)

#: A JSON column's keys are ranked only when its text is at least this long
#: in all: below it the ranking costs a scan and says nothing.
KEYS_MIN_BYTES = 256 * 1024

#: How many keys of a JSON column the ranking keeps.
KEYS_KEPT = 12

JSON_TYPES = {"json", "jsonb"}


# --- reading the database -------------------------------------------------------


async def _rows(session, sql: str, **params: Any) -> list[dict]:
    from sqlalchemy import text

    result = await session.execute(text(sql), params)
    return [dict(row._mapping) for row in result]


RELATIONS_SQL = """
select c.relname as name,
       c.reltuples::bigint as estimated_rows,
       pg_relation_size(c.oid) as heap_bytes,
       pg_indexes_size(c.oid) as index_bytes,
       coalesce(pg_total_relation_size(nullif(c.reltoastrelid, 0)), 0) as toast_bytes,
       pg_total_relation_size(c.oid) as total_bytes,
       s.n_live_tup as live_rows,
       s.n_dead_tup as dead_rows,
       s.n_tup_ins as inserted,
       s.n_tup_upd as updated,
       s.n_tup_hot_upd as updated_in_place,
       s.n_tup_del as deleted,
       s.seq_scan as seq_scans,
       s.idx_scan as index_scans,
       s.vacuum_count + s.autovacuum_count as vacuums,
       array_to_string(c.reloptions, ', ') as storage_options,
       coalesce(ts.n_live_tup, 0) as toast_live_chunks,
       coalesce(ts.n_dead_tup, 0) as toast_dead_chunks
from pg_class c
join pg_namespace n on n.oid = c.relnamespace
left join pg_stat_user_tables s on s.relid = c.oid
left join pg_stat_all_tables ts on ts.relid = nullif(c.reltoastrelid, 0)
where n.nspname = 'public' and c.relkind = 'r'
order by pg_total_relation_size(c.oid) desc
"""

INDEXES_SQL = """
select t.relname as "table",
       i.relname as name,
       pg_relation_size(i.oid) as bytes,
       s.idx_scan as scans,
       x.indisunique as "unique",
       x.indisprimary as "primary",
       pg_get_expr(x.indpred, x.indrelid) as predicate,
       (select string_agg(a.attname, ', ' order by k.ord)
          from unnest(x.indkey) with ordinality as k(attnum, ord)
          join pg_attribute a on a.attrelid = x.indrelid and a.attnum = k.attnum
       ) as columns
from pg_index x
join pg_class i on i.oid = x.indexrelid
join pg_class t on t.oid = x.indrelid
join pg_namespace n on n.oid = t.relnamespace
left join pg_stat_user_indexes s on s.indexrelid = x.indexrelid
where n.nspname = 'public' and t.relname = any(:tables)
order by t.relname, pg_relation_size(i.oid) desc
"""

COLUMNS_SQL = """
select table_name as "table", column_name as name, data_type as type
from information_schema.columns
where table_schema = 'public' and table_name = any(:tables)
order by table_name, ordinal_position
"""


def column_select(table: str, columns: list[dict]) -> str:
    """One scan of ``table`` that sums every column's stored bytes, counts
    its values that are not null, and for a JSON column sums its text too.

    ``pg_column_size`` is the value as it is stored: compressed and without
    the row's header, which is why a table's columns sum to less than its
    heap. A JSON column's text length is what the application wrote."""
    parts = ["count(*) as n"]
    for i, column in enumerate(columns):
        name = '"' + column["name"].replace('"', '""') + '"'
        parts.append(f"coalesce(sum(pg_column_size({name})), 0) as s{i}")
        parts.append(f"count({name}) as c{i}")
        if column["type"] in JSON_TYPES:
            parts.append(f"coalesce(sum(octet_length({name}::text)), 0) as t{i}")
    return f'select {", ".join(parts)} from "{table}"'


def columns_of(columns: list[dict], row: dict) -> tuple[int, list[dict]]:
    """The answer of :func:`column_select`, one entry per column, largest
    first. Returns the exact row count beside them."""
    out = []
    for i, column in enumerate(columns):
        entry = {
            "name": column["name"],
            "type": column["type"],
            "stored_bytes": int(row[f"s{i}"]),
            "not_null": int(row[f"c{i}"]),
        }
        if f"t{i}" in row:
            entry["text_bytes"] = int(row[f"t{i}"])
        out.append(entry)
    out.sort(key=lambda e: -e["stored_bytes"])
    return int(row["n"]), out


def keys_select(table: str, column: str, kind: str, path: tuple[str, ...] = ()) -> str:
    """The keys of a JSON column, or of what lies under ``path`` in it, by the
    bytes of text under each.

    An array met on the way, or at the end, stands for its elements, so a
    list of records reads as its records do. A row holding a scalar there,
    or nothing, is left out: it has no keys."""
    for part in path:
        if not part.replace("_", "").replace("-", "").isalnum():
            raise ValueError(f"Not a key this reads: {part!r}")
    j = "jsonb" if kind == "jsonb" else "json"

    def objects(step: str) -> str:
        """The objects a step holds: its own, and those of its arrays."""
        return (
            f"select {step}.v from {step} where {j}_typeof({step}.v) = 'object' "
            f"union all "
            f"select e.value from {step} cross join lateral {j}_array_elements("
            f"case when {j}_typeof({step}.v) = 'array' then {step}.v else '[]' end) e "
            f"where {j}_typeof(e.value) = 'object'"
        )

    steps = [f's0 as (select t."{column}" as v from "{table}" t)']
    for i, part in enumerate(path, start=1):
        steps.append(
            f"s{i} as (select o.v -> '{part}' as v from ({objects(f's{i - 1}')}) o)"
        )
    return (
        f"with {', '.join(steps)} "
        f"select e.key as key, count(*) as rows, "
        f"sum(octet_length(e.value::text)) as text_bytes "
        f"from ({objects(f's{len(path)}')}) items "
        f"cross join lateral {j}_each(items.v) e "
        f"group by e.key order by 3 desc limit {KEYS_KEPT}"
    )


async def keys(table: str, column: str, path: tuple[str, ...]) -> list[dict]:
    """One JSON column's keys under ``path``, read from the env's database."""
    from mascope_backend.db import async_session, configure_database_engine

    await configure_database_engine()
    async with async_session() as session:
        kinds = await _rows(
            session,
            "select data_type from information_schema.columns "
            "where table_schema = 'public' and table_name = :t and column_name = :c",
            t=table,
            c=column,
        )
        if not kinds or kinds[0]["data_type"] not in JSON_TYPES:
            raise SystemExit(f"{table}.{column} is not a JSON column of this database.")
        return await _rows(
            session, keys_select(table, column, kinds[0]["data_type"], path)
        )


def render_keys(rows: list[dict], what: str) -> str:
    total = sum(r["text_bytes"] for r in rows)
    lines = [
        f"| key of `{what}` | values | text kB | of the keys listed |",
        "| -- | -- | -- | -- |",
    ]
    for r in rows:
        lines.append(
            f"| `{r['key']}` | {_n(r['rows'])} | {_kb(r['text_bytes'])} "
            f"| {_share(r['text_bytes'], total)} |"
        )
    return "\n".join(lines)


BATCH_SQL = {
    "samples": "select count(*) from sample_item where sample_batch_id = :b",
    "batch_peaks": "select count(*) from batch_peak where sample_batch_id = :b",
    "members": (
        "select count(*) from batch_peak_occurrence o "
        "join batch_peak p using (batch_peak_id) where p.sample_batch_id = :b"
    ),
    "samples_with_members": (
        "select count(distinct o.sample_item_id) from batch_peak_occurrence o "
        "join batch_peak p using (batch_peak_id) where p.sample_batch_id = :b"
    ),
    "passes_kept": "select count(*) from batch_peak_run where sample_batch_id = :b",
    "pass_anchors_kept": (
        "select count(*) from batch_peak_run_anchor a "
        "join batch_peak_run r using (batch_peak_run_id) where r.sample_batch_id = :b"
    ),
    "sample_runs_kept": (
        "select count(*) from peak_assignment_run r "
        "join sample_item s using (sample_item_id) where s.sample_batch_id = :b"
    ),
    "sample_ledger_rows": (
        "select count(*) from peak_assignment a "
        "join sample_item s using (sample_item_id) where s.sample_batch_id = :b"
    ),
}


async def snapshot(sample_batch_id: Optional[str]) -> dict:
    """The database as it stands: every table's size and counters, and the
    ledger tables' indexes, columns and JSON keys."""
    from mascope_backend.db import async_session, configure_database_engine

    await configure_database_engine()
    async with async_session() as session:
        # The counters a backend has not reported yet are flushed when it
        # goes idle; a run that just ended in another process has gone.
        await _rows(session, "select pg_stat_clear_snapshot()")
        head = (
            await _rows(
                session,
                "select current_database() as database, "
                "pg_database_size(current_database()) as database_bytes, "
                "pg_wal_lsn_diff(pg_current_wal_lsn(), '0/0')::bigint as wal_position, "
                "current_setting('server_version') as server_version",
            )
        )[0]
        relations = await _rows(session, RELATIONS_SQL)
        names = [r["name"] for r in relations]
        ledger = [t for t in LEDGER_TABLES if t in names]
        indexes = await _rows(session, INDEXES_SQL, tables=ledger)
        columns: dict[str, list[dict]] = {}
        for row in await _rows(session, COLUMNS_SQL, tables=ledger):
            columns.setdefault(row["table"], []).append(row)
        tables = {}
        for relation in relations:
            name = relation["name"]
            entry = dict(relation)
            if name in columns:
                row = (await _rows(session, column_select(name, columns[name])))[0]
                entry["rows"], entry["columns"] = columns_of(columns[name], row)
                entry["indexes"] = [
                    {k: v for k, v in i.items() if k != "table"}
                    for i in indexes
                    if i["table"] == name
                ]
                for column in entry["columns"]:
                    if column.get("text_bytes", 0) >= KEYS_MIN_BYTES:
                        column["keys"] = await _rows(
                            session, keys_select(name, column["name"], column["type"])
                        )
            tables[name] = entry
        batch = None
        if sample_batch_id:
            batch = {"sample_batch_id": sample_batch_id}
            for key, sql in BATCH_SQL.items():
                batch[key] = (await _rows(session, sql, b=sample_batch_id))[0]["count"]
    return {
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "env": os.environ.get("MASCOPE_ENV"),
        **head,
        "batch": batch,
        "tables": tables,
    }


# --- two snapshots ---------------------------------------------------------------

#: The counters that only rise: a step's share is the later reading less the
#: earlier one.
COUNTERS = ("inserted", "updated", "updated_in_place", "deleted", "vacuums")

#: The sizes, which can fall as well as rise.
SIZES = ("heap_bytes", "index_bytes", "toast_bytes", "total_bytes", "dead_rows")


def difference(before: dict, after: dict) -> dict:
    """What happened between two snapshots of one database: per table the
    rows written and the bytes grown, and the WAL written meanwhile.

    The WAL position is the cluster's, so its rise is every database's
    writes: it is this step's only on a box where nothing else wrote."""
    tables = {}
    for name, now in after["tables"].items():
        then = before["tables"].get(name, {})
        entry = {}
        for key in COUNTERS + SIZES:
            entry[key] = (now.get(key) or 0) - (then.get(key) or 0)
        entry["rows"] = _rows_of(now) - _rows_of(then)
        if any(entry.values()):
            tables[name] = entry
    return {
        "database_bytes": after["database_bytes"] - before["database_bytes"],
        "wal_bytes": after["wal_position"] - before["wal_position"],
        "tables": tables,
        "batch": {
            key: (
                after["batch"][key],
                after["batch"][key] - before["batch"].get(key, 0),
            )
            for key in (after.get("batch") or {})
            if key != "sample_batch_id" and before.get("batch")
        },
    }


def _rows_of(table: dict) -> int:
    """A table's rows: counted for a ledger table, the statistics' live rows
    for the others."""
    if "rows" in table:
        return table["rows"]
    return table.get("live_rows") or 0


# --- the tables -------------------------------------------------------------------


def _mb(value: Optional[float]) -> str:
    if not value:
        return "0"
    mb = value / 2**20
    return f"{mb:,.1f}" if abs(mb) < 100 else f"{mb:,.0f}"


def _kb(value: Optional[float]) -> str:
    if not value:
        return "0"
    return f"{value / 1024:,.0f}"


def _n(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:,.0f}"


def _per(total: float, count: Optional[int]) -> str:
    return "-" if not count else f"{total / count:,.0f}"


def _share(part: float, whole: float) -> str:
    return "-" if not whole else f"{100 * part / whole:.0f} %"


def _in_columns(table: dict) -> int:
    """The bytes a table's rows hold in their columns, as stored."""
    return sum(c["stored_bytes"] for c in table.get("columns", []))


def _over(table: dict) -> str:
    """How many times the bytes in a table's columns its heap and TOAST take.
    A row's header and the page's own overhead put a table of small rows at
    1.3 to 2; beyond that it is space that rewritten rows left behind."""
    stored = _in_columns(table)
    if stored < 64 * 1024:
        return "-"
    return f"{(table['heap_bytes'] + table['toast_bytes']) / stored:.1f}"


def render(snap: dict) -> str:
    """A snapshot as Markdown: the ledger's tables, their indexes, their
    largest columns and the keys of their JSON."""
    tables = snap["tables"]
    ledger = [tables[t] | {"name": t} for t in LEDGER_TABLES if t in tables]
    ledger_total = sum(t["total_bytes"] for t in ledger)
    lines = [
        f"Database `{snap['database']}` at {snap['utc']}: "
        f"{_mb(snap['database_bytes'])} MB, "
        f"the assignment ledger {_mb(ledger_total)} MB of it "
        f"({_share(ledger_total, snap['database_bytes'])}).",
        "",
    ]
    batch = snap.get("batch")
    if batch:
        members = batch.get("members")
        lines += [
            f"The batch: {_n(batch['samples'])} samples "
            f"({_n(batch['samples_with_members'])} with members), "
            f"{_n(batch['batch_peaks'])} batch peaks, {_n(members)} members, "
            f"{_n(batch['passes_kept'])} passes kept with "
            f"{_n(batch['pass_anchors_kept'])} anchor rows, "
            f"{_n(batch['sample_runs_kept'])} sample runs with "
            f"{_n(batch['sample_ledger_rows'])} ledger rows.",
            f"The ledger per sample: {_kb(ledger_total / batch['samples'])} kB"
            if batch.get("samples")
            else "",
            f"The ledger per member: {_per(ledger_total, members)} B"
            if members
            else "",
            "",
        ]
    lines += [
        "| table | rows | total MB | heap | indexes | TOAST | in its columns | heap and TOAST over that | B per row | dead rows | updated, in place |",
        "| -- | -- | -- | -- | -- | -- | -- | -- | -- | -- | -- |",
    ]
    for t in sorted(ledger, key=lambda t: -t["total_bytes"]):
        lines.append(
            f"| `{t['name']}` | {_n(t['rows'])} | {_mb(t['total_bytes'])} "
            f"| {_mb(t['heap_bytes'])} | {_mb(t['index_bytes'])} "
            f"| {_mb(t['toast_bytes'])} | {_mb(_in_columns(t))} | {_over(t)} "
            f"| {_per(t['total_bytes'], t['rows'])} "
            f"| {_n(t['dead_rows'])} "
            f"| {_n(t['updated'])}, {_share(t['updated_in_place'] or 0, t['updated'] or 0)} |"
        )
    rest = [t for name, t in tables.items() if name not in LEDGER_TABLES]
    lines.append(
        f"| every other table ({len(rest)}) | | {_mb(sum(t['total_bytes'] for t in rest))} "
        f"| {_mb(sum(t['heap_bytes'] for t in rest))} "
        f"| {_mb(sum(t['index_bytes'] for t in rest))} "
        f"| {_mb(sum(t['toast_bytes'] for t in rest))} | | | | | |"
    )

    lines += [
        "",
        "Indexes (scans since the statistics were last reset):",
        "",
        "| table | index | columns | MB | scans |",
        "| -- | -- | -- | -- | -- |",
    ]
    for t in sorted(ledger, key=lambda t: -t["total_bytes"]):
        for i in t.get("indexes", []):
            if not i["bytes"]:
                continue
            what = i["columns"] or ""
            if i["predicate"]:
                what += f" where {i['predicate']}"
            kind = " (primary)" if i["primary"] else " (unique)" if i["unique"] else ""
            lines.append(
                f"| `{t['name']}` | `{i['name']}`{kind} | {what} "
                f"| {_mb(i['bytes'])} | {_n(i['scans'])} |"
            )

    lines += [
        "",
        "Columns, by stored bytes (a column under 2 % of its table's is left out):",
        "",
        "| table | column | type | stored MB | of the columns | not null | B per value | JSON text MB |",
        "| -- | -- | -- | -- | -- | -- | -- | -- |",
    ]
    for t in sorted(ledger, key=lambda t: -t["total_bytes"]):
        stored = sum(c["stored_bytes"] for c in t.get("columns", []))
        for c in t.get("columns", []):
            if not stored or c["stored_bytes"] < 0.02 * stored:
                continue
            lines.append(
                f"| `{t['name']}` | `{c['name']}` | {c['type']} | {_mb(c['stored_bytes'])} "
                f"| {_share(c['stored_bytes'], stored)} "
                f"| {_share(c['not_null'], t['rows'])} "
                f"| {_per(c['stored_bytes'], c['not_null'])} "
                f"| {_mb(c['text_bytes']) if 'text_bytes' in c else ''} |"
            )

    keyed = [
        (t["name"], c) for t in ledger for c in t.get("columns", []) if c.get("keys")
    ]
    if keyed:
        lines += [
            "",
            "JSON columns, their top-level keys by text bytes:",
            "",
            "| table.column | key | rows holding it | text MB | of the column |",
            "| -- | -- | -- | -- | -- |",
        ]
        for table, column in keyed:
            for key in column["keys"]:
                lines.append(
                    f"| `{table}.{column['name']}` | `{key['key']}` | {_n(key['rows'])} "
                    f"| {_mb(key['text_bytes'])} "
                    f"| {_share(key['text_bytes'], column['text_bytes'])} |"
                )
    return "\n".join(line for line in lines if line is not None)


def render_difference(diff: dict) -> str:
    """What a step wrote, as Markdown."""
    lines = [
        f"The database grew {_mb(diff['database_bytes'])} MB; "
        f"the cluster wrote {_mb(diff['wal_bytes'])} MB of WAL meanwhile.",
        "",
    ]
    if diff.get("batch"):
        lines.append(
            "The batch: "
            + ", ".join(
                f"{key.replace('_', ' ')} {_n(now)} ({change:+,})"
                for key, (now, change) in diff["batch"].items()
            )
            + "."
        )
        lines.append("")
    lines += [
        "| table | rows | inserted | updated | of them in place | deleted | dead rows | grew MB: heap | indexes | TOAST |",
        "| -- | -- | -- | -- | -- | -- | -- | -- | -- | -- |",
    ]
    rows = sorted(
        diff["tables"].items(),
        key=lambda kv: -(kv[1]["inserted"] + kv[1]["updated"] + kv[1]["deleted"]),
    )
    for name, t in rows:
        lines.append(
            f"| `{name}` | {t['rows']:+,} | {_n(t['inserted'])} | {_n(t['updated'])} "
            f"| {_share(t['updated_in_place'], t['updated'])} | {_n(t['deleted'])} "
            f"| {t['dead_rows']:+,} | {_mb(t['heap_bytes'])} | {_mb(t['index_bytes'])} "
            f"| {_mb(t['toast_bytes'])} |"
        )
    return "\n".join(lines)


# --- a batch peak's records, before and after --------------------------------------

#: What a record is filed under where no stage owns its key: the consensus's
#: own, which every fold and every rewriting stage computes again, and the
#: search's mark on a batch peak it searched and found nothing for.
NO_STAGE = "no stage"

#: The column beside ``provenance`` that holds a stage's record, and its stage.
CONTINUITY = "continuity"


async def records(sample_batch_id: str) -> dict:
    """Every batch peak's records as they stand: the keys of its
    ``provenance`` and its ``continuity``, with the stage that writes each
    key and the ids of the batch's runs."""
    from mascope_backend.api.new.peak_assignments.batch_staleness import STAGE_OF_KEY
    from mascope_backend.db import async_session, configure_database_engine

    await configure_database_engine()
    async with async_session() as session:
        rows = await _rows(
            session,
            "select batch_peak_id as id, provenance::text as p, continuity::text as c "
            "from batch_peak where sample_batch_id = :b",
            b=sample_batch_id,
        )
        runs = await _rows(
            session,
            "select batch_peak_run_id as id from batch_peak_run "
            "where sample_batch_id = :b",
            b=sample_batch_id,
        )
    held = {}
    for row in rows:
        of = dict(json.loads(row["p"] or "null") or {})
        if continuity := json.loads(row["c"] or "null"):
            of[CONTINUITY] = continuity
        held[row["id"]] = of
    return {
        "sample_batch_id": sample_batch_id,
        "runs": [r["id"] for r in runs],
        "stage_of_key": {
            k: str(getattr(v, "value", v)) for k, v in STAGE_OF_KEY.items()
        }
        | {CONTINUITY: CONTINUITY},
        "records": held,
    }


def set_aside(value: Any, runs: set[str], versions: bool = False) -> Any:
    """A record without the fields that name a run, at any depth, and with
    ``versions`` without the count of its stage's runs either."""
    if isinstance(value, dict):
        return {
            k: set_aside(v, runs, versions)
            for k, v in value.items()
            if not (isinstance(v, str) and v in runs)
            and not (versions and k == "version")
        }
    if isinstance(value, list):
        return [set_aside(v, runs, versions) for v in value]
    return value


#: A key that is a sample's or a batch peak's id and not a field's name.
ID = re.compile(r"(?=.*[A-Z0-9])[A-Za-z0-9]{16}")


def moved_fields(before: Any, after: Any, path: str = "") -> set[str]:
    """Where two records differ, as dotted paths with a list's items as
    ``[]`` and a key that is an id as ``{id}``. A list whose items only changed places is its path and
    ``(order)``, one that grew or shrank its path and ``(length)``."""
    if before == after:
        return set()
    if isinstance(before, dict) and isinstance(after, dict):
        found = set()
        for key in before.keys() | after.keys():
            name = "{id}" if ID.fullmatch(key) else key
            at = f"{path}.{name}" if path else name
            if key in before and key in after:
                found |= moved_fields(before[key], after[key], at)
            else:
                found.add(at)
        return found
    if isinstance(before, list) and isinstance(after, list):
        if len(before) != len(after):
            return {f"{path}[] (length)"}
        if sorted(map(_text, before)) == sorted(map(_text, after)):
            return {f"{path}[] (order)"}
        return set().union(
            *(moved_fields(b, a, f"{path}[]") for b, a in zip(before, after))
        )
    return {path or "(its value)"}


def _text(value: Any) -> str:
    return json.dumps(value, sort_keys=True)


def moved(before: dict, after: dict) -> dict:
    """What moved between two dumps of one batch, per record key: the batch
    peaks both hold that carry it in both, in one alone, and of the first
    how many differ as stored, without the run, and without the version."""
    runs = set(before["runs"]) | set(after["runs"])
    shared = before["records"].keys() & after["records"].keys()
    keys: dict[str, dict] = {}
    for anchor in shared:
        then, now = before["records"][anchor], after["records"][anchor]
        for key in then.keys() | now.keys():
            row = keys.setdefault(
                key,
                {
                    "stage": after["stage_of_key"].get(key, NO_STAGE),
                    **dict.fromkeys(
                        ("both", "gone", "new", "stored", "no_run", "no_version"), 0
                    ),
                    "fields": Counter(),
                },
            )
            if key not in now or key not in then:
                row["gone" if key in then else "new"] += 1
                continue
            row["both"] += 1
            one, two = then[key], now[key]
            row["stored"] += one != two
            one, two = set_aside(one, runs), set_aside(two, runs)
            row["no_run"] += one != two
            one, two = set_aside(one, runs, True), set_aside(two, runs, True)
            row["no_version"] += one != two
            row["fields"].update(moved_fields(one, two))
    return {
        "batch_peaks": len(shared),
        "only_before": len(before["records"]) - len(shared),
        "only_after": len(after["records"]) - len(shared),
        "keys": keys,
    }


#: How many of a key's moved fields its row names.
FIELDS_NAMED = 4


def render_moved(found: dict) -> str:
    lines = [
        f"{_n(found['batch_peaks'])} batch peaks in both dumps, "
        f"{_n(found['only_before'])} in the first alone, "
        f"{_n(found['only_after'])} in the second alone.",
        "",
        "| stage | record | in both | gone | new | differ as stored "
        "| without the run id | without the version too | the fields that moved then |",
        "| -- | -- | -- | -- | -- | -- | -- | -- | -- |",
    ]
    total = Counter()
    for key, r in sorted(found["keys"].items(), key=lambda kv: (kv[1]["stage"], kv[0])):
        total.update({k: v for k, v in r.items() if isinstance(v, int)})
        named = [
            f"`{f}` {_n(n)}"
            for f, n in sorted(r["fields"].items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        if len(named) > FIELDS_NAMED:
            named[FIELDS_NAMED:] = [f"{len(named) - FIELDS_NAMED} more"]
        lines.append(
            f"| {r['stage']} | `{key}` {_moved_cells(r)} | {', '.join(named)} |"
        )
    lines.append(f"| all | {_moved_cells(total)} | |")
    return "\n".join(lines)


def _moved_cells(r: dict) -> str:
    return "| " + " | ".join(
        [_n(r["both"]), _n(r["gone"]), _n(r["new"])]
        + [
            f"{_n(r[k])} ({_share(r[k], r['both'])})"
            for k in ("stored", "no_run", "no_version")
        ]
    )


# --- who writes and reads the batch peaks ------------------------------------------

UPDATE = re.compile(r"\s*UPDATE batch_peak SET (.*?)(?: WHERE |$)", re.S)
ASSIGNED = re.compile(r"(\w+)\s*=")

#: A frame under here is the backend's own; the database package's sessions
#: and helpers ask on someone else's behalf.
BACKEND = f"{os.sep}mascope_backend{os.sep}"
NOT_A_CALLER = f"{BACKEND}db{os.sep}"

#: A step calls these last before its commit, to date the ledger and to mark
#: the stages after it stale. Neither writes a batch peak, but the session
#: writes the step's own changes out first: they are the step's.
WRITE_FOR_THEIR_CALLER = {"touch_ledger", "mark_stale", "mark_every_stage_stale"}


def updated_columns(statement: str) -> Optional[tuple[str, ...]]:
    """The columns an UPDATE of the batch peak table sets, None for any other
    statement."""
    match = UPDATE.match(statement)
    return tuple(sorted(ASSIGNED.findall(match[1]))) if match else None


def selects_whole_row(statement: str, columns: list[str]) -> bool:
    """Whether a SELECT asks for every column of the batch peak table."""
    words = statement.lstrip()
    if not words.startswith("SELECT"):
        return False
    asked = words.split("FROM", 1)[0]
    return all(re.search(rf"\bbatch_peak\.{c}\b", asked) for c in columns)


def caller() -> str:
    """The backend function that asked for the statement being executed.

    SQLAlchemy runs an async statement in a greenlet of its own, so the
    frames above it end at the greenlet's start; the coroutine that awaits it
    is on the parent greenlet's."""
    import greenlet

    here, frame = greenlet.getcurrent(), sys._getframe(1)
    while True:
        while frame is not None:
            path = frame.f_code.co_filename
            name = frame.f_code.co_qualname.replace(".<locals>", "")
            if (
                BACKEND in path
                and NOT_A_CALLER not in path
                and name not in WRITE_FOR_THEIR_CALLER
            ):
                return f"{Path(path).stem}.{name}"
            frame = frame.f_back
        here = here.parent
        if here is None:
            return "unknown"
        frame = here.gr_frame


class Touches:
    """The batch peak rows a run updates and the whole rows it selects, per
    span of ``perf.py``'s meter and calling function."""

    def __init__(self, columns: list[str], where: Any) -> None:
        self.columns = columns
        #: Names the span now running.
        self.where = where
        self.rows: dict[tuple, list[int]] = {}

    def count(self, statement: str, rows: int) -> None:
        columns = updated_columns(statement)
        if columns is not None:
            what = "update"
        elif selects_whole_row(statement, self.columns):
            what, columns = "select", ()
        else:
            return
        entry = self.rows.setdefault((what, self.where(), caller(), columns), [0, 0])
        entry[0] += 1
        entry[1] += max(rows, 0)

    def attach(self) -> None:
        from sqlalchemy import event
        from sqlalchemy.engine import Engine

        def after(conn, cursor, statement, parameters, context, executemany):
            # asyncpg leaves `rowcount` at -1 for a batch of updates, which
            # `count` takes as no rows. Each is by primary key, so the rows
            # given are the rows written.
            self.count(statement, len(parameters) if executemany else cursor.rowcount)

        event.listen(Engine, "after_cursor_execute", after)

    def listed(self) -> list[dict]:
        return [
            {
                "what": what,
                "stage": where,
                "caller": by,
                "columns": list(columns),
                "statements": n,
                "rows": rows,
            }
            for (what, where, by, columns), (n, rows) in self.rows.items()
        ]


def span_of(stack: list) -> str:
    """The stage a meter's open scopes are in, and whether its samples are
    being judged again; outside a stage, the step."""
    kinds = {scope.kind: scope.name for scope in stack}
    if "stage" in kinds:
        return kinds["stage"] + (", judging" if "judge_again" in kinds else "")
    return f"{kinds['step']}, outside a stage" if "step" in kinds else "outside"


async def touches(use: str, sample_batch_id: str, out: str) -> None:
    """One pass with the batch peak table's updates and whole-row selects
    counted: **Assign batch** from nothing (``whole``), every stage again on a
    consistent batch (``again``), or one arrival and its pass (``foldin``).

    The last two start from the ledger as it stands. Where the pass would fold
    every sample first they are refused before anything runs: that is
    ``whole``'s measurement under another name."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import perf

    from mascope_backend.api.new.peak_assignments.batch_stages import (
        STAGES,
        needs_fold,
    )
    from mascope_backend.db.models import BatchPeak

    await perf._start()
    if use != "whole" and (reasons := await needs_fold(sample_batch_id)):
        raise SystemExit(
            f"Not a measurement: the pass would fold every sample first "
            f"({', '.join(reasons)}). Run `touches whole` on the batch, then "
            f"`{use}`."
        )
    counted = Touches(
        [c.name for c in BatchPeak.__table__.columns],
        lambda: span_of(perf.METER.stack),
    )
    counted.attach()
    result = {
        "use": use,
        "n": await perf._batch_size(sample_batch_id),
        **perf._environment(),
    }
    if use == "foldin":
        result["sample"], result["landing"] = await perf.arrive(sample_batch_id)
    result["pass"] = await perf.run_pass(
        sample_batch_id,
        fold="always" if use == "whole" else "auto",
        from_stage=STAGES[0].stage.value if use == "again" else None,
    )
    perf.METER.stop_sampler()
    existed, _ = await perf.batch_peaks_now(sample_batch_id)
    result["batch_peaks"] = len(existed)
    result["touches"] = counted.listed()
    Path(out).write_text(json.dumps(result, indent=1, default=str))
    print(render_touches(result), flush=True)
    if why := perf.refusal(result):
        raise SystemExit(f"Not a measurement: {why}.")


def render_touches(result: dict) -> str:
    """Who updated the batch peaks, in the order the stages ran, and who
    selected whole rows of them, most statements first."""
    peaks = result["batch_peaks"]
    updates = [t for t in result["touches"] if t["what"] == "update"]
    selects = [t for t in result["touches"] if t["what"] == "select"]
    rows = sum(t["rows"] for t in updates)
    records_ = sum(t["rows"] for t in updates if "provenance" in t["columns"])
    lines = [
        f"**{result['use']}**, N = {result['n']}, commit `{result['commit']}`: "
        f"{_n(peaks)} batch peaks, {_n(rows)} row updates "
        f"({rows / peaks if peaks else 0:.1f} per batch peak), "
        f"{_n(records_)} of them writing `provenance`.",
        "",
        "| stage | function | statements | rows updated | per batch peak | writing `provenance` |",
        "| -- | -- | -- | -- | -- | -- |",
    ]
    merged: dict[tuple, list[int]] = {}
    for t in updates:
        entry = merged.setdefault((t["stage"], t["caller"]), [0, 0, 0])
        entry[0] += t["statements"]
        entry[1] += t["rows"]
        entry[2] += t["rows"] if "provenance" in t["columns"] else 0
    for (stage, by), (n, touched, wrote) in merged.items():
        each = f"{touched / peaks:.2f}" if peaks else "-"
        lines.append(
            f"| {stage} | `{by}` | {_n(n)} | {_n(touched)} | {each} | {_n(wrote)} |"
        )
    readers: dict[str, dict] = {}
    for t in selects:
        entry = readers.setdefault(t["caller"], {"n": 0, "rows": 0, "stages": {}})
        entry["n"] += t["statements"]
        entry["rows"] += t["rows"]
        entry["stages"][t["stage"]] = (
            entry["stages"].get(t["stage"], 0) + t["statements"]
        )
    lines += [
        "",
        f"Whole rows selected {_n(sum(r['n'] for r in readers.values()))} times, "
        f"{_n(sum(r['rows'] for r in readers.values()))} rows:",
        "",
        "| function | selects | rows | in |",
        "| -- | -- | -- | -- |",
    ]
    for by, r in sorted(readers.items(), key=lambda kv: (-kv[1]["n"], kv[0])):
        stages = ", ".join(f"{s} {_n(n)}" for s, n in r["stages"].items())
        lines.append(f"| `{by}` | {_n(r['n'])} | {_n(r['rows'])} | {stages} |")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("snapshot", help="read the env's database as it stands")
    p.add_argument("out")
    p.add_argument("--batch", help="a batch to count the samples and members of")
    p = sub.add_parser("table", help="print a snapshot's tables again")
    p.add_argument("out")
    p = sub.add_parser("diff", help="what was written between two snapshots")
    p.add_argument("before")
    p.add_argument("after")
    p = sub.add_parser("keys", help="rank the keys of one JSON column by bytes")
    p.add_argument("table")
    p.add_argument("column")
    p.add_argument("--path", default="", help="dotted keys to descend first")
    p = sub.add_parser("records", help="dump every batch peak's records")
    p.add_argument("batch")
    p.add_argument("out")
    p = sub.add_parser("moved", help="what differs between two dumps of the records")
    p.add_argument("before")
    p.add_argument("after")
    p = sub.add_parser(
        "touches", help="run a pass and count who writes and reads the batch peaks"
    )
    p.add_argument("use", choices=("whole", "again", "foldin", "table"))
    p.add_argument("batch", help="the batch; for `table`, a saved run to print again")
    p.add_argument("out", nargs="?")
    args = parser.parse_args(argv)

    if args.command == "moved":
        before, after = (
            json.loads(Path(f).read_text()) for f in (args.before, args.after)
        )
        if before["sample_batch_id"] != after["sample_batch_id"]:
            raise SystemExit("The two dumps are of different batches.")
        print(render_moved(moved(before, after)))
        return
    if args.command == "touches" and args.use == "table":
        print(render_touches(json.loads(Path(args.batch).read_text())))
        return
    if args.command == "table":
        print(render(json.loads(Path(args.out).read_text())))
        return
    if args.command == "diff":
        before, after = (
            json.loads(Path(f).read_text()) for f in (args.before, args.after)
        )
        if before["database"] != after["database"]:
            raise SystemExit("The two snapshots are of different databases.")
        print(render_difference(difference(before, after)))
        return
    if not os.environ.get("MASCOPE_ENV"):
        raise SystemExit("Set MASCOPE_ENV to the env to read.")
    if args.command == "keys":
        path = tuple(part for part in args.path.split(".") if part)
        rows = asyncio.run(keys(args.table, args.column, path))
        print(render_keys(rows, ".".join((f"{args.table}.{args.column}", *path))))
        return
    if args.command == "records":
        held = asyncio.run(records(args.batch))
        Path(args.out).write_text(json.dumps(held))
        print(f"{len(held['records'])} batch peaks")
        return
    if args.command == "touches":
        if not args.out:
            parser.error("touches needs OUT.json")
        os.environ.setdefault("MASCOPE_PEAK_ASSIGNMENT", "1")
        asyncio.run(touches(args.use, args.batch, args.out))
        return
    snap = asyncio.run(snapshot(args.batch))
    Path(args.out).write_text(json.dumps(snap, indent=1, default=str))
    print(render(snap))


if __name__ == "__main__":
    sys.exit(main())
