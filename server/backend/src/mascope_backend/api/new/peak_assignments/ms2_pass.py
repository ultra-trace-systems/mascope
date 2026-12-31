"""The MS2 pass: a sample's fragmentation spectra read over its ledger, and
what they say of each row's formula recorded on it.

The run's last pass before it keeps its rows, after the stages have settled
the ledger and the in-source fragment claim has taken its peaks
(``pipeline.ms2``). Design note ``docs/dev/ms2_analysis.md`` section 2.6,
decisions 4 and 5.

**The windows.** A sample's MS2 groups are the ones its file's MS2 store holds
for its polarity and window, which are the ones the group inventory lists for
it (``ms2.service.stored_groups``). A group's isolation window is its parent
peak's: the readings route reads every group of a parent peak together, one
spectrum per energy, so this pass reads each window once, under the key of
its widest group, the one whose window holds every centroid any of its groups
isolated. That read is the readings route's answer for that key, byte for
byte, and is cached in the store where the route caches it
(``ms2.service.read_group_window``): the two never disagree.

**Window ions are named, never guessed** (decision 4). A window's ions, each
once, in this order:

1. the ledger's assigned and candidate monoisotopic rows whose ion's exact m/z
   lies in the window (``ms2.readings.in_window``), assigned before
   candidate, brighter peak first;
2. the rivals the run could not separate from each such row's reading, which
   lie in the window: its rival set's unseparated rivals
   (``rival_set.RIVAL_SET``) and the formula search's grid rivals
   (``list_election.GRID_RIVALS``);
3. the batch's target ions that lie in the window.

The route's checks then apply as to ions a caller names: of two within the
reading tolerance of each other, aliases, the first is read and the other is
said as left out; and one of them must be the group's precursor, at its key.
A window with no such ion is not read. An ion the composition core cannot
read (an element it has no table for, a charge other than one) is no window
ion; a row of one says so.

**The record.** Each row a read window holds records, under
:data:`~.row_terms.MS2_KEY`, per window: its ion and the role the window gave
it (``target``, ``co_isolate``), or the ion it was read as an alias of; per
energy, the products its formula explains (count, and their share of the
spectrum's intensity after harmonic ghosts and side lobes), the diagnostic
ones among them (read by this formula and by no other ion of the window,
their formulas), and the named losses of its best readings; and the same of
each of its rivals the window holds, so both sides of a tie are on record.
The run records what it read (:func:`record_ms2_support`).

**What it moves.** Nothing (decision 5): no tier, no tie, no level. Support
is written first, and measured on a harness before it may break a tie
(MAS-392, MAS-393).

**No MS2, no trace.** A run on a sample whose file records no MS2, or which
holds no group, writes nothing here: its rows and its run record are byte for
byte what they were before this pass.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from sqlalchemy import select

from mascope_backend.api.new.ms2 import readings as ms2_readings
from mascope_backend.api.new.ms2 import service as ms2_service
from mascope_backend.api.new.ms2.schema import DEFAULT_NOISE_THRESHOLD
from mascope_backend.api.new.peak_assignments.list_election import GRID_RIVALS
from mascope_backend.api.new.peak_assignments.rival_set import RIVAL_SET
from mascope_backend.api.new.peak_assignments.row_terms import MS2_KEY, ROLE_M0
from mascope_backend.api.new.peak_assignments.tiers import (
    TIER_ASSIGNED,
    TIER_CANDIDATE,
    TIER_RANK,
)
from mascope_backend.db import (
    IonizationMechanism,
    TargetCollectionInSampleBatch,
    TargetCompoundInTargetCollection,
    TargetIon,
    async_session,
)
from mascope_backend.runtime import runtime
from mascope_signal.ms2_store import group_key
from mascope_tools.composition.ms2 import (
    CORE_VERSION,
    ROLE_FRAGMENT,
    format_ion,
    ion_mz,
    parse_ion,
)


#: The tiers whose rows name a window's ions.
WINDOW_TIERS = (TIER_ASSIGNED, TIER_CANDIDATE)

#: The S/N floor a window's spectra are read at: the readings route's default,
#: so a request that names the same ions is served the entry this pass cached.
NOISE_THRESHOLD = DEFAULT_NOISE_THRESHOLD

#: How long one window's read may take [s]: the readings route's limit.
WINDOW_TIMEOUT = ms2_service.DEFAULT_TIMEOUT

#: Why a group's window was not read: no row, rival or target ion of the
#: ledger and the batch lies in it; ions lie in it and none is its precursor,
#: at its key, which the route refuses as well; or the read failed (the run's
#: log says how).
REASON_NO_WINDOW_ION = "no_window_ion"
REASON_NO_TARGET = "no_target"
REASON_FAILED = "failed"
#: Why a row a window holds names no window ion: the core cannot read its ion.
REASON_UNREADABLE_ION = "unreadable_ion"


@dataclass
class _Row:
    """A ledger row that may name a window ion.

    :param row: The row, written in place.
    :param ion: Its ion as the core writes it; None when the core cannot read
        it, and ``note`` says why.
    :param mz: Its ion's exact m/z, or its peak's where the core cannot read
        the ion: the window it lies in either way.
    :param rivals: The rivals of its reading the core can read, in order.
    """

    row: dict
    ion: ms2_readings.NamedIon | None
    mz: float
    note: str | None = None
    rivals: list[ms2_readings.NamedIon] = field(default_factory=list)


def _named(text) -> ms2_readings.NamedIon | None:
    """An ion as the core writes it, or None for one it cannot read.

    Of the sample's polarity: a run's rows and their rivals are read through
    its mechanisms, and its batch's target ions are read so
    (:func:`batch_target_ions`).
    """
    try:
        counts, charge = parse_ion(text)
        ion = format_ion(counts, charge)
    except ValueError:
        return None
    return ms2_readings.NamedIon(ion, ion_mz(ion))


def _rival_ions(row: dict) -> list[str]:
    """The ions of the rivals the run could not separate from a row's
    reading: its rival set's unseparated ones, then the grid's, in order."""
    provenance = row.get("provenance") or {}
    rival_set = provenance.get(RIVAL_SET) or {}
    grid = provenance.get(GRID_RIVALS) or {}
    ions = [
        rival.get("ion_formula")
        for rival in rival_set.get("rivals") or ()
        if rival.get("unseparated")
    ]
    ions += [rival.get("ion_formula") for rival in grid.get("rivals") or ()]
    return [ion for ion in dict.fromkeys(ions) if ion]


def window_rows(rows: Iterable[dict]) -> list[_Row]:
    """The ledger's rows that name window ions, in the order they are named:
    assigned and candidate monoisotopic rows, assigned first, brighter peak
    first, then by peak id, each with the rivals of its reading. A row whose
    ion the core cannot read lies in a window by its peak's m/z, and names
    neither its ion nor its rivals."""
    chosen = [
        row
        for row in rows
        if row.get("role") == ROLE_M0
        and row.get("assigned_formula")
        and row.get("tier") in WINDOW_TIERS
    ]
    chosen.sort(
        key=lambda row: (
            -TIER_RANK[row["tier"]],
            -float(row.get("sample_peak_intensity") or 0.0),
            str(row.get("sample_peak_id")),
        )
    )
    out = []
    for row in chosen:
        text = row.get("ion_formula")
        ion = _named(text)
        if ion is None:
            # Nor its rivals, which only weigh against a reading it cannot
            # read
            out.append(
                _Row(
                    row,
                    None,
                    float(row.get("sample_peak_mz") or 0.0),
                    note=(
                        f"The composition core cannot read its ion {text!r}, so "
                        "it names no window ion."
                    ),
                )
            )
            continue
        rivals = [
            rival
            for rival in (_named(r) for r in _rival_ions(row))
            if rival is not None and rival.ion != ion.ion
        ]
        out.append(_Row(row, ion, ion.mz, rivals=rivals))
    return out


def named_ions(
    rows: Sequence[_Row],
    targets: Sequence[ms2_readings.NamedIon],
    key_mz: float,
    width: float | None,
) -> list[ms2_readings.NamedIon]:
    """A window's ions, each once: its rows' ions, their rivals', then the
    batch's target ions, of those that lie in it (the module's rules 1 to 3).

    :param rows: The rows, in the order they name ions (:func:`window_rows`).
    :param targets: The batch's target ions.
    :param key_mz: The window's parent peak m/z.
    :param width: The width it is drawn at, None for none.
    """
    candidates = [r.ion for r in rows if r.ion is not None]
    candidates += [rival for r in rows for rival in r.rivals]
    candidates += targets
    named: dict[str, ms2_readings.NamedIon] = {}
    for ion in candidates:
        if ms2_readings.in_window(ion.mz, key_mz, width):
            named.setdefault(ion.ion, ion)
    return list(named.values())


async def batch_target_ions(
    sample, mechanism_ids: Sequence[str]
) -> list[ms2_readings.NamedIon]:
    """The target ions of the sample's batch the core can read: those of its
    target collections, through the sample's mechanisms and of its polarity,
    as Stage A reads the library (``sample_inputs``), in formula order."""
    statement = (
        select(TargetIon.target_ion_formula)
        .join(
            IonizationMechanism,
            IonizationMechanism.ionization_mechanism_id
            == TargetIon.ionization_mechanism_id,
        )
        .join(
            TargetCompoundInTargetCollection,
            TargetCompoundInTargetCollection.target_compound_id
            == TargetIon.target_compound_id,
        )
        .join(
            TargetCollectionInSampleBatch,
            TargetCollectionInSampleBatch.target_collection_id
            == TargetCompoundInTargetCollection.target_collection_id,
        )
        .where(
            TargetCollectionInSampleBatch.sample_batch_id == sample.sample_batch_id,
            TargetIon.ionization_mechanism_id.in_(list(mechanism_ids)),
            IonizationMechanism.ionization_mechanism_polarity == sample.polarity,
        )
        .order_by(TargetIon.target_ion_formula)
    )
    async with async_session() as session:
        formulas = (await session.execute(statement)).scalars().all()
    # Each ion once: two compounds may share one, and two spellings read as one
    ions = (_named(formula) for formula in formulas)
    return list({ion.ion: ion for ion in ions if ion is not None}.values())


def _windows(groups: Sequence[dict]) -> list[tuple[dict, list[dict]]]:
    """The sample's windows, one per parent peak in the summary's order: the
    group it is read under, its widest (the first of equally wide ones), and
    every group of it."""
    by_parent: dict[float, list[dict]] = {}
    for group in groups:
        by_parent.setdefault(group["parent_peak_mz"], []).append(group)

    def width(group: dict) -> float:
        drawn = ms2_service.widest(group)
        return float("-inf") if drawn is None else drawn

    return [(max(members, key=width), members) for members in by_parent.values()]


def _share(intensity: float, tic: float) -> float | None:
    return round(intensity / tic, 4) if tic > 0 else None


def _energy(spectrum: dict, peaks: dict[int, list[dict]]) -> dict:
    """What one window ion's readings explain of one spectrum.

    Its products, the peaks it reads as fragments, each by its best reading
    (rank 1), and their share of the spectrum's intensity after harmonic
    ghosts and side lobes (``tic``); the diagnostic ones among them, which no
    other ion of the window reads (``n_parents`` 1), with their formulas in
    m/z order; and the named losses, those of the best readings whose every
    piece is a molecule of the core's library, with their pieces.

    :param spectrum: The spectrum, as the readings serve it.
    :param peaks: The ion's fragment readings in it, by peak.
    """
    best = {peak: min(rows, key=lambda r: r["rank"]) for peak, rows in peaks.items()}
    diagnostic = [r for r in best.values() if r["n_parents"] == 1]

    def intensity(readings: Iterable[dict]) -> float:
        return sum(r["intensity"] or 0.0 for r in readings)

    tic = spectrum["tic"]
    return {
        "group": spectrum["group"],
        "products": len(best),
        "products_share": _share(intensity(best.values()), tic),
        "diagnostic": len(diagnostic),
        "diagnostic_share": _share(intensity(diagnostic), tic),
        "diagnostic_products": [
            r["formula"] for r in sorted(diagnostic, key=lambda r: r["mz"])
        ],
        "losses": [
            {"loss": loss, "pieces": list(pieces)}
            for loss, pieces in sorted(
                {
                    (r["loss"], tuple(r["pieces"]))
                    for r in best.values()
                    if r["unnamed_pieces"] == 0
                }
            )
        ],
    }


def support(data: dict) -> dict[str, list[dict]]:
    """Per window ion read, what its readings explain of each spectrum of the
    window, in the window's order (:func:`_energy`).

    :param data: The window's readings, as the readings route serves them.
    """
    read = [ion["ion"] for ion in data["ions"]]
    out: dict[str, list[dict]] = {ion: [] for ion in read}
    for spectrum in data["spectra"]:
        by_ion: dict[str, dict[int, list[dict]]] = {ion: {} for ion in read}
        for reading in spectrum["readings"]:
            if reading["role"] == ROLE_FRAGMENT:
                by_ion[reading["window_ion"]].setdefault(reading["peak"], []).append(
                    reading
                )
        for ion in read:
            out[ion].append(_energy(spectrum, by_ion[ion]))
    return out


def _ion_entry(ion: str, data: dict, supported: dict[str, list[dict]]) -> dict:
    """One ion of a read window, as a row records it: the role the window
    gave it and its support, or the ion it was read as an alias of."""
    roles = {served["ion"]: served["role"] for served in data["ions"]}
    if ion in roles:
        return {"ion": ion, "role": roles[ion], "energies": supported[ion]}
    alias_of = next(
        (left["alias_of"] for left in data["left_out"] if left["ion"] == ion), None
    )
    return {"ion": ion, "role": None, "alias_of": alias_of}


@dataclass
class _Pass:
    """What the pass read of one sample, as it goes."""

    groups: int = 0
    groups_read: int = 0
    not_read: dict[str, list[str]] = field(default_factory=dict)
    windows_read: int = 0
    windows_cached: int = 0
    left_out: int = 0
    entries: dict[int, list[dict]] = field(default_factory=dict)

    def unread(self, members: Sequence[dict], reason: str) -> None:
        self.not_read.setdefault(reason, []).extend(
            group_key(g["parent_peak_mz"], g["activation"]) for g in members
        )

    def enter(self, row: _Row, entry: dict) -> None:
        self.entries.setdefault(id(row.row), []).append(entry)

    def record(self, rows: Sequence[_Row]) -> dict:
        """Write each row's entries on it, and say what the pass read."""
        written = unreadable = 0
        for r in rows:
            entries = self.entries.get(id(r.row))
            if not entries:
                continue
            provenance = r.row.get("provenance")
            if not isinstance(provenance, dict):
                provenance = r.row["provenance"] = {}
            provenance[MS2_KEY] = {
                "core_version": CORE_VERSION,
                "windows": entries,
            }
            written += any(e.get("read") for e in entries)
            unreadable += r.ion is None
        return {
            "core_version": CORE_VERSION,
            "noise_threshold": NOISE_THRESHOLD,
            "groups": self.groups,
            "groups_read": self.groups_read,
            "groups_not_read": {
                reason: len(keys) for reason, keys in sorted(self.not_read.items())
            },
            "not_read": dict(sorted(self.not_read.items())),
            "windows_read": self.windows_read,
            "windows_cached": self.windows_cached,
            "rows": written,
            "rows_unreadable": unreadable,
            "ions_left_out": self.left_out,
        }


