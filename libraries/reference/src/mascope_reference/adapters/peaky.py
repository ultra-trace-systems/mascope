"""Two sources of the name universe that come from peaky itself.

Both load universe-only (``UNIVERSE_KIND``): they count and name formulas in
the name universe (:mod:`mascope_reference.universe`) and are matched, listed
and targeted nowhere (decision MAS-1711). Mascope runs no peaky code
(decision 40): each reads a file peaky makes or ships.

- **peaky's pass-0 registry** (``peaky-registry``, role ``lift``). The registry
  is peaky's code, so its one file form is a built universe bundle: the
  ``members.csv.gz`` that ``peaky universe build`` writes, whose rows of source
  ``registry`` are its entries, radicals already left out. An overlay with no
  inputs builds one. Each entry keeps its scope (a compound, a generic label,
  an expert one, a class tag) for the universe to read, its label as its name,
  and its DTXSID where the bundle resolved one. Apache-2.0, as peaky is.
- **Kang 2024 monoterpene HOM** (``monoterpene-hom-kang2024``, role
  ``record``, formula only). Peaky's snapshot of the HOM peak lists of Kang's
  thesis, ``peaky/data/peaklists/monoterpene_hom_kang2024.json`` in peaky's
  repository, a schema 1 list file. Every formula loads once, the radicals
  too, as peaky's formula-only import keeps them. CC BY 4.0, as the thesis is.
"""

from collections.abc import Iterator
from pathlib import Path

from mascope_reference.adapters._io import read_delimited
from mascope_reference.adapters.peaklist import list_citations
from mascope_reference.peaklist import PeakListError, read_peak_list
from mascope_reference.record import ReferenceRecord
from mascope_reference.schema import UNIVERSE_KIND
from mascope_reference.scope import UNBOUNDED
from mascope_reference.universe_roles import ENTRY_SCOPE_XREF


#: The scope a registry entry takes where the bundle names none.
_DEFAULT_SCOPE = "compound"

#: The id of peaky's Kang 2024 snapshot.
KANG2024_LIST_ID = "monoterpene_hom_kang2024"


class PeakyRegistryAdapter:
    """peaky's pass-0 registry, from a universe bundle's members table."""

    name = "peaky-registry"
    kind = UNIVERSE_KIND
    license = "Apache-2.0"
    known_window = UNBOUNDED
    #: The registry's source id in a bundle's members table.
    peaky_source = "registry"

    def parse(self, path: Path) -> Iterator[ReferenceRecord]:
        """The registry's entries: a member row of source ``registry`` each.

        :param path: A bundle's ``members.csv.gz`` (or the table unpacked).
        """
        seen: set[str] = set()
        for row in read_delimited(path, delimiter=","):
            if row.get("source_id") != self.peaky_source:
                continue
            entry = row.get("entry_id")
            formula = row.get("formula")
            if not entry or not formula or entry in seen:
                continue
            seen.add(entry)
            xrefs = {ENTRY_SCOPE_XREF: row.get("scope") or _DEFAULT_SCOPE}
            if row.get("dtxsid"):
                xrefs["dtxsid"] = row["dtxsid"]
            yield ReferenceRecord(
                formula=formula,
                name=row.get("name") or None,
                source=self.name,
                source_native_id=entry,
                xrefs=xrefs,
                license=self.license,
            )


class Kang2024Adapter:
    """Kang 2024 monoterpene HOM, peaky's snapshot, formulas only."""

    name = "monoterpene-hom-kang2024"
    kind = UNIVERSE_KIND
    license = "CC-BY-4.0"
    known_window = UNBOUNDED

    @staticmethod
    def _read(path: Path):
        peak_list = read_peak_list(path)
        if peak_list.id != KANG2024_LIST_ID:
            raise PeakListError(
                f"{Path(path).name} is the list '{peak_list.id}', not peaky's "
                f"Kang 2024 snapshot ('{KANG2024_LIST_ID}')"
            )
        return peak_list

    def citations(self, path: Path) -> tuple[dict, ...]:
        """The thesis the snapshot cites."""
        return list_citations(self._read(path))

    def parse(self, path: Path) -> Iterator[ReferenceRecord]:
        """Each formula of the snapshot once, its radicals included.

        :param path: ``monoterpene_hom_kang2024.json`` from peaky's repository.
        """
        seen: set[str] = set()
        for species in self._read(path).species:
            if species.formula in seen:
                continue
            seen.add(species.formula)
            yield ReferenceRecord(
                formula=species.formula,
                source=self.name,
                source_native_id=species.formula,
                license=self.license,
            )


__all__ = ["KANG2024_LIST_ID", "Kang2024Adapter", "PeakyRegistryAdapter"]
