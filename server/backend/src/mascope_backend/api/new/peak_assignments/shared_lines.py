"""Second channels that are isotope lines of one other neutral (MAS-1494).

Two readings of one neutral through different channels support each other,
because one neutral explains both peaks where another answer needs a
coincidence for each. That fails where both peaks are isotope lines of the
same other neutral. Two neutrals of one mass, such as C7H12O8 and
hexamethylcyclotrisiloxane with one 30Si (0.0001 mDa apart), make ions of one
mass through every channel. So the second match follows from the first and is
no independent evidence.

There the two rows stop counting each other. The decision is made where the
readings have settled, before anything reads a row's channels
(``judging_loop.Judging.judge``), and written on each row
(``uncounted_partners.UNCOUNTED_PARTNERS``). The cross-channel pass, with its
same-ion question, the second-channel cap and the separated partners read it
there. It takes only what a row gets from its own neutral: a rival's
partners, the partner gate and the fragment claim read the whole ledger.

A line counts only where two readings of it agree: the absent-line reader
finds it on the peak (``tiering.ask_absent_line``), and the gate kept the
owner's line there in the frames the run measured
(``rival_set.RivalFrames.kept_lines``). Either alone also matches chance
peaks. Its likelihood is not asked: a blended silicon line is kept and scores
near 0 (MAS-1480). The owner may be at any tier. No threshold is added.

A partner that loses its support can be claimed as the owner's line
(``tiering.find_envelope_claims``), and the next round begins with no partner
to mark. So a round is handed the marks of the one before, and a row keeps
the record of a partner the run now reads as that same owner's line. A line
is no partner, so this only says why the channel is gone.

The same test says whose line a peak is when a committed row's own lines
are read (MAS-1518, :func:`line_owners`): a row's line found only on another
neutral's line cannot be read. It is asked in the caps, on the frames the
caps read, which take in the batch's held rivals (``given_rivals``).

The rule can understate a real compound that shares both peaks with another
one's lines: it loses that channel, and keeps any other support it has.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from itertools import permutations

from mascope_backend.api.new.peak_assignments.engine import (
    formula_identity,
    ion_identity,
)
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.rival_set import RivalFrames
from mascope_backend.api.new.peak_assignments.row_terms import (
    ROLE_ISO_CHILD,
    ROLE_M0,
)
from mascope_backend.api.new.peak_assignments.tiering import (
    LINE_FOUND,
    LineGate,
    ask_absent_line,
)
from mascope_backend.api.new.peak_assignments.uncounted_partners import (
    UNCOUNTED_PARTNERS,
)


#: The partners each marked row does not count, by the row's id and its
#: neutral's identity, so a row read as another neutral takes none of them.
Marks = dict[tuple[str, str], list[dict]]


class _OwnersLines:
    """The isotope lines of the ledger's neutrals, by the peak they are on:
    found by the absent-line reader and kept by the gate there. An owner is
    read once, and only when a peak the gate kept its line on is asked."""

    def __init__(
        self,
        m0: list[dict],
        frames: RivalFrames,
        read: Callable[[dict], dict | None],
    ):
        self._read = read
        self._kept = frames.kept_lines()
        self._found: dict[int, dict[str, str]] = {}
        self._by_ion: dict[tuple, list[dict]] = defaultdict(list)
        for row in m0:
            # A row that names no ion predicts no lines.
            ion = ion_identity(row.get("ion_formula"))
            if ion is not None:
                self._by_ion[ion].append(row)

    def _labels(self, owner: dict) -> dict[str, str]:
        """The owner's lines the reader finds: peak id -> the line's label."""
        if id(owner) not in self._found:
            record = self._read(owner) or {}
            self._found[id(owner)] = {
                str(line["peak_id"]): line["line"]
                for line in record.get("lines") or ()
                if line["state"] == LINE_FOUND
            }
        return self._found[id(owner)]

    def on(self, row: dict) -> dict[str, dict]:
        """The other neutrals whose line the row's peak is (:meth:`on_peak`)."""
        return self.on_peak(
            str(row.get("sample_peak_id")), formula_identity(row["assigned_formula"])
        )

    def on_peak(self, peak: str, own: str) -> dict[str, dict]:
        """The neutrals other than ``own`` whose line a peak is.

        :return: Neutral's identity -> the line, with its owner's row. Of two
            owners of one neutral, the first in the ledger.
        """
        lines: dict[str, dict] = {}
        for ion in self._kept.get(peak, ()):
            for owner in self._by_ion.get(ion, ()):
                neutral = formula_identity(owner["assigned_formula"])
                label = self._labels(owner).get(peak)
                if neutral == own or neutral in lines or label is None:
                    continue
                lines[neutral] = {
                    "label": label,
                    "owner": owner["assigned_formula"],
                    "owner_peak_assignment_id": str(owner["peak_assignment_id"]),
                    "owner_mz": owner.get("sample_peak_mz"),
                }
        return lines


