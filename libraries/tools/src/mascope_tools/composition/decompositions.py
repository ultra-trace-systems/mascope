"""The split's decompositions: every reading of an ion over the reference's grid.

An ion established by its mass and lines can still be several neutrals: X
through one channel is the same ion as X' through another. The reference
engine's level rules (peaky's evidence-level contract, §6, at ``v0.11.0b1``)
ask whether the committed neutral and channel are the only plausible split of
the ion, and read them off the ion's *decompositions*: the neutral each channel
of a fixed grid leaves of it, each judged plausible or not. This module
enumerates them, as facts with no verdict on the split itself
(``docs/dev/assignment_levels.md``, "The fact map", step 2):

- **The grid** (§6.1): the reagent profile's own channels as the reference
  lists them (:data:`PROFILE_CHANNELS`), every channel the run committed a
  reading through, ``[M+NH4]+`` beside ``[M+H]+``, and the
  reading's own channel, less the ion-only ones (:data:`ION_ONLY_CHANNELS`)
  and less the **locked side channels** (:data:`LOCKED_CHANNELS`): formate,
  acetate, CO3-, O2-, O3-, NH4+ (but on a uronium run, whose own channel it
  is), Na+ and chloride. The readings a locked channel alone would give are
  enumerated apart, so a reader can say where one would open a pinned split.
  The profile's ``secondary_adducts`` join the grid only where the run
  committed through them, as any channel does.
- **A plausible decomposition** (§6.2): counts of at least 0 and not empty, no
  labelled reagent atom, an integer DBE of at least 0 under Senior's cap and
  the oxygen cap, and every element inside the run's element space. The first
  test a reading fails is named (``TEST_*``).
- **The context window** (§6.3): a reading that passes every test above but
  lies outside the context's H/C, O/C, N/C or DBE/C window is recorded with
  the windows it is outside, and, for a reading other than the committed one,
  which of the contract's two cases it is: :data:`WINDOW_ISOBAR` where it is X
  plus a reagent molecule through a channel without it (the committed ion a
  reagent cluster of X), :data:`WINDOW_ONLY` otherwise.

Written from the contract, not ported; the tests and their order are its
(``plausible_neutral``), the formulas are Mascope's own (DBE from
:func:`heuristic_filter.effective_counts`, the windows from
:func:`heuristic_filter.context_window_plausibility`). What the contract reads
of the decompositions - the amine gate, the label's pin, the rule order of
§6.4 - is the level's, and not here.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from mascope_tools.composition.custom_elements import CUSTOM_ELEMENTS
from mascope_tools.composition.heuristic_filter import (
    context_window_plausibility,
    effective_counts,
)
from mascope_tools.composition.profiles import (
    UR,
    ReagentProfile,
    get_chemistry_context,
    parse_element_ranges,
)
from mascope_tools.composition.utils import (
    ion_counts,
    ion_identity,
    neutral_counts,
    parse_composition,
    parse_ionization,
    to_hill_order,
)


__all__ = [
    "ION_ONLY_CHANNELS",
    "LOCKED_CHANNELS",
    "PROFILE_CHANNELS",
    "REAGENT_MOLECULES",
    "TEST_DBE_NEGATIVE",
    "TEST_ELEMENT_SPACE",
    "TEST_EMPTY",
    "TEST_LABELLED_ATOM",
    "TEST_NEGATIVE_COUNT",
    "TEST_ODD_ELECTRON",
    "TEST_OXYGEN_CAP",
    "TEST_SENIOR_CAP",
    "VALENCE_TESTS",
    "WINDOW_ISOBAR",
    "WINDOW_ONLY",
    "SplitSpace",
    "decompositions",
    "failed_test",
    "is_ion_only",
    "locked_channel",
    "profile_channels",
    "reagent_isobar",
    "same_channel",
    "split_grid",
    "valence_test",
    "windows_outside",
]


# --- The tests of a plausible decomposition, in the contract's order (§6.2) ---

#: A count of the neutral goes below zero: the channel adds more of an element
#: than the ion holds.
TEST_NEGATIVE_COUNT = "negative_count"
#: The channel leaves nothing of the ion.
TEST_EMPTY = "empty"
#: The neutral carries the labelled reagent's atom (``^N``).
TEST_LABELLED_ATOM = "labelled_atom"
#: DBE below zero: more atoms than can be bonded.
TEST_DBE_NEGATIVE = "dbe_negative"
#: A half-integer DBE: an odd-electron neutral, which the closed-shell grid
#: does not hold.
TEST_ODD_ELECTRON = "odd_electron"
#: DBE over Senior's cap, C + Si + N/2 + 1.
TEST_SENIOR_CAP = "senior_cap"
#: The tests only a neutral that is no closed-shell molecule fails
#: (:func:`valence_test`).
VALENCE_TESTS = frozenset({TEST_DBE_NEGATIVE, TEST_ODD_ELECTRON, TEST_SENIOR_CAP})
#: More oxygens than the skeleton bonds: O over 2 (C + N + S + P) + 4.
TEST_OXYGEN_CAP = "oxygen_cap"
#: An element outside the run's element space, or a count outside its range.
TEST_ELEMENT_SPACE = "element_space"

# --- The context window's verdicts (§6.3) -------------------------------------

#: A reading outside only the context window that is the X + reagent isobar of
#: the committed reading: the window does not exclude it, and the split is open.
WINDOW_ISOBAR = "window_isobar"
#: A reading outside only the context window that is not that isobar: the
#: window alone keeps it out, and a split it leaves pinned says so.
WINDOW_ONLY = "window_only"

#: The locked side channels (§6.1), by the name the contract gives each, keyed
#: by the channel's notation; a channel is matched by what it adds and its
#: charge (:func:`locked_channel`), so another spelling of one is the same.
LOCKED_CHANNELS: dict[str, str] = {
    "[M+HCOO]-": "formate",
    "[M+CH3COO]-": "acetate",
    "[M+CO3]-": "CO3-",
    "[M+O2]-": "O2-",
    "[M+O3]-": "O3-",
    "[M+Cl]-": "chloride",
    "[M+NH4]+": "NH4+",
    "[M+Na]+": "Na+",
}

#: The channel NH4+ is the reagent's own on a uronium run, where it stays in
#: the grid (§6.1).
_NH4 = "NH4+"

#: The channels that read the ion only, whose decomposition is no split of a
#: neutral (§3.2): an electron attached (``[M]-.``) and the acid cluster
#: (``[M+HNO3+NO3]-``, the organonitrate and its nitric-acid cluster one ion).
ION_ONLY_CHANNELS: tuple[str, ...] = ("[M]-.", "[M+HNO3+NO3]-")

#: The reagent molecules R of the X + reagent isobar (§6.3), by polarity: the
#: committed ion a reagent cluster of X, and the reading X + R through a channel
#: that adds R less. Keyed by polarity as the contract lists them.
REAGENT_MOLECULES: dict[str, dict[str, dict[str, int]]] = {
    "+": {"urea": {"C": 1, "H": 4, "N": 2, "O": 1}},
    "-": {
        "HNO3": {"H": 1, "N": 1, "O": 3},
        "H^NO3": {"H": 1, "^N": 1, "O": 3},
        "HBr": {"H": 1, "Br": 1},
    },
}


#: The reagent profiles' own channels, the profile's part of the grid (§6.1),
#: as the reference engine lists them: each profile's ``adducts`` in peaky's
#: ``chem/profiles.py`` at ``v0.11.0b1``, keyed by the Mascope profile of the
#: same source and spelled as Mascope stores a mechanism. Not the profile's
#: ``detection``, the fingerprint that names a mode's reagent: on nitrate,
#: bromide, iodide and uronium that is the cluster alone, and the grid holds
#: ``[M-H]-`` (``[M+H]+``) beside it whether or not the run committed a reading
#: through it. Iodide's ``[M-H+I2]-`` is left out: it adds and removes a proton,
#: which Mascope's notation refuses, so nothing can read it. A profile peaky
#: has no counterpart of (the electrospray ones, the negative charge-transfer
#: source) gives its ``detection`` (:func:`profile_channels`).
PROFILE_CHANNELS: dict[str, tuple[str, ...]] = {
    "NO3": ("[M+NO3]-", "[M-H]-"),
    "NO3_15N": ("[M+^NO3]-", "[M-H]-"),
    "BR": ("[M+Br]-", "[M-H]-", "[M+Br+HBr]-"),
    "IODIDE": ("[M+I]-", "[M-H]-", "[M+I2]-"),
    "UR": ("[M+H]+", "[M+CH4N2O+H]+"),
    "EASYIC_POS": ("[M]+.", "[M-H]+", "[M-CH3]+", "[M+H]+"),
}


def profile_channels(profile: ReagentProfile | None) -> list[str]:
    """A reagent profile's own channels, the profile's part of the grid
    (:data:`PROFILE_CHANNELS`, else its ``detection``); none for no profile."""
    if profile is None:
        return []
    return list(PROFILE_CHANNELS.get(profile.name, profile.detection))


@dataclass(frozen=True)
class _Channel:
    """A channel, parsed once: its notation, charge, and what it adds."""

    notation: str
    charge: int
    multimer: int
    #: What the channel adds to the neutral, per element (negative: removes).
    adds: tuple[tuple[str, int], ...]
    mechanism: Any

    @property
    def key(self) -> tuple:
        """The channel whatever its spelling: the same addition and charge."""
        return (self.charge, self.multimer, self.adds)


@lru_cache(maxsize=512)
def _channel(notation: str | None) -> _Channel | None:
    """A channel parsed, or None for one nothing can read."""
    if not notation:
        return None
    try:
        mechanism = parse_ionization(str(notation))
        # What the channel makes of no neutral: its species, less its loss.
        adds = tuple(sorted(ion_counts({}, mechanism).items()))
    except Exception:  # noqa: BLE001 - a channel nobody can parse reads nothing
        return None
    return _Channel(
        notation=str(notation),
        charge=mechanism.charge,
        multimer=mechanism.multimer,
        adds=adds,
        mechanism=mechanism,
    )


@lru_cache(maxsize=1)
def _keys() -> tuple[dict[tuple, str], frozenset[tuple]]:
    """The locked channels by their key, and the ion-only channels' keys."""
    locked = {}
    for notation, name in LOCKED_CHANNELS.items():
        channel = _channel(notation)
        if channel is not None:
            locked[channel.key] = name
    ion_only = frozenset(
        channel.key
        for channel in map(_channel, ION_ONLY_CHANNELS)
        if channel is not None
    )
    return locked, ion_only


