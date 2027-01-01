"""Reference-list adapter: one self-describing JSON list per file.

Reads the list format of :mod:`mascope_reference.peaklist` - schema 2, which
Mascope ships, and schema 1, the reference engine's own. A list is one source:
its ``id`` is the natural provenance name and its ``data_version`` the version,
which is how :func:`mascope_reference.seed.seed` loads a directory of them with
no flags, while ``mascope reference sync peaklist <file>`` loads one like any
other dump.

Each species becomes one record carrying only facts of its own - its name, and
its own DOI when the list compiles several papers. What belongs to the whole
list stays in the file: Stage A copies every identity, cross-references
included, into the provenance of each row whose formula it matches, so a list's
constants on every record would be written onto every matched peak of every
sample and read by nothing. The list's ``tags`` are the one exception, because
a row does read them: a compound the cyclic-siloxane list names says, on the
row, that the list reads it as background. A species' one-structure mark is
its own fact and rides on its record too (``xrefs.one_structure``, the work
that marks it as its formula's one plausible structure). No level reads it: the
identification level counts the structures a formula permits instead (2c).

A radical is held back unless the list says ``allow_radicals``, which a
schema 1 list cannot say.

A list is its own bound, so its source row is written unbounded, with the
allowance and the polarity its header names (:func:`list_scope`). The row also
records the publications the list comes from, its header's ``references``
(:func:`list_citations`), so a list loaded from a file of its own is cited as
a shipped one is, and where the list applies, its header's regimes and
``always_active`` (:func:`list_selection`).
"""

from collections.abc import Iterator
from pathlib import Path

from mascope_reference.peaklist import (
    ONE_STRUCTURE,
    PeakList,
    admitted_species,
    read_peak_list,
    recorded_reference,
)
from mascope_reference.record import ReferenceRecord
from mascope_reference.scope import POLARITIES, UNBOUNDED, SourceScope
from mascope_reference.selection import SourceSelection


def list_scope(peak_list: PeakList) -> SourceScope:
    """The scope a list's source row records: unbounded, as its header says.

    A list that says it was measured in both polarities, or says nothing, is
    recorded as both.

    :param peak_list: The list, read.
    :return: The scope.
    """
    return SourceScope(
        known_window=UNBOUNDED,
        allow_radicals=peak_list.allow_radicals,
        polarity=peak_list.polarity if peak_list.polarity in POLARITIES else None,
    )


def list_citations(peak_list: PeakList) -> tuple[dict, ...]:
    """The publications a list's source row records: its header's references.

    :param peak_list: The list, read.
    :return: Each reference as :func:`recorded_reference` keeps it, in the
        file's order; one that names no citation, DOI or ISBN is left out.
    """
    return tuple(
        reference
        for reference in map(recorded_reference, peak_list.references)
        if reference is not None
    )


def list_selection(peak_list: PeakList) -> SourceSelection:
    """Which samples a list's source row records read it: as its header says.

    :param peak_list: The list, read.
    :return: The regimes its ``applies_to_contexts`` names and its
        ``always_active``, each null where the header leaves it out.
    """
    return SourceSelection.declared(
        peak_list.applies_to_contexts, peak_list.always_active
    )


class PeakListAdapter:
    """Adapter for reference list files (JSON, schema 1 or 2)."""

    name = "peaklist"
    #: For a list that names no licence of its own, which only schema 1 can do.
    license = "custom"
    known_window = UNBOUNDED

    def __init__(self, license: str | None = None) -> None:
        """:param license: The licence of the source row an ingest records;
        :func:`mascope_reference.seed.seed` passes the list's own."""
        if license is not None:
            self.license = license

    def scope(self, path: Path) -> SourceScope:
        """What a load of this list file writes on its source row."""
        return list_scope(read_peak_list(path))

    def citations(self, path: Path) -> tuple[dict, ...]:
        """The publications a load of this list file records on its source row."""
        return list_citations(read_peak_list(path))

    def selection(self, path: Path) -> SourceSelection:
        """Which samples a load of this list file records read it."""
        return list_selection(read_peak_list(path))

    def parse(self, path: Path) -> Iterator[ReferenceRecord]:
        peak_list = read_peak_list(path)
        license_tag = peak_list.license or self.license
        for species in admitted_species(peak_list):
            xrefs: dict = {}
            if species.reference:
                xrefs["reference"] = species.reference
            if peak_list.tags:
                xrefs["tags"] = list(peak_list.tags)
            mark = (
                recorded_reference(species.one_structure)
                if species.one_structure
                else None
            )
            if mark is not None:
                xrefs[ONE_STRUCTURE] = mark
            yield ReferenceRecord(
                formula=species.formula,
                name=species.name,
                source=self.name,
                # A list names each identity once - a formula repeats only as
                # isomers under different names - so formula and name together
                # identify the row within its source.
                source_native_id=(
                    species.formula
                    if species.name is None
                    else f"{species.formula} {species.name}"
                ),
                xrefs=xrefs,
                license=license_tag,
            )