def mark_shared_lines(
    assignments: list[dict],
    *,
    frames: RivalFrames | None,
    spectrum: SpectrumLines | None,
    gate: LineGate,
    notation_by_id: dict[str, str],
    resolution: Callable[[float], float] | None = None,
    artifact_peak_ids: frozenset[str] = frozenset(),
    given_channels: frozenset[str] = frozenset(),
    earlier: Mapping[tuple[str, str], list[dict]] | None = None,
) -> Marks:
    """Write on each row the partners it does not count, in place.

    :param assignments: Every row built for this sample, its readings settled.
    :param frames: The frames the run measured its readings in, which say
        which lines the gate kept; None marks nothing.
    :param spectrum: The sample's peaks; None marks nothing.
    :param gate: What the run asks its rows' lines at.
    :param notation_by_id: The run's mechanisms, by the id the rows carry.
    :param resolution: The file's resolving power as a function of m/z, or None.
    :param artifact_peak_ids: The peaks the artifact pre-pass claimed.
    :param given_channels: The channels a batch decision reads through that
        the sample's spectrum did not open (``ResolvedProfile.given_channels``):
        no partner of a row through the sample's own channels, so none it
        stops counting.
    :param earlier: The marks of the round before, whose partners this round
        may read as their owner's line.
    :return: This round's marks.
    """
    if frames is None or spectrum is None:
        return {}
    m0 = [
        row
        for row in assignments
        if row.get("role") == ROLE_M0 and row.get("assigned_formula")
    ]
    by_neutral: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for row in m0:
        channel = notation_by_id.get(str(row.get("ionization_mechanism_id")))
        if channel:
            by_neutral[formula_identity(row["assigned_formula"])].append((channel, row))

    owners = _OwnersLines(
        m0, frames, _reader(spectrum, gate, resolution, artifact_peak_ids)
    )
    marks: Marks = {}
    for neutral, readings in by_neutral.items():
        if len({channel for channel, _ in readings}) < 2:
            continue
        lines = {id(row): owners.on(row) for _, row in readings}
        entries: dict[int, list[dict]] = defaultdict(list)
        for (own, row), (via, partner) in permutations(readings, 2):
            if via == own or (via in given_channels and own not in given_channels):
                continue
            here, there = lines[id(row)], lines[id(partner)]
            shared = min(here.keys() & there.keys(), default=None)
            if shared is not None:
                entries[id(row)].append(
                    _entry(via, partner, here[shared], there[shared])
                )
        for _, row in readings:
            if entries[id(row)]:
                marks[str(row["peak_assignment_id"]), neutral] = entries[id(row)]
    by_id = {str(row.get("peak_assignment_id")): row for row in assignments}
    for key, before in (earlier or {}).items():
        claimed = [
            {**entry, "claimed": True} for entry in before if _is_claimed(entry, by_id)
        ]
        if claimed:
            marks[key] = marks.get(key, []) + claimed
    for row in m0:
        key = (
            str(row["peak_assignment_id"]),
            formula_identity(row["assigned_formula"]),
        )
        if key in marks:
            row.setdefault("provenance", {})[UNCOUNTED_PARTNERS] = marks[key]
    return marks