def locked_channel(notation: str | None, *, uronium: bool = False) -> str | None:
    """The locked side channel a channel is, by the contract's name, or None.

    :param notation: The channel.
    :param uronium: Whether the run's reagent is uronium, whose own channel
        NH4+ is: there it is not locked.
    """
    channel = _channel(notation)
    if channel is None:
        return None
    name = _keys()[0].get(channel.key)
    if name == _NH4 and uronium:
        return None
    return name


def is_ion_only(notation: str | None) -> bool:
    """Whether a channel reads the ion only (:data:`ION_ONLY_CHANNELS`)."""
    channel = _channel(notation)
    return channel is not None and channel.key in _keys()[1]


def is_uronium(profile: ReagentProfile | None) -> bool:
    """Whether a run's reagent is uronium, whose own channel NH4+ is."""
    return profile is not None and profile.reagent_formula == UR.reagent_formula


def split_grid(
    profile_channels: Iterable[str],
    committed_channels: Iterable[str],
    own: str | None,
    *,
    uronium: bool = False,
) -> tuple[list[str], list[str]]:
    """The grid a reading's ion is decomposed over, and the locked channels.

    :param profile_channels: The reagent profile's own channels
        (:func:`profile_channels`).
    :param committed_channels: Every channel the run committed a reading
        through.
    :param own: The reading's own channel.
    :param uronium: Whether the run's reagent is uronium (:func:`is_uronium`).
    :return: The grid's channels, each once whatever its spelling, in the
        order given (the profile's, the committed, ``[M+NH4]+`` beside
        ``[M+H]+``), the reading's own last where it is none of those, a
        locked one too; and the locked side channels of every polarity but
        the reading's own, which :func:`decompositions` reads apart.
    """
    asked = [*profile_channels, *committed_channels]
    if any(same_channel(channel, "[M+H]+") for channel in asked + [own]):
        asked.append("[M+NH4]+")
    ion_only = _keys()[1]
    grid: list[str] = []
    seen: set[tuple] = set()
    for notation in asked:
        channel = _channel(notation)
        if channel is None or channel.key in seen or channel.key in ion_only:
            continue
        if locked_channel(notation, uronium=uronium):
            continue
        seen.add(channel.key)
        grid.append(channel.notation)
    # The reading's own channel is read whatever it is: a locked one too.
    own_channel = _channel(own)
    if (
        own_channel is not None
        and own_channel.key not in seen
        and own_channel.key not in ion_only
    ):
        seen.add(own_channel.key)
        grid.append(own_channel.notation)
    locked = [
        notation
        for notation in LOCKED_CHANNELS
        if locked_channel(notation, uronium=uronium) is not None
        and _channel(notation).key not in seen
    ]
    return grid, locked


