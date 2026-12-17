"""US EPA CPDat v4.0, the Chemicals and Products Database, for the name universe.

The chemicals of CPDat v4.0 count in the name universe (peaky's
``data/universe/sources.toml`` at ``v0.11.0b1``, its importer ``cpdat``). They
load universe-only (``UNIVERSE_KIND``): matched, listed and targeted nowhere
(decision MAS-1711).

A chemical is its DTXSID. The file is the release's zip as EPA publishes it
(``cpdat_v4.0.zip``), whose every table with a ``dtxsid`` column is read, or one
CSV with a ``dtxsid`` column, as peaky's input names it. Each DTXSID loads once,
and takes its formula, InChIKey and preferred name from the loaded DSSTox export
(the ``comptox`` source, ``resolve_by``); a row with no DTXSID is a mixture or a
name EPA did not curate, and is passed over, as peaky passes it.

CC0: the release's record on EPA's figshare, DOI 10.23645/epacomptox.5352997.
"""

import csv
import io
import zipfile
from collections.abc import Iterator
from pathlib import Path

from mascope_reference.adapters._io import _open_text
from mascope_reference.record import ReferenceRecord
from mascope_reference.schema import UNIVERSE_KIND
from mascope_reference.scope import UNBOUNDED


#: The release the source row cites.
CPDAT_REFERENCE = {
    "citation": (
        "US EPA, The Chemical and Products Database (CPDat) v4.0, EPA figshare, 2025."
    ),
    "doi": "10.23645/epacomptox.5352997",
}


def _dtxsids(handle) -> Iterator[str]:
    """The DTXSIDs of one CSV's ``dtxsid`` column, none for a table without one."""
    reader = csv.reader(handle)
    header = next(reader, None) or []
    columns = [cell.strip().strip("﻿").lower() for cell in header]
    if "dtxsid" not in columns:
        return
    index = columns.index("dtxsid")
    for row in reader:
        if len(row) > index and row[index].strip():
            yield row[index].strip()


def _release_dtxsids(path: Path) -> Iterator[str]:
    """Every DTXSID a release zip's tables name, a CSV member at a time."""
    with zipfile.ZipFile(path) as archive:
        for member in sorted(archive.namelist()):
            if not member.lower().endswith(".csv"):
                continue
            with archive.open(member) as raw:
                text = io.TextIOWrapper(
                    raw, encoding="utf-8-sig", errors="replace", newline=""
                )
                yield from _dtxsids(text)


class CpdatAdapter:
    """CPDat v4.0's chemicals, by DTXSID, universe-only."""

    name = "cpdat"
    kind = UNIVERSE_KIND
    license = "CC0"
    known_window = UNBOUNDED
    #: The source whose active load gives each chemical its formula, key and name.
    resolve_by = "comptox"

    def citations(self, path: Path) -> tuple[dict, ...]:
        """The release the source row cites."""
        return (dict(CPDAT_REFERENCE),)

    def parse(self, path: Path) -> Iterator[ReferenceRecord]:
        """Each DTXSID once, with no formula of its own until ingest resolves it.

        :param path: The release zip, or a CSV (optionally ``.gz``) with a
            ``dtxsid`` column.
        """
        if zipfile.is_zipfile(path):
            found = _release_dtxsids(path)
        else:
            handle = _open_text(path)
            found = _closing(handle, _dtxsids(handle))
        seen: set[str] = set()
        for dtxsid in found:
            if dtxsid in seen:
                continue
            seen.add(dtxsid)
            yield ReferenceRecord(
                formula="",
                source=self.name,
                source_native_id=dtxsid,
                xrefs={"dtxsid": dtxsid},
                license=self.license,
            )


def _closing(handle, items: Iterator[str]) -> Iterator[str]:
    """``items``, closing ``handle`` once they are read."""
    with handle:
        yield from items


__all__ = ["CPDAT_REFERENCE", "CpdatAdapter"]