def _reader(
    spectrum: SpectrumLines,
    gate: LineGate,
    resolution: Callable[[float], float] | None,
    artifact_peak_ids: frozenset[str],
) -> Callable[[dict], dict | None]:
    """How an owner's lines are read: by the absent-line reader, on a copy,
    since the tiering pass asks the row itself and records it, and past no
    peak, so whose line a peak is never depends on whose line another is."""

    def read(owner: dict) -> dict | None:
        return ask_absent_line(
            {**owner, "provenance": {}},
            spectrum,
            gate,
            resolution=resolution,
            artifact_peak_ids=artifact_peak_ids,
        )[0]

    return read


def line_owners(
    assignments: list[dict],
    *,
    frames: RivalFrames | None,
    spectrum: SpectrumLines | None,
    gate: LineGate,
    resolution: Callable[[float], float] | None = None,
    artifact_peak_ids: frozenset[str] = frozenset(),
) -> Callable[[dict, str], dict | None] | None:
    """Whose isotope line a peak is, as a committed row's own lines ask it
    (MAS-1518, ``tiering.apply_tiering``).

    A row's line found on a peak that is a line of another committed neutral,
    by the test that stops a second channel counting here (:class:`_OwnersLines`:
    the reader finds the owner's line there and the gate kept it, the owner at
    any tier), is that neutral's evidence and not the row's. Not where the
    ledger commits the peak as an isotope of the row's own neutral: there the
    run read it as the row's.

    :param assignments: Every row of the sample, its readings settled.
    :param frames: The frames the run measured its readings in; None names no
        owner.
    :param spectrum: The sample's peaks; None names no owner.
    :param gate: What the run asks its rows' lines at.
    :param resolution: The file's resolving power as a function of m/z, or None.
    :param artifact_peak_ids: The peaks the artifact pre-pass claimed.
    :return: (row, peak id) -> the other neutral's line on the peak, with its
        owner (``label``, ``owner``, ``owner_peak_assignment_id``,
        ``owner_mz``), or None; None where nothing can name an owner.
    """
    if frames is None or spectrum is None:
        return None
    m0 = [
        row
        for row in assignments
        if row.get("role") == ROLE_M0 and row.get("assigned_formula")
    ]
    owners = _OwnersLines(
        m0, frames, _reader(spectrum, gate, resolution, artifact_peak_ids)
    )
    own_isotopes = {
        (str(row.get("sample_peak_id")), formula_identity(row["assigned_formula"]))
        for row in assignments
        if row.get("role") == ROLE_ISO_CHILD and row.get("assigned_formula")
    }

    def owner(row: dict, peak: str) -> dict | None:
        own = formula_identity(row["assigned_formula"])
        if (peak, own) in own_isotopes:
            return None
        return next(iter(owners.on_peak(peak, own).values()), None)

    return owner


def _is_claimed(entry: dict, by_id: Mapping[str, dict]) -> bool:
    """Whether a partner is now read as a line of the neutral whose line
    stopped it counting."""
    partner = by_id.get(entry["partner_peak_assignment_id"]) or {}
    return partner.get("role") == ROLE_ISO_CHILD and formula_identity(
        partner.get("assigned_formula")
    ) == formula_identity(entry["owner"])


def _entry(via: str, partner: dict, here: dict, there: dict) -> dict:
    """A partner a row does not count, as its record names it."""
    line = {key: value for key, value in here.items() if key != "owner"}
    partner_line = {key: value for key, value in there.items() if key != "owner"}
    return {
        "via": via,
        "partner_peak_assignment_id": str(partner["peak_assignment_id"]),
        "partner_mz": float(partner.get("sample_peak_mz") or 0.0),
        "owner": here["owner"],
        "line": line,
        "partner_line": partner_line,
    }