def same_channel(notation: str | None, other: str | None) -> bool:
    """Whether two notations are one channel: the same addition and charge,
    however each is spelled."""
    channel, wanted = _channel(notation), _channel(other)
    return channel is not None and wanted is not None and channel.key == wanted.key


def valence_test(counts: Mapping[str, int], *, radicals: bool = False) -> str | None:
    """The first valence test a neutral fails, of the three a plausible
    decomposition opens with after its counts (§6.2): DBE below zero, a
    half-integer DBE, DBE over Senior's cap; None where it passes them.

    :param counts: Plain elements' counts, each at least 0.
    :param radicals: Whether a half-integer DBE passes, the other two asked
        still: a reading's own neutral is not refused for being a radical.
    """
    _carbon, _hydrogen, dbe = effective_counts(dict(counts))
    if dbe < -1e-9:
        return TEST_DBE_NEGATIVE
    if not radicals and abs(dbe - round(dbe)) > 1e-9:
        return TEST_ODD_ELECTRON
    cap = counts.get("C", 0) + counts.get("Si", 0) + counts.get("N", 0) / 2.0 + 1.0
    if dbe > cap + 1e-9:
        return TEST_SENIOR_CAP
    return None


def failed_test(
    counts: Mapping[str, int], element_ranges: str, *, radicals: bool = False
) -> str | None:
    """The first test of a plausible decomposition a neutral fails (§6.2).

    :param counts: The neutral's element counts, a count below zero kept.
    :param element_ranges: The run's element space, in the
        ``element_count_ranges`` grammar.
    :param radicals: Whether a half-integer DBE passes (:func:`valence_test`).
    :return: The test's name (``TEST_*``), or None where it passes them all.
    """
    if any(count < 0 for count in counts.values()):
        return TEST_NEGATIVE_COUNT
    held = {element: count for element, count in counts.items() if count}
    if not held:
        return TEST_EMPTY
    if any(element in CUSTOM_ELEMENTS for element in held):
        return TEST_LABELLED_ATOM
    # A labelled atom has failed above, so the counts are plain elements.
    test = valence_test(held, radicals=radicals)
    if test is not None:
        return test
    nitrogen = held.get("N", 0)
    skeleton = sum(held.get(element, 0) for element in ("C", "S", "P")) + nitrogen
    if held.get("O", 0) > 2 * skeleton + 4:
        return TEST_OXYGEN_CAP
    ranges = parse_element_ranges(element_ranges)
    for element, count in held.items():
        bounds = ranges.get(element)
        if bounds is None or not bounds[0] <= count <= bounds[1]:
            return TEST_ELEMENT_SPACE
    for element, (low, _high) in ranges.items():
        if held.get(element, 0) < low:
            return TEST_ELEMENT_SPACE
    return None


