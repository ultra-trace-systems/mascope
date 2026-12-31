"""MS2 analysis service.

Provides MS2 data extraction and aggregation.

The MS2 reads - the summary, the averaged centroids, the fragment timeseries
and a group's scans - answer from the file's MS2 store when it has one
(:mod:`mascope_signal.ms2_store`), and from the raw file when it has none, and
each response says which in ``source`` (``"store"`` or ``"raw"``). A store's
groups are made at its own grouping tolerance, so a request at another one is
answered from them, and every response gives the tolerance its groups were
made at in ``parent_peak_tolerance``. The MS1 centroids are read from the raw
file's MS1 scans, as before.

Only a raw Orbitrap file is read (the MS2 design note's decision 7). A sample
of any other file, a TOF one, is answered as holding nothing, with the reason
``"unsupported"``: the summary in its ``data``, the other reads beside
``source``, where a sample that is read answers ``reason`` null.

The summary's groups are read from the group inventory where it can answer
for the sample (``source: "inventory"``, :mod:`.inventory`), which is also
what lists the groups of every sample of a batch in one query.

The isolation-window inventory (:func:`get_ms2_window`) lists, per group,
the sample's MS1 centroids in its isolation window beside the precursor the
store located for it.

The readings (:func:`get_ms2_readings`) read a group's window against the
ions a caller names, with the composition core (:mod:`.readings`), and cache
them in the file's MS2 store.

Compute functions (in mascope_signal) use asyncio.to_thread internally, so the
event loop is not blocked; however, each request still awaits the result
synchronously—long-running operations may exceed client-side timeouts.

A per-request ``timeout`` parameter (default 120 s) guards against indefinite
waits: if the computation exceeds the limit, the server responds with 504.
"""

import asyncio
import json
from dataclasses import dataclass
from typing import Literal

import numpy as np

import mascope_signal.compute as m_compute
from mascope_backend.api.controllers.sample.files.process.census import (
    holds_only_fragmentation_scans,
)
from mascope_backend.api.controllers.samples.lib.samples_fetch import fetch_sample
from mascope_backend.api.lib.api_features import api_controller
from mascope_backend.api.lib.exceptions.api_exceptions import (
    ApiException,
    NotFoundException,
)
from mascope_backend.api.new.ms2 import readings as ms2_readings
from mascope_backend.api.new.ms2.inventory import (
    batch_ms2_groups,
    sample_ms2_inventory,
)
from mascope_backend.method_keys import usable_streams
from mascope_backend.runtime import runtime
from mascope_file import io as m_io
from mascope_file.name import get_sample_file_type
from mascope_signal.ms2_store import LAYOUT as STORE_LAYOUT
from mascope_signal.ms2_store import (
    PRECURSOR_FIELDS,
    Ms2Store,
    group_key,
    holds_fragmentation,
    parse_group_key,
)
from mascope_signal.ms2_store import VERSION as STORE_VERSION
from mascope_thermo.thermo import NoScansFoundError, locate_precursors, ms2_summary
from mascope_tools.composition.ms2 import CORE_VERSION


DEFAULT_TIMEOUT = 120  # seconds

#: What ``source`` says of a response answered from the file's MS2 store.
SOURCE_STORE = "store"
#: What ``source`` says of a response read from the raw file.
SOURCE_RAW = "raw"
#: What ``source`` says of a summary whose groups are the group inventory's.
SOURCE_INVENTORY = "inventory"

#: Why a summary lists no group: a raw Orbitrap file whose sample holds none,
#: and a file whose MS2 scans are not read, which is any other (a TOF one).
REASON_NONE = "none"
REASON_UNSUPPORTED = "unsupported"
#: Why the isolation windows list no MS1 centroid: the sample has no MS1
#: scans, an acquisition of fragmentation scans alone.
REASON_NO_MS1_SCANS = "no_ms1_scans"
#: Why the engine's MS2 pass reads no group of a sample whose file's census
#: holds a fragmentation stream (:func:`stored_groups`): its file records no
#: MS2 store, converted before the store existed and not backfilled yet; its
#: store is of a layout or version this build does not read; its props record
#: one that cannot be opened; or the sample has no polarity, which the store
#: selects its groups by.
NO_STORE_NOT_WRITTEN = "not_written"
NO_STORE_OTHER_VERSION = "other_version"
NO_STORE_UNREADABLE = "unreadable"
NO_POLARITY = "no_polarity"
#: What a group's window says when there is none to draw.
NO_WIDTH_NOTE = (
    "Its scans store no isolation width and none was asked for, so its window "
    "lists the target alone."
)

#: A group's fields in the summary, as ``mascope_thermo.thermo.ms2_group_summary``
#: makes them.
_SUMMARY_GROUP_FIELDS = (
    "parent_peak_mz",
    "activation",
    "hcd_energy",
    "isolation_width",
    "isolation_widths",
    "scan_count",
    "t_min",
    "t_max",
)


async def _open_store(filename: str) -> Ms2Store | None:
    """The file's MS2 store, or None when the raw file is to be read."""
    return await asyncio.to_thread(Ms2Store.open, filename)


def ms2_group_key(parent_peak_mz: float, activation: str) -> str:
    """JSON key for one (parent peak, activation) MS2 group.

    ``"137.096@hcd40.00"``, mirroring the instrument's scan-filter notation, so
    the step a spectrum belongs to is readable straight off the key. Falls back
    to the bare m/z when the group spans every activation of its precursor, or
    the filter carried none.
    """
    return f"{parent_peak_mz}@{activation}" if activation else f"{parent_peak_mz}"


def _inventory_record(group: dict) -> dict:
    """A group of the inventory as the summary gives a group."""
    return {name: group[name] for name in _SUMMARY_GROUP_FIELDS}


async def _summary_from_inventory(sample, store: Ms2Store) -> dict | None:
    """The sample's summary with its groups read from the group inventory.

    Its groups are the inventory's, which are what the samples listing
    counts and the batch's groups list, and the rest of the summary - the
    scan counts and the one width every MS2 scan shares - is read from the
    store's scan index. None when the inventory cannot answer, and the store
    is read instead: a sample with no polarity, one whose window cuts a
    group, one that holds no group, and a file whose inventory does not list
    every group its store holds, or lists one it does not.
    """
    if sample.polarity not in ("+", "-"):
        return None
    groups, listed = await sample_ms2_inventory(sample)
    stored = {(group["polarity"], group["key"]) for group in store.attrs["groups"]}
    if not groups or listed != stored or not all(g["whole"] for g in groups):
        return None
    counts = await asyncio.to_thread(
        store.scan_counts, sample.t0, sample.t1, sample.polarity
    )
    return ms2_summary(
        [_inventory_record(group) for group in groups],
        counts[2],
        counts[0],
        counts[1],
        store.parent_peak_tolerance,
    )