async def _read_window(
    sample, held: ms2_service.SampleGroups, found: dict, named: list
) -> tuple[dict | None, bool, str | None, str | None]:
    """One window's readings, as the readings route reads them.

    :return: The readings and whether they were cached; or None, and why it
        was not read and the reason in words.
    """
    try:
        data, _source, cached = await asyncio.wait_for(
            ms2_service.read_group_window(
                sample,
                found,
                named,
                NOISE_THRESHOLD,
                store=held.store,
                raw=None,
                groups=held.groups,
                precursors=held.precursors,
            ),
            timeout=WINDOW_TIMEOUT,
        )
    except ms2_readings.IonRefused as refused:
        return None, False, REASON_NO_TARGET, str(refused)
    except Exception as error:  # noqa: BLE001 - a window not read leaves the run as it is
        runtime.logger.opt(exception=True).warning(
            f"The MS2 pass could not read the window of the group "
            f"{group_key(found['parent_peak_mz'], found['activation'])} of sample "
            f"'{sample.sample_item_name}'; its rows record no support from it"
        )
        return None, False, REASON_FAILED, f"The read failed: {type(error).__name__}."
    return data, cached, None, None


def _read_entry(
    r: _Row, key: str, data: dict, supported: dict[str, list[dict]], within
) -> dict:
    """What a row a read window holds records of it: its ion's support, and
    each of its rivals' the window holds."""
    return {
        "group": key,
        "read": True,
        **_ion_entry(r.ion.ion, data, supported),
        "rivals": [
            _ion_entry(rival.ion, data, supported)
            for rival in r.rivals
            if within(rival.mz)
        ],
    }