#: The window ratios, in the order a record names them.
_RATIOS = ("H/C", "O/C", "N/C", "DBE/C")


def windows_outside(
    counts: Mapping[str, int],
    windows: Mapping[str, tuple[float, float]],
    nox_skeleton: bool = False,
) -> list[str]:
    """The context windows a neutral lies outside: none where it is inside.

    Inside as the context reads it (:func:`heuristic_filter.
    context_window_plausibility` at 1, its organonitrate skeleton read where
    the run reads one): each window is then asked alone, so the record names
    which. A neutral outside the windows as a whole that no window alone puts
    out - one under the context's carbon floor, read by its valence checks -
    names the windows together.

    :param counts: The neutral's element counts.
    :param windows: The context's ratio windows (``ChemistryContext.
        ratio_windows``).
    :param nox_skeleton: Whether the run reads the organonitrate skeleton.
    """
    held = dict(counts)
    if (
        not windows
        or context_window_plausibility(held, dict(windows), nox_skeleton) >= 1.0
    ):
        return []
    outside = [
        ratio
        for ratio in _RATIOS
        if ratio in windows
        and context_window_plausibility(held, {ratio: windows[ratio]}, nox_skeleton)
        < 1.0
    ]
    return outside or [ratio for ratio in _RATIOS if ratio in windows]