async def _stored_spectra(
    sample, store: Ms2Store, by_activation: bool, parent_peak_mz: float | None = None
) -> tuple[dict, str] | None:
    """A sample's averaged MS2 spectra under the store's groups, on the
    file's calibrated axis, and where they were read.

    The store's own spectra (``"store"``) for a window that holds each of its
    groups whole; else the window's own scans of each of the store's groups,
    averaged from the raw file (``"raw"``). None for a sample with no
    polarity, which the store cannot select from.

    :param parent_peak_mz: Read no other parent peak's scans from the raw
        file: the store's own spectra are read whole, and cheaply.
    :raises NoScansFoundError: When the sample holds no MS2 scan.
    """

    def stored() -> dict | None:
        spectra = store.averaged_centroids(
            sample.t0, sample.t1, sample.polarity, by_activation=by_activation
        )
        if spectra is None:
            return None
        return m_compute.ms2_centroids_on_file_axis(sample.filename, spectra)

    spectra = await asyncio.to_thread(stored)
    if spectra is not None:
        return spectra, SOURCE_STORE
    scans = await asyncio.to_thread(
        store.window_scans,
        sample.t0,
        sample.t1,
        sample.polarity,
        by_activation=by_activation,
    )
    if scans is None:
        return None
    if parent_peak_mz is not None:
        scans = {key: n for key, n in scans.items() if key[0] == parent_peak_mz}
    # The window's own scans, read raw, under the store's groups
    spectra = await m_compute.get_orbi_ms2_centroids_of_scans(
        sample.filename, scans, ppm=store.ppm
    )
    return spectra, SOURCE_RAW


def _reads_raw_ms2(filename: str) -> bool:
    """Whether a file's MS2 scans can be read from its raw file: a raw
    Orbitrap file, kept beside its sample."""
    try:
        return get_sample_file_type(filename) == "orbi_raw"
    except ValueError:
        # Of no instrument class this can tell: not a raw Orbitrap file
        return False


async def _unsupported(filename: str) -> bool:
    """Whether a file is one whose scans these routes do not read: any but a
    raw Orbitrap file, whose reads would fail."""
    return not await asyncio.to_thread(_reads_raw_ms2, filename)


