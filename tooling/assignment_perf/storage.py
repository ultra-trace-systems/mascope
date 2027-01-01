"""What peak assignment keeps on disk, and what a pass writes to get there.

``perf.py`` beside this file times a pass; this reads the database it
leaves. Two questions, per table of the assignment ledger:

1. **What is stored**: the rows, the heap, each index with the scans it has
   served, the TOAST relation, and each column's stored bytes, with a JSON
   column's text length beside it and its top-level keys ranked by bytes.
2. **What a step wrote**: between two snapshots, the rows inserted, updated
   (and how many of those in place, "HOT") and deleted, the dead rows left
   behind, each table's growth, and the WAL the cluster wrote.

Everything is read from the env's own database through the backend's
engine, so it runs wherever ``perf.py`` does, and on a copy that holds
nothing but the runs being measured.

Usage (from a checkout, ``MASCOPE_ENV`` naming the env)::

    uv run python tooling/assignment_perf/storage.py snapshot OUT.json [--batch BATCH]
    uv run python tooling/assignment_perf/storage.py table OUT.json
    uv run python tooling/assignment_perf/storage.py diff BEFORE.json AFTER.json
    uv run python tooling/assignment_perf/storage.py keys TABLE COLUMN [--path a.b]

``README.md`` beside this file has the recipe.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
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
    args = parser.parse_args(argv)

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
    snap = asyncio.run(snapshot(args.batch))
    Path(args.out).write_text(json.dumps(snap, indent=1, default=str))
    print(render(snap))


if __name__ == "__main__":
    sys.exit(main())
