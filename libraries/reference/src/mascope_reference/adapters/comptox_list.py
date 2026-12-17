"""US EPA CompTox Chemicals Dashboard lists, by name, for the name universe.

The lists peaky's universe counts or lifts on (``data/universe/sources.toml``
at ``v0.11.0b1``, its importer ``comptox_list``), each a source of its own:
``comptox-pestactives`` loads PESTACTIVES. They load universe-only
(``UNIVERSE_KIND``): their compounds count and name formulas in the name
universe (:mod:`mascope_reference.universe`) and are matched, listed and
targeted nowhere (decision MAS-1711).

A list is its members' DTXSIDs. The file is either peaky's membership input,
a CSV with a ``list`` and a ``dtxsid`` column holding every list, or one
list's export from the dashboard, whose rows are all that list's and carry a
``DTXSID`` column. Either way only the DTXSID is read: each member takes its
formula, InChIKey and preferred name from the loaded DSSTox export (the
``comptox`` source, ``resolve_by``), as peaky's build takes them from DSSTox.

US EPA data, tagged as the DSSTox export is (``public-domain``).
"""

from collections.abc import Iterator
from pathlib import Path

from mascope_reference.adapters._io import read_delimited
from mascope_reference.record import ReferenceRecord
from mascope_reference.schema import UNIVERSE_KIND
from mascope_reference.scope import UNBOUNDED


#: The CompTox lists the universe requires, by their dashboard names: those
#: peaky lifts on, then those it counts on.
COMPTOX_LISTS = (
    "PESTACTIVES",
    "ORGAPHOSPEST",
    "WIKIINSECTICIDES",
    "PYRETHROIDS",
    "EPAHAPS",
    "NATADB",
    "MMDBAMBAIR",
    "TRIRELEASE",
    "TIRECRUMB",
    "ARTICLE95",
    "ANITMICROB2",
    "UBABIOCIDES",
    "FRFULLLIST",
    "FLAMERETARD",
    "PAHLIST",
    "MOTORFUELS",
    "THSMOKE",
    "MMDBINDOORAIR",
    "S13_EUCOSMETICS",
    "EPAPESTINERTFRAG",
    "FRAGRANCEBB",
    "WIKISOLVENTS",
    "C10CHLOROPARAFF",
    "PARISIII",
    "PFASSTRUCTV6",
    "EPAHFR",
    "PRODWATER",
    "NAPHTHA",
)


def comptox_list_source(list_name: str) -> str:
    """The source a CompTox list loads as: ``comptox-`` and its name in lower
    case, ``_`` written ``-`` (``S13_EUCOSMETICS`` is ``comptox-s13-eucosmetics``).
    """
    return "comptox-" + list_name.lower().replace("_", "-")


def _cell(row: dict[str, str], column: str) -> str | None:
    """A row's value under a column named in any case, or None."""
    for key, value in row.items():
        if key.lower() == column:
            return value
    return None


class CompToxListAdapter:
    """One CompTox list's members, by DTXSID, universe-only.

    :param list_name: The list's name on the dashboard, e.g. ``PESTACTIVES``.
    """

    kind = UNIVERSE_KIND
    license = "public-domain"
    known_window = UNBOUNDED
    #: The source whose active load gives each member its formula, key and name.
    resolve_by = "comptox"

    def __init__(self, list_name: str) -> None:
        self.list_name = list_name
        self.name = comptox_list_source(list_name)

    def parse(self, path: Path) -> Iterator[ReferenceRecord]:
        """The list's members, each DTXSID once; with no formula of their own
        until ingest resolves them.

        :param path: A CSV with a ``dtxsid`` column, and a ``list`` column where
            it holds more than one list (case aside in both names and values).
        """
        seen: set[str] = set()
        for row in read_delimited(path, delimiter=","):
            listed = _cell(row, "list")
            if listed is not None and listed.strip().upper() != self.list_name:
                continue
            dtxsid = (_cell(row, "dtxsid") or "").strip()
            if not dtxsid or dtxsid in seen:
                continue
            seen.add(dtxsid)
            yield ReferenceRecord(
                formula="",
                source=self.name,
                source_native_id=dtxsid,
                xrefs={"dtxsid": dtxsid},
                license=self.license,
            )


__all__ = ["COMPTOX_LISTS", "CompToxListAdapter", "comptox_list_source"]