@api_controller()
async def get_ms2_summary(
    sample_item_id: str,
    parent_peak_tolerance: float = 0.001,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Retrieve MS2 summary for a sample.

    Returns parent peaks, HCD energy map, isolation widths, and scan counts.
    Each group carries its own ``isolation_width``, ``None`` when its scans do
    not share one, and ``isolation_widths``, every width its scans used with
    their scan counts (``[{"isolation_width": 1.0, "scan_count": 12}]``), so a
    group isolated at two widths answers both under its one key. The top-level
    ``isolation_width`` is ``None`` when the scans do not share one, as a
    targeted method's events may not.

    The groups are the group inventory's (``source: "inventory"``) for a
    sample whose window holds each of its groups whole, which is a sample of
    the whole acquisition; else the store's, else the raw file's.
    ``reason`` says why a summary lists no group: ``"none"`` for a raw
    Orbitrap file whose sample holds none, ``"unsupported"`` for a file whose
    MS2 scans Mascope does not read, which is any but a raw Orbitrap file (a
    TOF sample), and which answers with no scan counted; None when it lists
    some.

    :param sample_item_id: Unique identifier for the sample.
    :param parent_peak_tolerance: Tolerance in Da for merging duplicate parent peaks.
    :param timeout: Maximum seconds to wait for the computation.
    :return: Dictionary with MS2 summary data, ``source`` and the
        ``parent_peak_tolerance`` its groups were made at.
    """
    sample = await fetch_sample(sample_item_id)

    async def read() -> tuple[dict, str, float]:
        store = await _open_store(sample.filename)
        if store is not None:
            summary = await _summary_from_inventory(sample, store)
            if summary is not None:
                return summary, SOURCE_INVENTORY, store.parent_peak_tolerance
            summary = await asyncio.to_thread(
                store.summary, sample.t0, sample.t1, sample.polarity
            )
            if summary is not None:
                return summary, SOURCE_STORE, store.parent_peak_tolerance
        if not await asyncio.to_thread(_reads_raw_ms2, sample.filename):
            # Nothing to read: the inventory holds no group of such a file,
            # and its scans are not counted
            unsupported = ms2_summary([], [], 0, 0, parent_peak_tolerance)
            unsupported["ms1_scan_count"] = None
            unsupported["reason"] = REASON_UNSUPPORTED
            return unsupported, SOURCE_INVENTORY, parent_peak_tolerance
        summary = await m_compute.get_ms2_summary(
            sample.filename,
            t_min=sample.t0,
            t_max=sample.t1,
            polarity=sample.polarity,
            parent_peak_tolerance=parent_peak_tolerance,
        )
        return summary, SOURCE_RAW, parent_peak_tolerance

    try:
        summary, source, tolerance = await asyncio.wait_for(read(), timeout=timeout)
    except asyncio.TimeoutError:
        raise ApiException(
            f"MS2 summary timed out after {timeout}s for sample",
            f"asyncio.TimeoutError in get_ms2_summary (timeout={timeout}s)",
            504,
        )

    if "reason" not in summary:
        summary = {**summary, "reason": None if summary["groups"] else REASON_NONE}
    return {
        "message": f"MS2 summary for sample '{sample.sample_item_name}'.",
        "source": source,
        "parent_peak_tolerance": tolerance,
        "data": summary,
    }


@api_controller()
async def get_ms2_averaged_centroids(
    sample_item_id: str,
    noise_threshold: float = 10.0,
    parent_peak_tolerance: float = 0.001,
    by_activation: bool = False,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Retrieve averaged MS2 centroids for each parent peak.

    Performs centroid extraction, noise filtering, grouping by parent peak, and
    centroid averaging. By default a parent peak is one spectrum over all of its
    scans, keyed by its m/z (``"137.096"``) - the response shape clients written
    against this route read. A stepped-energy acquisition measures one precursor
    at several collision energies, and that average blends the steps, so
    ``by_activation`` groups by activation as well and keys each spectrum
    ``"<parent m/z>@<activation>"`` (e.g. ``"137.096@hcd40.00"``), mirroring the
    instrument's own scan-filter notation.

    The file's MS2 store holds each group's average over all of its scans,
    and each parent peak's over all of its activations, so it answers a
    sample whose window holds every scan of each group it holds a scan of -
    a sample of the whole acquisition does - and, by parent peak, every
    activation of each one or one alone. A sample whose window cuts a group,
    or holds several activations of a parent peak and not all when they are
    merged, is averaged from the raw file, over its own scans of each of the
    store's groups: its spectra are keyed as its summary and its groups'
    scans are, at the store's tolerance, even where a precursor's m/z drifts
    and the window's scans alone would be grouped at another m/z.

    :param sample_item_id: Unique identifier for the sample.
    :param noise_threshold: Minimum signal-to-noise ratio threshold.
    :param parent_peak_tolerance: Tolerance in Da for merging parent peaks,
        used only for a file with no MS2 store or a sample with no polarity,
        which are grouped from the raw file at it. Otherwise the store's
        groups answer, a window read raw included, and the response's
        ``parent_peak_tolerance`` gives the tolerance they were made at.
    :param by_activation: Split each parent peak by activation.
    :param timeout: Maximum seconds to wait for the computation.
    :return: Dictionary with averaged MS2 centroids keyed by group,
        ``source`` and the ``parent_peak_tolerance`` the groups were made at,
        and ``reason``: ``"unsupported"`` for a sample of a file that is not
        a raw Orbitrap file, which answers no spectrum and no ``source``,
        else None.
    """
    sample = await fetch_sample(sample_item_id)

    async def read() -> tuple[dict | None, str | None, float]:
        store = await _open_store(sample.filename)
        if store is not None:
            spectra = await _stored_spectra(sample, store, by_activation)
            if spectra is not None:
                return *spectra, store.parent_peak_tolerance
        if await _unsupported(sample.filename):
            return None, None, parent_peak_tolerance
        spectra = await m_compute.get_orbi_ms2_centroids_by_parent(
            sample.filename,
            t_min=sample.t0,
            t_max=sample.t1,
            polarity=sample.polarity,
            parent_peak_tolerance=parent_peak_tolerance,
            by_activation=by_activation,
        )
        return spectra, SOURCE_RAW, parent_peak_tolerance

    try:
        ms2_by_parent, source, tolerance = await asyncio.wait_for(
            read(), timeout=timeout
        )
    except asyncio.TimeoutError:
        raise ApiException(
            f"MS2 centroid extraction timed out after {timeout}s for sample",
            f"asyncio.TimeoutError in get_ms2_averaged_centroids (timeout={timeout}s)",
            504,
        )
    if source is None:
        return {
            "message": (
                f"Sample '{sample.sample_item_name}' is not of a raw Orbitrap "
                "file, so its MS2 scans are not read."
            ),
            "results": 0,
            "source": None,
            "parent_peak_tolerance": tolerance,
            "reason": REASON_UNSUPPORTED,
            "data": {},
        }

    # Convert to serializable format with noise filtering
    averaged = {}
    for (pp, activation), (
        masses,
        intensities,
        resolutions,
        signal_to_noise,
    ) in ms2_by_parent.items():
        mask = signal_to_noise >= noise_threshold
        averaged[ms2_group_key(pp, activation)] = {
            "parent_peak_mz": pp,
            "activation": activation,
            "mz": masses[mask].tolist(),
            "intensity": intensities[mask].tolist(),
            "resolution": resolutions[mask].tolist(),
            "signal_to_noise": signal_to_noise[mask].tolist(),
        }

    groups = "parent peak groups" if by_activation else "parent peaks"
    return {
        "message": (
            f"Averaged MS2 centroids for {len(ms2_by_parent)} {groups}"
            f" in sample '{sample.sample_item_name}'."
        ),
        "results": len(ms2_by_parent),
        "source": source,
        "parent_peak_tolerance": tolerance,
        "reason": None,
        "data": averaged,
    }


@api_controller()
async def get_ms1_averaged_centroids(
    sample_item_id: str,
    ppm: int = 1,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Retrieve averaged MS1 centroids for a sample.

    Uses Thermo's native scan averaging with ppm-based binning to compute
    averaged centroided MS1 spectrum over the sample's time range.

    A sample with no MS1 scans - an acquisition of fragmentation scans alone,
    as its file's scan census says - answers with empty arrays: it has no MS1
    centroids, which is a fact about the acquisition rather than a fault in
    the request. A client that reads
    the precursor's intensity from here can then tell "no MS1 spectrum" from
    a failed read, as the MS2 notebook toolkit already does.

    :param sample_item_id: Unique identifier for the sample.
    :param ppm: Mass tolerance in ppm for centroid binning.
    :param timeout: Maximum seconds to wait for the computation.
    :return: Dictionary with mz, intensity, resolution, and signal_to_noise
        arrays, and ``reason``: ``"unsupported"`` for a sample of a file that
        is not a raw Orbitrap file, which answers them empty, else None.
    """
    sample = await fetch_sample(sample_item_id)
    if await _unsupported(sample.filename):
        return {
            "message": (
                f"Sample '{sample.sample_item_name}' is not of a raw Orbitrap "
                "file, so its MS1 centroids are not read here."
            ),
            "reason": REASON_UNSUPPORTED,
            "data": {
                "mz": [],
                "intensity": [],
                "resolution": [],
                "signal_to_noise": [],
            },
        }

    try:
        (
            masses,
            intensities,
            resolutions,
            signal_to_noise,
        ) = await asyncio.wait_for(
            m_compute.get_orbi_centroids(
                sample.filename,
                t_min=sample.t0,
                t_max=sample.t1,
                polarity=sample.polarity,
                ppm=ppm,
                average=True,
            ),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        raise ApiException(
            f"MS1 centroid extraction timed out after {timeout}s for sample",
            f"asyncio.TimeoutError in get_ms1_averaged_centroids (timeout={timeout}s)",
            504,
        )
    except NoScansFoundError:
        # Only the sample of an acquisition of fragmentation scans alone has
        # no MS1 scan to centroid; a selection of an MS1 sample that holds
        # nothing is the request's, and fails as it did.
        if not await holds_only_fragmentation_scans(sample.filename):
            raise
        return {
            "message": (
                f"Sample '{sample.sample_item_name}' has no MS1 scans, so it "
                "has no MS1 centroids."
            ),
            "reason": None,
            "data": {
                "mz": [],
                "intensity": [],
                "resolution": [],
                "signal_to_noise": [],
            },
        }

    return {
        "message": f"Averaged MS1 centroids for sample '{sample.sample_item_name}'.",
        "reason": None,
        "data": {
            "mz": masses.tolist(),
            "intensity": intensities.tolist(),
            "resolution": resolutions.tolist(),
            "signal_to_noise": signal_to_noise.tolist(),
        },
    }


@api_controller()
async def get_ms2_timeseries(
    sample_item_id: str,
    parent_peak_mz: float,
    noise_threshold: float = 10.0,
    parent_peak_tolerance: float = 0.001,
    normalize_by: Literal["tic"] | None = None,
    activation: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Retrieve fragment timeseries for a single parent peak.

    :param sample_item_id: Unique identifier for the sample.
    :param parent_peak_mz: The parent peak m/z to get timeseries for.
    :param noise_threshold: Minimum signal-to-noise ratio threshold.
    :param parent_peak_tolerance: Tolerance in Da for matching parent peaks:
        the parent peak nearest ``parent_peak_mz`` within it is read. Read
        raw, the parent peaks are merged at it too; the file's MS2 store
        answers from its own, which the response's ``parent_peak_tolerance``
        gives.
    :param normalize_by: Normalization mode. ``"tic"`` normalizes by scan TIC,
        ``None`` returns raw intensities.
    :param activation: Restrict to one activation (e.g. ``"hcd40.00"``);
        defaults to every activation of the parent peak, so a stepped-energy
        run shows its fragments changing as the energy steps.
    :param timeout: Maximum seconds to wait for the computation.
    :return: Dictionary with fragment timeseries data, ``source`` and the
        ``parent_peak_tolerance`` the parent peaks were merged at, and
        ``reason``: ``"unsupported"`` for a sample of a file that is not a
        raw Orbitrap file, which answers empty arrays and no ``source``, else
        None.
    """
    sample = await fetch_sample(sample_item_id)

    def stored(store: Ms2Store) -> dict | None:
        scans = store.fragment_scans(
            parent_peak_mz,
            sample.t0,
            sample.t1,
            sample.polarity,
            parent_peak_tolerance=parent_peak_tolerance,
            activation=activation,
        )
        if scans is None:
            return None
        return m_compute.ms2_fragment_timeseries(
            sample.filename, *scans, noise_threshold, normalize_by
        )

    async def read() -> tuple[dict | None, str | None, float]:
        store = await _open_store(sample.filename)
        if store is not None:
            timeseries = await asyncio.to_thread(stored, store)
            if timeseries is not None:
                return timeseries, SOURCE_STORE, store.parent_peak_tolerance
        if await _unsupported(sample.filename):
            return None, None, parent_peak_tolerance
        timeseries = await m_compute.get_ms2_fragment_timeseries(
            sample.filename,
            parent_peak_mz,
            t_min=sample.t0,
            t_max=sample.t1,
            polarity=sample.polarity,
            noise_threshold=noise_threshold,
            parent_peak_tolerance=parent_peak_tolerance,
            normalize_by=normalize_by,
            activation=activation,
        )
        return timeseries, SOURCE_RAW, parent_peak_tolerance

    try:
        timeseries, source, tolerance = await asyncio.wait_for(read(), timeout=timeout)
    except asyncio.TimeoutError:
        raise ApiException(
            f"MS2 timeseries extraction timed out after {timeout}s for sample",
            f"asyncio.TimeoutError in get_ms2_timeseries (timeout={timeout}s)",
            504,
        )
    if source is None:
        return {
            "message": (
                f"Sample '{sample.sample_item_name}' is not of a raw Orbitrap "
                "file, so its MS2 scans are not read."
            ),
            "source": None,
            "parent_peak_tolerance": tolerance,
            "reason": REASON_UNSUPPORTED,
            "data": {"mz_values": [], "time": [], "values": []},
        }

    return {
        "message": (
            f"MS2 timeseries for parent peak {parent_peak_mz:.4f} m/z"
            f" in sample '{sample.sample_item_name}'."
        ),
        "source": source,
        "parent_peak_tolerance": tolerance,
        "reason": None,
        "data": timeseries,
    }


@api_controller()
async def get_ms2_scans(
    sample_item_id: str,
    group: str,
    noise_threshold: float = 10.0,
    parent_peak_tolerance: float = 0.001,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Retrieve the scans of one MS2 group: its scan table and their centroids.

    What a client otherwise rebuilds from the file's metadata and one
    timeseries per spectrum: each scan of the (parent peak, activation) group
    in the sample, in scan order, with the reader's record of it (the fields
    of ``mascope_thermo.backend.MS2_SCAN_RECORD_SOURCES`` and ``sources``,
    which says whether the scan's filter, its trailer or the scan index gave
    each) and its centroids at or above ``noise_threshold``, on the file's
    calibrated axis.

    :param sample_item_id: Unique identifier for the sample.
    :param group: The group's key, ``"<parent m/z>@<activation>"``
        (:func:`mascope_signal.ms2_store.group_key`).
    :param noise_threshold: Minimum signal-to-noise ratio of the centroids.
    :param parent_peak_tolerance: Tolerance in Da for merging parent peaks,
        for a file read raw; a file's MS2 store answers from its own grouping.
    :param timeout: Maximum seconds to wait for the computation.
    :return: The group (``group``, its key in the one form; ``polarity``,
        ``parent_peak_mz``, ``activation``) and ``scans``, each a record with
        its ``centroids`` (``mz``, ``intensity``, ``resolution``,
        ``signal_to_noise``); ``source`` and the ``parent_peak_tolerance``
        the groups were made at; ``reason``, ``"unsupported"`` for a sample
        of a file that is not a raw Orbitrap file, which answers the group
        with no scan and no ``source``, else None.
    :raises NotFoundException: When the sample holds no scan of such a group.
    """
    sample = await fetch_sample(sample_item_id)
    try:
        parent_peak_mz, activation = parse_group_key(group)
    except ValueError as e:
        raise ApiException(str(e), f"ValueError in get_ms2_scans: {e}", 422) from e

    def stored(store: Ms2Store) -> tuple | None:
        scans = store.group_scans(group, sample.t0, sample.t1, sample.polarity)
        if scans is None:
            return None
        described, records, centroids = scans
        return (
            described,
            records,
            centroids,
            m_compute.ms2_calibration_factor(sample.filename),
        )

    async def read() -> tuple[tuple | None, str | None, float]:
        store = await _open_store(sample.filename)
        if store is not None and sample.polarity in ("+", "-"):
            # The store's groups are its file's: one it does not hold is not
            # the sample's, and the raw grouping is not asked for another.
            return (
                await asyncio.to_thread(stored, store),
                SOURCE_STORE,
                store.parent_peak_tolerance,
            )
        if await _unsupported(sample.filename):
            return None, None, parent_peak_tolerance
        scans = await m_compute.get_ms2_group_scans(
            sample.filename,
            parent_peak_mz,
            activation,
            t_min=sample.t0,
            t_max=sample.t1,
            polarity=sample.polarity,
            parent_peak_tolerance=parent_peak_tolerance,
        )
        if scans is not None:
            records, centroids = scans
            factor = await asyncio.to_thread(
                m_compute.ms2_calibration_factor, sample.filename
            )
            described = {
                "polarity": sample.polarity,
                "parent_peak_mz": parent_peak_mz,
                "activation": activation,
                "key": group_key(parent_peak_mz, activation),
            }
            scans = described, records, centroids, factor
        return scans, SOURCE_RAW, parent_peak_tolerance

    try:
        scans, source, tolerance = await asyncio.wait_for(read(), timeout=timeout)
    except asyncio.TimeoutError:
        raise ApiException(
            f"MS2 scans read timed out after {timeout}s for sample",
            f"asyncio.TimeoutError in get_ms2_scans (timeout={timeout}s)",
            504,
        )
    if source is None:
        return {
            "message": (
                f"Sample '{sample.sample_item_name}' is not of a raw Orbitrap "
                "file, so its MS2 scans are not read."
            ),
            "source": None,
            "parent_peak_tolerance": tolerance,
            "reason": REASON_UNSUPPORTED,
            "data": {
                "group": group_key(parent_peak_mz, activation),
                "polarity": sample.polarity,
                "parent_peak_mz": parent_peak_mz,
                "activation": activation,
                "scans": [],
            },
        }
    if scans is None:
        raise NotFoundException(
            f"Sample '{sample.sample_item_name}' holds no scan of an MS2 group "
            f"'{group}'."
        )

    described, records, centroids, factor = scans
    served = []
    for record, scan in zip(records, centroids, strict=True):
        mask = scan["signal_to_noise"] >= noise_threshold
        masses = scan["masses"][mask]
        served.append(
            {
                **record,
                "centroids": {
                    "mz": (masses if factor is None else masses * factor).tolist(),
                    "intensity": scan["intensities"][mask].tolist(),
                    "resolution": scan["resolutions"][mask].tolist(),
                    "signal_to_noise": scan["signal_to_noise"][mask].tolist(),
                },
            }
        )
    return {
        "message": (
            f"{len(served)} scans of the MS2 group '{described['key']}'"
            f" in sample '{sample.sample_item_name}'."
        ),
        "source": source,
        "parent_peak_tolerance": tolerance,
        "reason": None,
        "data": {
            "group": described["key"],
            "polarity": described["polarity"],
            "parent_peak_mz": described["parent_peak_mz"],
            "activation": described["activation"],
            "scans": served,
        },
    }


def widest(group: dict) -> float | None:
    """The width a group's window is drawn at: the widest its scans used, so
    a group isolated at two widths lists every centroid either took."""
    widths = [entry["isolation_width"] for entry in group["isolation_widths"]]
    return max(widths) if widths else None


def _on_file_axis(precursor: dict, factor: float | None) -> dict:
    """A group's precursor (``PRECURSOR_FIELDS``) on the file's calibrated
    axis, as every MS2 m/z is served."""
    if factor is None:
        return precursor
    return {
        **precursor,
        **{
            field: None if precursor[field] is None else precursor[field] * factor
            for field in ("located_precursor_mz", "precursor_mz")
        },
    }


async def _store_groups(sample, store: Ms2Store) -> tuple[list[dict], dict] | None:
    """The sample's groups as its store holds them, and each group's
    precursor, located when the store was written over all of its scans.

    :return: The groups as the summary lists them and their precursors keyed
        by (parent peak m/z, activation) on the file's calibrated axis; None
        for a sample with no polarity, which the store cannot select from.
    :raises NoScansFoundError: When the sample holds no scan.
    """
    groups = await asyncio.to_thread(
        store.groups, sample.t0, sample.t1, sample.polarity
    )
    if groups is None:
        return None
    factor = await asyncio.to_thread(m_compute.ms2_calibration_factor, sample.filename)
    precursors = {
        key: _on_file_axis(precursor, factor)
        for key, precursor in store.precursors(sample.polarity).items()
    }
    return groups, precursors


async def _window_groups(
    sample, parent_peak_tolerance: float
) -> tuple[list[dict] | None, dict | None, str | None, float]:
    """The sample's groups, each group's precursor, and where they were read.

    From the store, which located each group's precursor when it was written,
    over all of the group's scans; for a file with none, from the raw file,
    located in the same way over the sample's own scans.

    :return: The groups as the summary lists them, their precursors keyed by
        (parent peak m/z, activation) on the file's calibrated axis,
        ``source``, and the tolerance the groups were made at; the groups and
        ``source`` None for a file whose MS2 scans are not read.
    """
    store = await _open_store(sample.filename)
    if store is not None:
        held = await _store_groups(sample, store)
        if held is not None:
            return *held, SOURCE_STORE, store.parent_peak_tolerance
    if await _unsupported(sample.filename):
        return None, None, None, parent_peak_tolerance
    groups, precursors, _ = await _raw_groups(sample, parent_peak_tolerance)
    return groups, precursors, SOURCE_RAW, parent_peak_tolerance


async def _raw_groups(
    sample, parent_peak_tolerance: float
) -> tuple[list[dict], dict, dict]:
    """The sample's groups read from its raw file, each group's precursor
    located over the sample's own scans as the store locates it, and the
    groups' averaged spectra it was located in.

    :return: The groups as the summary lists them, their precursors keyed by
        (parent peak m/z, activation) on the file's calibrated axis, and the
        spectra, keyed alike, on the instrument's axis.
    """
    spectra = await m_compute.get_orbi_ms2_centroids_by_parent(
        sample.filename,
        t_min=sample.t0,
        t_max=sample.t1,
        polarity=sample.polarity,
        parent_peak_tolerance=parent_peak_tolerance,
        by_activation=True,
        # Located on the instrument's axis, around the parent keys, as the
        # store locates them; put on the file's axis after
        on_file_axis=False,
    )
    try:
        summary = await m_compute.get_ms2_summary(
            sample.filename,
            t_min=sample.t0,
            t_max=sample.t1,
            polarity=sample.polarity,
            parent_peak_tolerance=parent_peak_tolerance,
        )
        groups = summary["groups"]
    except ValueError:
        # No MS2 scan stores a width, and there is no summary: the groups
        # are the spectra's, each with no width
        groups = [
            {"parent_peak_mz": pp, "activation": activation, "isolation_widths": []}
            for pp, activation in spectra
        ]
    factor = await asyncio.to_thread(m_compute.ms2_calibration_factor, sample.filename)
    precursors = {
        key: _on_file_axis(precursor, factor)
        for key, precursor in locate_precursors(spectra).items()
    }
    return groups, precursors, spectra


async def _ms1_centroids(sample) -> tuple | None:
    """The sample's averaged MS1 centroids, as ``ms2/ms1_centroids`` reads
    them; None for the sample of an acquisition of fragmentation scans alone,
    which has none."""
    try:
        return await m_compute.get_orbi_centroids(
            sample.filename,
            t_min=sample.t0,
            t_max=sample.t1,
            polarity=sample.polarity,
            ppm=1,
            average=True,
        )
    except NoScansFoundError:
        # As the MS1 centroids route tells the two apart
        if not await holds_only_fragmentation_scans(sample.filename):
            raise
        return None


@api_controller()
async def get_ms2_window(
    sample_item_id: str,
    width: float | None = None,
    parent_peak_tolerance: float = 0.001,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Retrieve the isolation-window inventory of a sample's MS2 groups.

    Per group, the MS1 centroids of the sample within +/-(width / 2 + 5 mDa)
    of its parent key (:func:`mascope_signal.compute.ms2_isolation_window`):
    each with its offset from the key, intensity, share of the window,
    resolution, S/N and ``is_parent``, the one that is the precursor. The
    width is ``width`` when asked for, else the widest the group's scans
    used; a group with neither lists only its target, with no share, and a
    ``note`` that says so. Overlapping windows list a centroid under each
    group. Every centroid is listed, whatever its S/N.

    Beside them, the group's precursor as its MS2 spectra locate it
    (:func:`mascope_thermo.thermo.locate_precursors`): once per parent peak,
    in its lowest-energy spectrum that holds one, and the group's own peak
    followed from there, None where the precursor is spent. The store
    located it when written, over each group's every scan; a file with no
    store is located over the sample's own scans. All m/z are on the file's
    calibrated axis.

    :param sample_item_id: Unique identifier for the sample.
    :param width: The isolation width [Da] to draw every window at, instead
        of each group's own.
    :param parent_peak_tolerance: Tolerance in Da for merging parent peaks,
        for a file read raw; a file's MS2 store answers from its own grouping.
    :param timeout: Maximum seconds to wait for the computation.
    :return: One record per group in the summary's order: ``group`` (its
        key), ``polarity``, ``parent_peak_mz``, ``activation``, ``width``
        (the one its window was drawn at, None for none), ``note``, the
        precursor (``located_precursor_mz``, ``located_precursor_intensity``,
        ``located_precursor_activation``, ``precursor_mz``,
        ``precursor_intensity``) and ``centroids``; with ``source``, the
        ``parent_peak_tolerance`` the groups were made at, ``window_pad`` and
        ``reason``: ``"unsupported"`` for a file whose MS2 scans are not read,
        ``"none"`` for a sample that holds no group, ``"no_ms1_scans"`` for
        one with no MS1 scans, whose windows are empty, else None.
    """
    sample = await fetch_sample(sample_item_id)

    async def read():
        groups, precursors, source, tolerance = await _window_groups(
            sample, parent_peak_tolerance
        )
        if not groups:
            return groups, precursors, None, source, tolerance
        return groups, precursors, await _ms1_centroids(sample), source, tolerance

    try:
        groups, precursors, ms1, source, tolerance = await asyncio.wait_for(
            read(), timeout=timeout
        )
    except asyncio.TimeoutError:
        raise ApiException(
            f"MS2 isolation-window read timed out after {timeout}s for sample",
            f"asyncio.TimeoutError in get_ms2_window (timeout={timeout}s)",
            504,
        )
    answer = {
        "source": source,
        "parent_peak_tolerance": tolerance,
        "window_pad": m_compute.MS2_WINDOW_PAD,
    }
    if source is None:
        return {
            "message": (
                f"Sample '{sample.sample_item_name}' is not of a raw Orbitrap "
                "file, so its MS2 scans are not read."
            ),
            **answer,
            "reason": REASON_UNSUPPORTED,
            "data": [],
        }
    if not groups:
        return {
            "message": f"Sample '{sample.sample_item_name}' holds no MS2 group.",
            **answer,
            "reason": REASON_NONE,
            "data": [],
        }

    no_ms1 = (np.array([]),) * 4
    windows = []
    for group in groups:
        key = (group["parent_peak_mz"], group["activation"])
        group_width = width if width is not None else widest(group)
        windows.append(
            {
                "group": group_key(*key),
                "polarity": sample.polarity,
                "parent_peak_mz": group["parent_peak_mz"],
                "activation": group["activation"],
                "width": group_width,
                "note": None if group_width is not None else NO_WIDTH_NOTE,
                **{field: precursors[key][field] for field in PRECURSOR_FIELDS},
                "centroids": m_compute.ms2_isolation_window(
                    no_ms1 if ms1 is None else ms1, group["parent_peak_mz"], group_width
                ),
            }
        )
    if ms1 is None:
        return {
            "message": (
                f"Sample '{sample.sample_item_name}' has no MS1 scans, so its "
                "isolation windows hold no MS1 centroid."
            ),
            **answer,
            "reason": REASON_NO_MS1_SCANS,
            "data": windows,
        }
    return {
        "message": (
            f"The isolation windows of {len(windows)} MS2 groups"
            f" in sample '{sample.sample_item_name}'."
        ),
        **answer,
        "reason": None,
        "data": windows,
    }


def _the_group(groups: list[dict], parent_peak_mz: float, activation: str):
    """The group of ``groups`` a key names, as the scans route finds it."""
    return next(
        (
            group
            for group in groups
            if round(group["parent_peak_mz"], 4) == parent_peak_mz
            and group["activation"] == activation
        ),
        None,
    )


@dataclass(frozen=True)
class SampleGroups:
    """A sample's MS2 groups as its file's MS2 store holds them, for the
    engine's MS2 pass (:func:`stored_groups`).

    :param store: The store, None where none is read.
    :param groups: The sample's groups, as the summary lists them; empty
        where none is read.
    :param precursors: Each group's precursor, by (parent peak m/z,
        activation), on the file's calibrated axis.
    :param reason: Why none is read, None where they are:
        :data:`NO_STORE_NOT_WRITTEN`, :data:`NO_STORE_OTHER_VERSION`,
        :data:`NO_STORE_UNREADABLE` or :data:`NO_POLARITY`.
    :param note: The reason, in words.
    """

    store: Ms2Store | None
    groups: list[dict]
    precursors: dict
    reason: str | None = None
    note: str | None = None


def _ms2_props(filename: str) -> tuple[bool, dict] | None:
    """Whether a file's census holds a fragmentation stream, and the MS2
    store its props record; None for props that cannot be read."""
    try:
        props = m_io.read_props(filename)
    except (OSError, ValueError):
        return None
    streams = usable_streams(props.get("scan_streams"))
    return holds_fragmentation(streams), props.get("ms2_store") or {}


def _no_store(recorded: dict) -> SampleGroups:
    """The groups of a file whose census holds a fragmentation stream and
    whose MS2 store is not read, and why."""
    if not recorded:
        reason, note = (
            NO_STORE_NOT_WRITTEN,
            "Its file records no MS2 store: it was converted before the store "
            "existed, and the backfill has not written one yet.",
        )
    elif recorded.get("layout") != STORE_LAYOUT or recorded.get("version") != (
        STORE_VERSION
    ):
        reason, note = (
            NO_STORE_OTHER_VERSION,
            f"Its file's MS2 store is of layout {recorded.get('layout')!r} "
            f"version {recorded.get('version')!r}, which this build does not "
            f"read ({STORE_LAYOUT!r} version {STORE_VERSION}).",
        )
    else:
        reason, note = (
            NO_STORE_UNREADABLE,
            "Its file's props record an MS2 store that could not be opened.",
        )
    return SampleGroups(None, [], {}, reason, note)


async def stored_groups(sample) -> SampleGroups | None:
    """The sample's MS2 groups as its file's MS2 store holds them, for the
    engine's MS2 pass, which reads a store and never the raw file.

    The groups the readings route reads a window of
    (:func:`read_group_window`): those of the store, of the sample's
    polarity and window, which are the ones the group inventory lists for it.

    :return: None for a sample whose file records no MS2 - not a raw Orbitrap
        file, a census with no fragmentation stream, props that cannot be read
        - and for one that holds no group. A sample of a file whose census
        holds a fragmentation stream and whose store is not read, or with no
        polarity to select its groups by, has no group and a reason.
    """
    if await _unsupported(sample.filename):
        return None
    read = await asyncio.to_thread(_ms2_props, sample.filename)
    if read is None or not read[0]:
        return None
    store = await _open_store(sample.filename)
    if store is None:
        return _no_store(read[1])
    try:
        held = await _store_groups(sample, store)
    except NoScansFoundError:
        return None
    if held is None:
        return SampleGroups(
            store,
            [],
            {},
            NO_POLARITY,
            "The sample has no polarity, and its file's MS2 store holds its "
            "groups per polarity.",
        )
    groups, precursors = held
    return SampleGroups(store, groups, precursors) if groups else None


def _described(sample, parent_peak_mz: float, activation: str) -> dict:
    """What the readings say of the group a key names, its key's m/z with
    four decimals (:func:`mascope_signal.ms2_store.parse_group_key`)."""
    return {
        "group": group_key(parent_peak_mz, activation),
        "polarity": sample.polarity,
        "parent_peak_mz": parent_peak_mz,
        "activation": activation,
    }


async def read_group_window(
    sample,
    found: dict,
    named: list[ms2_readings.NamedIon],
    noise_threshold: float,
    *,
    store: Ms2Store | None,
    raw: dict | None,
    groups: list[dict],
    precursors: dict,
) -> tuple[dict, str, bool]:
    """The readings of one group's window, as the readings route serves them.

    The one read of a window, for the route and for the engine's MS2 pass
    (``peak_assignments.ms2_pass``) alike, so the two never disagree: the
    named ions checked against the group's window
    (:func:`.readings.window_ions`), its spectra read whole at the S/N floor,
    and the readings served from the store's cache when it holds them under
    the digest of everything they are made of, else read by the core and
    cached there. A file with no store is read raw and cached nowhere.

    :param sample: The sample.
    :param found: The group, one of ``groups``.
    :param named: The window ions, in the order named
        (:func:`.readings.parse_ions`).
    :param noise_threshold: The S/N floor its spectra are read at.
    :param store: The file's MS2 store, None for a file read raw.
    :param raw: For a file read raw, the sample's averaged spectra by (parent
        peak m/z, activation) on the instrument's axis (:func:`_raw_groups`).
    :param groups: Every group of the sample, for the nearest key a refused
        ion is told of.
    :param precursors: Each group's precursor, by (parent peak m/z,
        activation), on the file's calibrated axis.
    :return: The readings, as the response's ``data``; where they were read
        (``source``); and whether they were served from the cache.
    :raises .readings.IonRefused: For named ions the window refuses.
    """
    described = _described(
        sample,
        *parse_group_key(group_key(found["parent_peak_mz"], found["activation"])),
    )
    key = (found["parent_peak_mz"], found["activation"])
    width = widest(found)
    located = precursors[key]["located_precursor_mz"]
    window = ms2_readings.window_ions(named, found, width, located, groups)
    if store is None:
        spectra = await asyncio.to_thread(
            m_compute.ms2_centroids_on_file_axis, sample.filename, raw
        )
        source = SOURCE_RAW
    else:
        spectra, source = await _stored_spectra(
            sample, store, True, found["parent_peak_mz"]
        )
    spectra = ms2_readings.window_spectra(
        spectra, found["parent_peak_mz"], noise_threshold
    )
    digest = ms2_readings.cache_key(
        described["group"], named, spectra, width, located, noise_threshold
    )
    if store is not None:
        payload = await asyncio.to_thread(store.cached_readings, digest)
        if payload is not None:
            return json.loads(payload), source, True

    payload = await asyncio.to_thread(
        ms2_readings.payload,
        described,
        window,
        spectra,
        width,
        located,
        noise_threshold,
    )
    if store is not None:
        try:
            await asyncio.to_thread(store.cache_readings, digest, payload)
        except Exception:  # noqa: BLE001 - an uncached read is still a read
            runtime.logger.opt(exception=True).warning(
                f"Could not cache the MS2 readings of {sample.filename} in "
                "its MS2 store; they are served uncached"
            )
    # Served as the cache serves it, so a later hit answers the same data
    return json.loads(payload), source, False


@api_controller()
async def get_ms2_readings(
    sample_item_id: str,
    group: str,
    ions: str,
    noise_threshold: float = 10.0,
    parent_peak_tolerance: float = 0.001,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Read one MS2 group's fragments as formulas, over the ions named.

    The group's window is read whole: every group of its parent peak in the
    sample, one averaged spectrum per activation at or above
    ``noise_threshold``, as the centroids route serves them with
    ``by_activation``, because the composition core reads a window's spectra
    together (:mod:`.readings`). The named ions are checked against the
    window - in it, aliases read once, one of them the precursor at the key -
    and the window is recalibrated once on its target's located precursor;
    then each spectrum is read by the core: every peak against every window
    ion, harmonic ghosts and side lobes flagged, a fourth loss piece only on
    a ladder.

    The readings are cached in the file's MS2 store under a digest of
    everything they are made of, the core's version included
    (:func:`.readings.cache_key`), and ``cached`` says whether they were
    read from it. The same request answers the same data twice. A file with
    no store is read raw and cached nowhere.

    :param sample_item_id: Unique identifier for the sample.
    :param group: The group's key, ``"<parent m/z>@<activation>"``
        (:func:`mascope_signal.ms2_store.group_key`).
    :param ions: The window ions, comma-separated ion formulas
        (:func:`.readings.parse_ions`).
    :param noise_threshold: Minimum signal-to-noise ratio of the peaks read.
    :param parent_peak_tolerance: Tolerance in Da for merging parent peaks,
        for a file read raw; a file's MS2 store answers from its own grouping.
    :param timeout: Maximum seconds to wait for the computation.
    :return: The readings (``docs/ms2.md`` section 11 of the tools library)
        with ``source``, the ``parent_peak_tolerance`` the groups were made
        at, ``cached``, ``core_version`` and ``reason``: ``"unsupported"``
        for a sample of a file that is not a raw Orbitrap file, which answers
        the group with no spectrum and no ``source``, else None.
    :raises ApiException: 422 for a key that is no group key, and for named
        ions the window refuses (:class:`.readings.IonRefused`), saying why.
    :raises NotFoundException: When the sample holds no such group.
    """
    sample = await fetch_sample(sample_item_id)
    try:
        parent_peak_mz, activation = parse_group_key(group)
        named = ms2_readings.parse_ions(ions, sample.polarity)
    except ValueError as e:
        raise ApiException(str(e), f"ValueError in get_ms2_readings: {e}", 422) from e
    described = _described(sample, parent_peak_mz, activation)

    async def read():
        store = await _open_store(sample.filename)
        held = None if store is None else await _store_groups(sample, store)
        if held is not None:
            groups, precursors = held
            raw, tolerance = None, store.parent_peak_tolerance
        elif await _unsupported(sample.filename):
            return None
        else:
            store, tolerance = None, parent_peak_tolerance
            groups, precursors, raw = await _raw_groups(sample, parent_peak_tolerance)
        found = _the_group(groups, parent_peak_mz, activation)
        if found is None:
            return found, None, None, None, tolerance
        data, source, cached = await read_group_window(
            sample,
            found,
            named,
            noise_threshold,
            store=store,
            raw=raw,
            groups=groups,
            precursors=precursors,
        )
        return found, data, source, cached, tolerance

    try:
        answer = await asyncio.wait_for(read(), timeout=timeout)
    except asyncio.TimeoutError:
        raise ApiException(
            f"MS2 readings timed out after {timeout}s for sample",
            f"asyncio.TimeoutError in get_ms2_readings (timeout={timeout}s)",
            504,
        )
    except ms2_readings.IonRefused as e:
        raise ApiException(str(e), f"IonRefused in get_ms2_readings: {e}", 422) from e
    if answer is None:
        return {
            "message": (
                f"Sample '{sample.sample_item_name}' is not of a raw Orbitrap "
                "file, so its MS2 scans are not read."
            ),
            "source": None,
            "parent_peak_tolerance": parent_peak_tolerance,
            "cached": False,
            "core_version": CORE_VERSION,
            "reason": REASON_UNSUPPORTED,
            "data": ms2_readings.unread(described),
        }
    found, data, source, cached, tolerance = answer
    if found is None:
        raise NotFoundException(
            f"Sample '{sample.sample_item_name}' holds no MS2 group '{group}'."
        )
    return {
        "message": (
            f"Readings of the MS2 group '{data['group']}' in sample "
            f"'{sample.sample_item_name}': {len(data['spectra'])} spectra of its "
            f"window over {len(data['ions'])} window ions."
        ),
        "source": source,
        "parent_peak_tolerance": tolerance,
        "cached": cached,
        "core_version": CORE_VERSION,
        "reason": None,
        "data": data,
    }


@api_controller()
async def get_batch_ms2_groups(sample_batch_id: str) -> dict:
    """Retrieve the MS2 groups of every sample of a batch.

    Read from the group inventory in one query, whatever the batch's size:
    one record per (sample, group), with the sample's id
    (:func:`.inventory.group_record`), ordered by the samples' acquisition
    time and within a sample as its summary orders its groups. A group the
    sample's window cuts has ``whole`` false: its counts and span are its
    file's. Empty for a batch none of whose samples holds a group - an MS1
    batch, a TOF one, or one whose files' stores the backfill has not
    listed yet.

    :param sample_batch_id: The batch.
    :return: The groups, and how many.
    """
    groups = await batch_ms2_groups(sample_batch_id)
    samples = len({group["sample_item_id"] for group in groups})
    return {
        "message": f"{len(groups)} MS2 groups of {samples} samples of the batch.",
        "results": len(groups),
        "data": groups,
    }