def reagent_isobar(own: str | None, reading: str | None, polarity: str) -> str | None:
    """The reagent molecule R where a reading is the X + R isobar of the
    committed one, or None (§6.3).

    The committed channel adds R more than the reading's: X clustered with the
    reagent is the same ion as X + R through the channel without it, the
    nitrate cluster of X and the deprotonated X + HNO3. The reverse, a reading
    that is X - R, is no isobar.

    :param own: The committed reading's channel.
    :param reading: The other reading's channel.
    :param polarity: The ion's polarity, ``"+"`` or ``"-"``.
    """
    committed, other = _channel(own), _channel(reading)
    if committed is None or other is None:
        return None
    adds = dict(committed.adds)
    for element, count in other.adds:
        adds[element] = adds.get(element, 0) - count
    difference = {element: count for element, count in adds.items() if count}
    for name, molecule in REAGENT_MOLECULES.get(polarity, {}).items():
        if difference == molecule:
            return name
    return None


@dataclass(frozen=True)
class SplitSpace:
    """What a run decomposes its ions in.

    :param element_ranges: The run's element space, the resolved grid
        (``ResolvedProfile.element_ranges``).
    :param windows: The context's ratio windows.
    :param nox_skeleton: Whether the run reads the organonitrate skeleton in
        the windows.
    :param profile: The reagent profile's name, for the record.
    :param context: The context's name, for the record.
    """

    element_ranges: str
    windows: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    nox_skeleton: bool = False
    profile: str | None = None
    context: str | None = None

    def to_json(self) -> dict:
        """The space as a record holds it: the context by its name, whose
        windows are a shipped preset's (:func:`from_json` reads them back)."""
        return {
            "profile": self.profile,
            "context": self.context,
            "element_ranges": self.element_ranges,
            "nox_skeleton": self.nox_skeleton,
        }

    @classmethod
    def from_json(cls, record: Any) -> SplitSpace | None:
        """A space a record holds, or None where it holds none. The windows
        are its context's; a context no preset names has none."""
        if not isinstance(record, dict) or not record.get("element_ranges"):
            return None
        name = record.get("context")
        try:
            windows = get_chemistry_context(str(name)).ratio_windows()
        except (KeyError, ValueError):
            windows = {}
        return cls(
            element_ranges=str(record["element_ranges"]),
            windows=windows,
            nox_skeleton=bool(record.get("nox_skeleton")),
            profile=record.get("profile"),
            context=name,
        )