async def record_ms2_support(
    sample, rows: list[dict], mechanism_ids: Sequence[str]
) -> dict | None:
    """Read the sample's MS2 windows over its ledger, and record on each row
    a window holds what they say of its formula (the module's rules).

    :param sample: The sample.
    :param rows: The run's committed rows, written in place: each row a window
        holds gains its :data:`~.row_terms.MS2_KEY` record, and nothing else
        of any row changes.
    :param mechanism_ids: The sample's mechanisms, which its batch's target
        ions are read through.
    :return: What the run records under :data:`~.row_terms.MS2_KEY`: the
        groups the sample holds, those read, and those not read by why, with
        their keys (``not_read``); the windows read and those served from the
        store's cache; the rows given support, those whose ion the core cannot
        read, and the ions left out as aliases. A sample whose file's MS2 is
        not read says why under ``unread``, as does one whose groups could not
        be read (``failed``). None for a sample whose file records no MS2 or
        which holds no group: nothing is recorded.
    """
    try:
        held = await ms2_service.stored_groups(sample)
    except Exception as error:  # noqa: BLE001 - an MS2 store not read leaves the run as it is
        runtime.logger.opt(exception=True).warning(
            f"The MS2 pass could not read the MS2 groups of sample "
            f"'{sample.sample_item_name}'; its rows record no support"
        )
        return {
            **_Pass().record(()),
            "unread": {
                "reason": REASON_FAILED,
                "note": f"Its MS2 groups could not be read: {type(error).__name__}.",
            },
        }
    if held is None:
        return None
    if held.reason is not None:
        return {
            **_Pass().record(()),
            "unread": {"reason": held.reason, "note": held.note},
        }
    ledger = window_rows(rows)
    targets = await batch_target_ions(sample, mechanism_ids)
    state = _Pass(groups=len(held.groups))
    for found, members in _windows(held.groups):
        key_mz, width = found["parent_peak_mz"], ms2_service.widest(found)
        key = group_key(key_mz, found["activation"])

        def within(mz: float, key_mz=key_mz, width=width) -> bool:
            return ms2_readings.in_window(mz, key_mz, width)

        inside = [r for r in ledger if within(r.mz)]
        for r in inside:
            if r.ion is None:
                state.enter(
                    r,
                    {
                        "group": key,
                        "ion": r.row.get("ion_formula"),
                        "read": False,
                        "reason": REASON_UNREADABLE_ION,
                        "note": r.note,
                    },
                )
        named = named_ions(inside, targets, key_mz, width)
        if not named:
            state.unread(members, REASON_NO_WINDOW_ION)
            continue
        data, cached, reason, note = await _read_window(sample, held, found, named)
        readable = [r for r in inside if r.ion is not None]
        if data is None:
            state.unread(members, reason)
            for r in readable:
                state.enter(
                    r,
                    {
                        "group": key,
                        "ion": r.ion.ion,
                        "read": False,
                        "reason": reason,
                        "note": note,
                    },
                )
            continue
        state.windows_read += 1
        state.windows_cached += cached
        state.groups_read += len(members)
        state.left_out += len(data["left_out"])
        supported = support(data)
        for r in readable:
            state.enter(r, _read_entry(r, key, data, supported, within))
    summary = state.record(ledger)
    runtime.logger.info(
        f"Sample '{sample.sample_item_name}' MS2 pass: {summary['groups_read']} of "
        f"{summary['groups']} groups read in {summary['windows_read']} windows "
        f"({summary['windows_cached']} cached), {summary['rows']} rows given "
        f"support; not read: {summary['groups_not_read'] or 'none'}"
    )
    return summary