def _ion(ion_formula: str | None) -> tuple[dict[str, int], int] | None:
    """An ion's element counts and signed charge, or None where it is unread."""
    identity = ion_identity(ion_formula)
    if not identity or identity[0] in ("", "()") or not identity[1]:
        return None
    try:
        counts = {
            element: count
            for element, count in parse_composition(identity[0]).items()
            if count
        }
    except Exception:  # noqa: BLE001 - an ion nobody can parse has no split
        return None
    signs = identity[1]
    charge = len(signs) if signs[0] == "+" else -len(signs)
    return (counts, charge) if counts else None


def _reading(
    ion: Mapping[str, int],
    channel: _Channel,
    space: SplitSpace,
) -> dict:
    """One decomposition: the neutral the channel leaves of the ion, judged."""
    counts = neutral_counts(ion, channel.mechanism)
    entry: dict[str, Any] = {"mechanism": channel.notation}
    if counts is None:
        # Not the channel's molecules: a multimer whose ion is no whole number
        # of copies of one neutral.
        entry.update(formula=None, plausible=False, fails=TEST_NEGATIVE_COUNT)
        return entry
    negative = any(count < 0 for count in counts.values())
    entry["formula"] = None if negative else to_hill_order(counts) or None
    test = failed_test(counts, space.element_ranges)
    entry["plausible"] = test is None
    if test is not None:
        entry["fails"] = test
        return entry
    outside = windows_outside(counts, space.windows, space.nox_skeleton)
    if outside:
        entry["outside"] = outside
    return entry


def decompositions(
    ion_formula: str | None,
    own: str | None,
    grid: Sequence[str],
    locked: Sequence[str],
    space: SplitSpace,
) -> dict:
    """Every reading of an ion over the grid, and over the locked channels apart.

    :param ion_formula: The ion, with its charge (``C10H16NO8-``).
    :param own: The committed reading's channel.
    :param grid: The grid (:func:`split_grid`).
    :param locked: The locked side channels (:func:`split_grid`).
    :param space: The run's element space and context windows.
    :return: The record (``readings``, ``locked``, ``ion_only``); a record with
        ``unread`` set where the ion's formula could not be read. Each reading
        names its ``formula`` (None where a count goes below zero), its
        ``mechanism``, whether it is ``plausible``, the test it ``fails``, the
        windows it lies ``outside``, its ``window`` verdict and the reagent
        molecule of an isobar (``reagent``), and the ``committed`` reading.
        The locked channels' readings are listed where they are plausible,
        each with the locked ``channel``'s name.
    """
    record: dict[str, Any] = {
        "ion": ion_formula,
        "channel": own,
        "grid": list(grid),
    }
    if is_ion_only(own):
        record["ion_only"] = True
    ion = _ion(ion_formula)
    if ion is None:
        record["unread"] = True
        return record
    counts, charge = ion
    polarity = "+" if charge > 0 else "-"
    own_channel = _channel(own)

    def read(notations: Iterable[str]) -> list[dict]:
        out = []
        for notation in notations:
            channel = _channel(notation)
            if channel is None or channel.charge != charge:
                continue
            entry = _reading(counts, channel, space)
            committed = own_channel is not None and channel.key == own_channel.key
            if committed:
                entry["committed"] = True
            elif entry.get("outside"):
                reagent = reagent_isobar(own, notation, polarity)
                entry["window"] = WINDOW_ISOBAR if reagent else WINDOW_ONLY
                if reagent:
                    entry["reagent"] = reagent
            out.append(entry)
        return out

    record["readings"] = read(grid)
    # A locked channel's reading opens a split only where it is plausible,
    # so only those are listed.
    record["locked"] = [
        {**entry, "channel": LOCKED_CHANNELS.get(notation, notation)}
        for notation in locked
        for entry in read([notation])
        if entry["plausible"]
    ]
    return record
