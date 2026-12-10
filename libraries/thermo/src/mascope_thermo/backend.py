"""Reader-backend seam for ``mascope_thermo``.

Selects the file-reading implementation behind a single switch so the public
functions in :mod:`mascope_thermo.thermo` can run on either the open-source
OpenTFRaw reader (the default) or Thermo's RawFileReader, without the callers
caring which.

Select with the ``MASCOPE_THERMO_BACKEND`` environment variable::

    "opentfraw"  -> OpenTFRawBackend (default; opentfraw wheel)
    "thermo"     -> ThermoBackend (opt-in; pythonnet + external .NET DLLs)

:class:`ReaderBackend` is a capability protocol (profile arrays, centroids,
multi-scan averaging, XIC, trailer, run header, ...) rather than an emulation of
the .NET RawFile object, so each backend implements it natively.

For an end-to-end explanation of the reading and averaging pipeline (why
averaging happens in the frequency domain, the averaged-centroid
approximation, why the spectrum views draw the measured profile), see
``libraries/thermo/docs/reader_pipeline.md``.
"""

from __future__ import annotations

import functools
import importlib.metadata
import math
import os
import re
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

import numpy as np

from mascope_thermo.first_scan import is_outlier as first_scan_is_outlier
from mascope_thermo.run_header import records_no_run_header
from mascope_thermo.scan_events import (
    refuse_misread_analyzers,
    refuse_unconverted_profile,
)
from mascope_thermo.scan_filter import parse_scan_filter


ENV_BACKEND = "MASCOPE_THERMO_BACKEND"

# The generation of the OpenTFRaw backend's average_profile, which
# averaged_profile_signature names: bump it whenever average_profile returns a
# different profile from the same samples, or a selection averages different
# scans, or a cached profile computed the old way keeps being served as the
# new one. Generation 7 leaves out a first scan the outlier rule finds far
# above the other scans of its own experiment (mascope_thermo.first_scan): a
# profile of generation 6 can hold one up to five times the rest.
# Generation 6 averages the first scan the outlier rule kept once it
# compared that scan within its own MS order and polarity: a profile of
# generation 5 can lack an ordinary first scan of a file with MS2 scans or of
# one that switches polarity. Generation 5 adds every scan to the
# sum at its own first and last samples, which earlier ones left out wherever
# the grid point there lay outside the scan's own range, and finds the clusters
# its baseline zeros go around on the frequency grid; generation 4 found them
# on the m/z axis it had just written.
# From generation 4 the frequency grid is converted back to m/z peak by peak,
# each on the intensity-weighted mean of the scans' calibrations; generation 3
# used their plain mean throughout, and generation 2 the densest scan's,
# fitting the axis to the centroid labels. From generation 2 each grid point
# sits at the mean of the real frequencies in its cell; generation 1 placed it
# at the cell's centre.
AVERAGED_PROFILE_GENERATION = 7

Polarity = Literal["+", "-"]
MsType = Literal["Ms", "Ms2"]

# Scan times are reported in minutes by both backends but the public API returns
# seconds (matching the Thermo path's StartTime * 60).
_SECONDS_PER_MINUTE = 60

# The MS2 precursor and its dissociation suffix, as rendered in a scan filter:
#   "FTMS + p NSI Full ms2 137.0960@hcd25.00 [40.0000-160.0419]"
#   "FTMS + c NSI Full ms2 445.1200@cid30.00@hcd20.00 [50.0000-500.0000]"
# The suffix repeats when a scan chains activations, so it is captured whole.
# The energy after the activation name is optional: the precursor is what this
# has to resolve, and a scan must not go missing because the dissociation next
# to it was rendered without one ("@etd"). The precursor itself is matched as a
# single number rather than a run of digits and dots, so a malformed filter
# yields no event instead of a ValueError out of float().
_MS2_EVENT = re.compile(r"ms2 (\d+(?:\.\d+)?)((?:@[A-Za-z]+[\d.]*)+)")

# A centroid's flags, by name, as the bit values of Thermo's PeakOptions. The
# instrument marks the lock-mass peak a scan was corrected with (Reference), a
# weak side-lobe peak (Exception), a peak merged from two (Merged) and the two
# lobes of a split weak peak (Fragmented). A centroid can carry more than one:
# a fragmented lobe is often an exception too.
CENTROID_FLAGS = {"fragmented": 2, "merged": 4, "exception": 8, "reference": 16}

# Every bit CENTROID_FLAGS names. The vendor library's PeakOptions has more
# (saturated, modified, ...), which OpenTFRaw cannot read; they are left out so
# both backends report the same flags.
_CENTROID_FLAG_BITS = sum(CENTROID_FLAGS.values())

# Where each flag sits in the word OpenTFRaw stores per centroid
# (``centroid_labels()["descriptor"]``): bit 20 Exception, 21 Reference,
# 22 Merged, 23 Fragmented. Bit 21 is the one OpenTFRaw documents as the lock
# mass; the four together give the vendor library's flags, centroid for
# centroid, on every file compared.
_DESCRIPTOR_FLAG_BITS = ((20, 8), (21, 16), (22, 4), (23, 2))


def centroid_flags_from_descriptor(descriptor) -> np.ndarray:
    """The flags of each centroid, from OpenTFRaw's per-centroid descriptor.

    :param descriptor: The scan's ``descriptor`` array, one word per centroid.
    :return: One integer per centroid: the sum of the :data:`CENTROID_FLAGS`
        values it carries, 0 for an unflagged one.
    """
    descriptor = np.asarray(descriptor, dtype=np.uint32)
    flags = np.zeros(descriptor.shape, dtype=np.int64)
    for bit, value in _DESCRIPTOR_FLAG_BITS:
        flags |= ((descriptor >> bit) & 1).astype(np.int64) * value
    return flags


def centroid_flag_mask(exclude: Iterable[str] = ()) -> int:
    """The flag bits of the centroids named to be left out.

    :param exclude: Names of :data:`CENTROID_FLAGS`, in any case: a centroid
        carrying any of them is left out.
    :return: Their bits, 0 when none is named.
    :raises ValueError: For a name that is not a flag's.
    """
    mask = 0
    for name in exclude:
        bit = CENTROID_FLAGS.get(name.strip().lower())
        if bit is None:
            raise ValueError(
                f"Unknown centroid flag {name!r}; expected one of "
                f"{', '.join(CENTROID_FLAGS)}"
            )
        mask |= bit
    return mask


def _has_label_data(resolutions, signal_to_noise) -> np.ndarray:
    """Which centroids carry FT label data: a finite resolution and S:N.

    The rule both readers apply to the label peaks they return, per scan
    (``centroids_per_scan``) and averaged (``average_centroids``). A scan that
    is not FT has no label data at all, and OpenTFRaw stores NaN for it. The
    Thermo library can also report a label whose resolution is infinite with
    a finite S:N, as OpenTFRaw does for the same stored row: such a centroid
    has no width to give, and both readers leave it out.

    :param resolutions: The centroids' resolutions.
    :param signal_to_noise: Their S:N, in the same order.
    :return: A boolean mask, True where the centroid is kept.
    """
    return np.isfinite(resolutions) & np.isfinite(signal_to_noise)


def _parse_ms2_event(filter_string: str) -> tuple[float, str] | None:
    """``(precursor_mz, activation)`` parsed from a rendered scan filter, or
    ``None`` when the filter carries no resolvable MS2 event.

    The activation is lower-cased. It becomes the group key, and the two
    backends render the filter by different routes -- Thermo from its parsed
    ``IScanFilter``, OpenTFRaw from the scan event it decodes -- so a
    difference in case alone would otherwise split one acquisition's scans into
    two groups depending on which backend read it. Digits are left as rendered,
    so the key still mirrors the instrument's own notation.
    """
    match = _MS2_EVENT.search(filter_string)
    if not match:
        return None
    return float(match.group(1)), match.group(2).lstrip("@").lower()


@runtime_checkable
class ReaderBackend(Protocol):
    """Capability interface the :mod:`mascope_thermo.thermo` functions depend on.

    Implementations are context managers: open the file in ``__enter__`` and
    release it in ``__exit__``. All methods return backend-neutral Python/NumPy
    data (never .NET objects), so callers are backend-agnostic.

    **Selecting one scan stream.** The methods that select scans by polarity,
    time and MS order also take ``stream``: a stream key, as
    :func:`mascope_thermo.streams.scan_streams` reports it. Given one, only
    the scans of that stream are selected, among those the other filters
    allow - so a key of another polarity or MS order than the one asked for
    selects nothing, and a fragmentation stream needs its ``ms_type``. The
    keys are those of :func:`mascope_thermo.streams.scan_stream_keys`, the
    function the census groups by, so a stream the census names is exactly
    the scans selected for it. ``None``, the default, selects as before.

    A key the file holds no stream under is not an empty selection: it raises
    :class:`mascope_thermo.thermo.UnknownStreamError`, which lists the keys
    the file does hold. And a key belongs to the census of this file as this
    backend reads it - the other backend can render the same scans' filters
    differently, and so key them differently.

    **The first scan.** A file's first scan is left out of every selection
    when its TIC is an outlier: five times the median of the others or more.
    The others are scans that measure what it measured. With no stream given
    they are the other scans of its MS order and polarity: a fragmentation
    scan carries a small fraction of a full scan's ion current, and one
    polarity's scans can carry a small fraction of the other's. With one
    given they are the other scans of the first scan's own stream; a stream
    that does not hold the first scan loses nothing. A selection that does
    not hold the first scan - another polarity, another MS order, a window
    after it - leaves nothing out and says nothing.
    """

    #: Path of the raw file the backend reads.
    datafile_path: str

    def __enter__(self) -> ReaderBackend: ...
    def __exit__(self, *exc) -> None: ...

    def polarities(self) -> set[str]:
        """Set of polarities present in the file, as ``"+"`` / ``"-"``."""
        ...

    def scan_times(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> np.ndarray:
        """Scan start times [s] for the scans matching the given filters."""
        ...

    def tic_per_scan(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        """``(scan_times_s, tic)`` for the scans matching the given filters."""
        ...

    def instrument_details(self) -> dict:
        """Instrument metadata dict (Name, Model, SerialNumber, ...)."""
        ...

    def num_scans(self) -> int:
        """Total number of scans (spectra) in the file."""
        ...

    def created(self) -> "datetime | None":
        """File creation (acquisition) timestamp, or ``None`` if the backend
        cannot provide it."""
        ...

    def method_file(self) -> str:
        """Instrument method the file was acquired with, as recorded in its
        sample information: the Xcalibur path of the ``.meth`` file, verbatim.
        Empty when the file records none."""
        ...

    def scan_acquisition_settings(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> dict:
        """Per-scan trailer table ``{"header_labels": [...], "settings": {...}}``.

        ``header_labels`` is the trailer's labels, the instrument's own
        (``"FT Resolution:"``, ``"=== Mass Calibration: ===:"``), one list for
        every selected scan. ``settings`` maps each scan's 1-based number to
        its values in label order. Every backend reports the same labels,
        except that OpenTFRaw reads the trailer as a dict, so a label an
        instrument repeats would appear there once. Values are verbatim, so
        their type depends on the backend (see :meth:`scan_trailer`).
        """
        ...

    def acquisition_parameters(
        self, max_scans: int = ..., scan_numbers: list[int] | None = None
    ) -> dict:
        """Method-level acquisition parameters sampled from the per-scan trailer.

        Returns ``{"source", "scans_sampled", "constant", "varying"}`` -- see
        :func:`_summarize_acquisition_parameters`. This is deliberately an
        untyped capture of whatever the instrument reports rather than a fixed
        field set: it exists to record what acquisitions actually carry, so a
        structured acquisition-method schema can later be designed from
        evidence instead of guesswork.

        Up to ``max_scans`` scans are sampled evenly from ``scan_numbers``, or
        from every MS1 scan when none are given. A scan stream passes its own
        scans, so its summary is not a mix of two methods' settings.
        """
        ...

    def scan_filters(self) -> list[dict]:
        """Every scan's filter and experiment, in acquisition order.

        ``[{"scan": 1-based number, "time_s": start time [s], "filter": text,
        "segment": method segment, "event": scan event}]`` for every scan of
        every polarity and MS order. No scan is left out, not even an outlier
        first scan: this describes the file rather than selecting from it.
        The text is as the reader renders it; see
        :mod:`mascope_thermo.scan_filter` for what it holds.

        ``segment`` and ``event`` together name the experiment of the
        acquisition method that produced the scan: a method numbers its scan
        events within each of its segments, so the event alone does not.
        Both are counted from 1, as the method and the trailer's
        ``Scan Segment:`` and ``Scan Event:`` count them, and both are
        ``None`` where the file records no event (:func:`_method_experiment`).
        They are read from the scan index, like ``SegmentNumber`` and
        ``ScanEventNumber`` in :meth:`scan_statistics`, which reports the
        index's own numbers.
        """
        ...

    def scan_trailer(self, scan_number: int) -> dict:
        """One scan's trailer, the instrument's own ``{label: value}`` table.

        Values are verbatim, so their type depends on the backend (see
        :func:`_summarize_acquisition_parameters`). Empty when the scan has
        none.
        """
        ...

    def trailer_numbers(
        self, scan_number: int, labels: Iterable[str], trailer: dict | None = None
    ) -> dict[str, float]:
        """The numbers one scan's trailer stores under ``labels``, as stored.

        :meth:`scan_trailer` for a caller that computes with the values. The
        Thermo library's text there holds only the digits it displays
        (``"-71050473.7320"``); this is the number the file holds
        (``-71050473.73203687``), the same under either backend. A label
        the trailer lacks, or under which it stores no number - text, a
        switch, a section heading - is left out, and so is a number that is
        not finite.

        ``trailer`` is the scan's :meth:`scan_trailer`, where the caller has
        read it already. OpenTFRaw's holds the stored numbers, so that
        backend takes them from it rather than read the trailer again; the
        Thermo library's is text, and that backend reads the numbers
        whatever is given.
        """
        ...

    def status_log(self, scan_number: int) -> dict | None:
        """The instrument's status-log record for one scan, ``{label: value}``.

        The instrument's state over time (temperatures, pressures, the
        ``Performance:`` text), apart from the scan's trailer. None when the
        reader gives no record for the scan, and when the log cannot be read.
        """
        ...

    def scan_statistics(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> dict:
        """Per-scan statistics keyed by 1-based scan number.

        Every backend gives each scan the same keys: all of
        :data:`SCAN_STAT_FIELDS`, plus ``MsType``. A field the backend cannot
        read is ``None`` rather than missing, so a consumer finds out which
        backend lacks it instead of meeting a ``KeyError`` on one backend
        only. The OpenTFRaw backend's are
        :data:`OPENTFRAW_UNAVAILABLE_SCAN_STATS`.

        ``ScanType`` is the scan filter as the backend renders it, and the two
        render some filters differently (``libraries/thermo/docs/backend.md``,
        "Scan Streams"). The OpenTFRaw backend reads ``IsCentroidScan`` from
        that filter, so for a scan opentfraw renders no filter for, both are
        ``None``.
        """
        ...

    def scan_rows(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        first_scan: int | None = None,
        last_scan: int | None = None,
    ) -> dict[int, dict]:
        """Every scan's statistics and trailer as one row, keyed by its
        1-based scan number.

        A row is the scan's entry of :meth:`scan_statistics` followed by its
        trailer under the trailer's own labels, and every row carries every
        label (:func:`_scan_rows`). No peak data is read.

        Like :meth:`scan_filters`, this describes the file rather than
        selecting from it: scans of every MS order are included and no scan
        is left out, not even an outlier first scan. The arguments narrow
        which scans are described: by polarity, by start time [s] and by scan
        number, both ends of a range included. Scans that match nothing are
        an empty dict, not a :class:`mascope_thermo.thermo.NoScansFoundError`.
        """
        ...

    def scan_indices(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> list[int]:
        """1-based scan numbers matching the given filters."""
        ...

    def centroids_per_scan(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = None,
        mz_min: float | None = None,
        mz_max: float | None = None,
        stream: str | None = None,
        exclude: Iterable[str] = (),
    ) -> list[dict]:
        """Per-scan centroids: list of dicts with ``scan`` (the scan number),
        ``masses``, ``intensities``, ``resolutions``, ``signal_to_noise``,
        ``flags`` (:meth:`centroid_flags` of the centroids kept) and
        ``timestamp``. Every stored centroid is kept, flagged ones included,
        except those carrying a flag ``exclude`` names
        (:func:`centroid_flag_mask`)."""
        ...

    def centroid_flags(self, scan_number: int) -> np.ndarray:
        """The flags of every centroid the scan stores, in stored order.

        One integer per centroid: the sum of the :data:`CENTROID_FLAGS`
        values it carries (2 Fragmented, 4 Merged, 8 Exception, 16
        Reference), 0 for an unflagged one. The Thermo backend reads them
        from the vendor library's centroid stream, the OpenTFRaw backend from
        the descriptor word stored per centroid. A scan with no centroids
        gives an empty array."""
        ...

    def centroid_masses(self, scan_number: int) -> np.ndarray:
        """The m/z of every centroid the scan stores, in stored order.

        The centroids :meth:`centroid_flags` reports, in its order, so the
        two pair up centroid for centroid: the flagged ones included, and
        those without FT label data, which :meth:`centroids_per_scan` leaves
        out. A scan with no centroids gives an empty array."""
        ...

    def average_centroids(
        self,
        scan_indices: list[int],
        ppm: int = 1,
        average: bool = False,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Multi-scan ppm-binned averaged centroids:
        ``(masses, intensities, resolutions, signal_to_noise)``.

        The Thermo backend uses ``Extensions.AverageScans``; the OpenTFRaw
        backend reimplements ppm binning in NumPy."""
        ...

    def centroids_meta(self, exclude: Iterable[str] = ()) -> dict:
        """All-scan centroid arrays for legacy metadata: ``{"time": [...],
        "data": [{"scan", "mzs", "intensities", "resolutions", "noises",
        "flags"}]}``, ``scan`` being the scan number and ``flags`` the
        :meth:`centroid_flags` of the centroids kept. A centroid carrying a
        flag ``exclude`` names is left out."""
        ...

    def iter_centroids_meta(
        self, exclude: Iterable[str] = ()
    ) -> Iterator[tuple[int, float, dict]]:
        """:meth:`centroids_meta` one scan at a time, in scan order:
        ``(scan_number, time_s, data)``, where ``time_s`` and ``data`` are
        the scan's entries of its ``"time"`` and ``"data"``.

        A scan's centroids are decoded when its turn comes, so a caller that
        hands each scan on before asking for the next never holds more than
        one scan's arrays."""
        ...

    def mass_range(self) -> tuple[float, float]:
        """Run-level ``(low_mass, high_mass)`` from the run header."""
        ...

    def run_time_range(self) -> tuple[float, float]:
        """The run's ``(start, end)`` times [s], as its run header records
        them: the MS controller's.

        Not the first and last scan's start times. A trailing scan can carry
        the time 0, and the header still records the run's end."""
        ...

    def scan_profile(self, scan_number: int) -> tuple[np.ndarray, np.ndarray]:
        """One scan's profile, ``(mz, intensity)``, as the reader returns it.

        For a caller that reads a few scans by number, where
        :meth:`profile_per_scan` reads every scan of a selection. OpenTFRaw
        returns the points the file stores. The Thermo library also returns
        the zero-intensity points it adds around each run of stored points,
        so the two differ by those. A scan OpenTFRaw gives no m/z for
        refuses the file with
        :class:`mascope_thermo.scan_events.UnconvertedProfileError`, as
        :meth:`profile_per_scan` does."""
        ...

    def profile_per_scan(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        mz_min: float | None = None,
        mz_max: float | None = None,
        stream: str | None = None,
    ) -> tuple[list[np.ndarray], list[np.ndarray], np.ndarray]:
        """Per-scan profile spectra: ``(scan_mzs, scan_intensities, scan_times)``,
        the m/z and intensity arrays already restricted to ``[mz_min, mz_max]``.

        The profile arrays come from the ``opentfraw`` profile accessor. A
        scan it gives no m/z for refuses the file with
        :class:`mascope_thermo.scan_events.UnconvertedProfileError` rather
        than come back empty."""
        ...

    def average_profile(
        self,
        scan_indices: list[int],
        ppm: int = 1,
        average: bool = False,
    ) -> tuple[np.ndarray, np.ndarray, int]:
        """Multi-scan ppm-binned averaged profile spectrum:
        ``(mz, intensities, scans_combined)``. With ``average=False`` the
        intensities are scaled back up by the combined-scan count (sum signal).

        The measured signal, never a model of it: the instrument-function fit
        needs the real peak shapes, and the spectrum views draw it as measured.

        Builds on the profile accessor and the NumPy ppm averaging above. A
        scan the accessor gives no m/z for refuses the file with
        :class:`mascope_thermo.scan_events.UnconvertedProfileError`, as
        :meth:`profile_per_scan` does."""
        ...

    def xic(
        self,
        mzs,
        ppm: float = 5,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Extracted-ion chromatograms for each target m/z within ``ppm``:
        ``(intensities[n_mz, n_scans], scan_times)``.

        The Thermo backend uses ``GetChromatogramData``; the OpenTFRaw backend
        reimplements m/z-window summation in NumPy."""
        ...

    def ms2_events_by_scan(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
    ) -> dict[int, tuple[float, str]]:
        """``{scan_number: (precursor_mz, activation)}`` for MS2 scans (only
        those whose precursor is resolvable).

        ``activation`` is the filter's dissociation suffix with the leading
        ``@`` stripped -- ``"hcd25.00"``, or ``"cid30.00@hcd20.00"`` when the
        scan chains two. It carries the collision energy the operator set, and
        it is what separates the steps of a stepped-energy acquisition, whose
        scans share one precursor.

        Both backends parse this from the rendered scan-filter string; on
        Exploris this relies on ``opentfraw``'s scan-event decoding."""
        ...

    def ms2_acquisition_info(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
    ) -> tuple[float | None, dict[int, float], dict[int, str]]:
        """``(isolation_width, {scan_number: width}, {scan_number: hcd_energy})``
        for MS2 scans.

        The per-scan widths are the numbers the trailers store
        (:meth:`trailer_numbers`), for the scans that store one.
        ``isolation_width`` is the one width they all share, or ``None`` when
        they store more than one: a targeted method sets the width per event
        or per inclusion-list entry (:func:`_common_isolation_width`). The HCD
        energy strings may be comma-separated (step dissociation). Both
        backends read these from the trailer (``"MS2 Isolation Width:"`` /
        ``"HCD Energy V:"``).

        A width the trailer holds as text is no width under either backend:
        both read only the fields the file types as numbers. A scan whose
        trailer has no ``"HCD Energy V:"`` has the energy ``""``, as one that
        leaves it empty does.

        :raises ValueError: No MS2 scan stores a width.
        """
        ...

    def ms2_scan_records(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
    ) -> list[dict]:
        """One record per MS2 scan, in scan order: what was measured and how.

        Each record holds the fields of :data:`MS2_SCAN_RECORD_SOURCES` and
        ``sources``, which says for each field where it was read: ``"index"``
        (``scan_number``, ``time_s`` in seconds, ``tic``), ``"filter"``
        (``polarity``, ``precursor_mz``, ``activation`` as
        :meth:`ms2_events_by_scan` gives it, ``activation_kind`` and ``nce``
        parsed from it, and ``low_mass`` and ``high_mass``, the outer bounds
        of the filter's scan ranges) or ``"trailer"`` (``hcd_energy_v``, a
        list of volts, several when the energy stepped within the scan;
        ``isolation_width``; ``injection_time_ms``).

        A field the scan does not hold is ``None``, and so is its source: a
        trailer without the label, a width or injection time the trailer
        holds as text (as :meth:`trailer_numbers`), a filter with no MS2
        event or no scan range. Each record is read from its own scan alone,
        so a missing value is never a neighbouring scan's.

        :raises NoScansFoundError: No MS2 scan is selected.
        """
        ...

    def ms2_centroids_for_scans(
        self, scan_indices: list[int]
    ) -> tuple[list[dict], list[float]]:
        """Per-scan centroids + TIC for explicit scan numbers:
        ``([{masses, intensities, resolutions, signal_to_noise, timestamp}], tics)``."""
        ...


# Field set returned by GetInstrumentData (excluding non-serializable
# ChannelLabels / Units). Kept here so every backend reports the same shape.
INSTRUMENT_FIELDS = (
    "Name",
    "Model",
    "SerialNumber",
    "SoftwareVersion",
    "HardwareVersion",
    "Flags",
    "AxisLabelX",
    "AxisLabelY",
    "IsValid",
    "HasAccurateMassPrecursors",
)

# Per-scan statistics fields, named as in Thermo's ScanStats. Every backend
# returns all of them; one it cannot read is None (see
# OPENTFRAW_UNAVAILABLE_SCAN_STATS).
SCAN_STAT_FIELDS = (
    "HighMass",
    "LowMass",
    "LongWavelength",
    "ShortWavelength",
    "BasePeakIntensity",
    "BasePeakMass",
    "TIC",
    "StartTime",
    "PacketCount",
    "NumberOfChannels",
    "ScanNumber",
    "ScanEventNumber",
    "SegmentNumber",
    "IsCentroidScan",
    "Frequency",
    "IsUniformTime",
    "AbsorbanceUnitScale",
    "WavelengthStep",
    "ScanType",
    "CycleNumber",
)

# SCAN_STAT_FIELDS that describe UV, PDA and analog detector data, with the
# values ScanStats holds for every MS scan. The MS scan index has no field for
# them, and the MS controller is the only one either backend reads, so the
# OpenTFRaw backend reports these same values.
MS_SCAN_DETECTOR_STATS = {
    "LongWavelength": 0.0,
    "ShortWavelength": 0.0,
    "NumberOfChannels": 0,
    "IsUniformTime": False,
    "AbsorbanceUnitScale": 0.0,
    "WavelengthStep": 0.0,
    "Frequency": 0.0,
}

# SCAN_STAT_FIELDS the OpenTFRaw backend reports as None at the pinned reader
# version. Only CycleNumber is left: opentfraw does not decode it anywhere.
# PacketCount and SegmentNumber are read from the scan index (data_size and
# scan_segment, exposed from 1.5.0); both equal Thermo's values on every scan
# measured, which test_backend_parity asserts per scan.
#
# How strong that is differs by field. PacketCount and ScanEventNumber are
# checked against values that actually vary -- the packet size differs per scan,
# and two corpus files run eight and four scan events, so the event was compared
# across 0..7 and a mapping off by a constant would have shown. Every file in
# reach is in segment 0, so SegmentNumber's agreement says the field is read
# from the right place but cannot rule out a constant offset.
OPENTFRAW_UNAVAILABLE_SCAN_STATS = ("CycleNumber",)

# The scan index writes this where a field was never set, and Thermo reports
# those as -1 for the scan event and 0 for the segment. It is what an
# acquisition started with no method loaded carries on every scan: 14 of the
# 185 files of the internal regression corpus, whose trailers say
# "Scan Event: 0". Both backends report -1 and 0 for them.
_SCAN_INDEX_UNSET = 0xFFFF

# Default number of scans sampled by acquisition_parameters(). The trailer is
# read per scan, so this is a cost/confidence trade: enough spread to catch a
# value that drifts over the run, few enough to stay negligible against peak
# detection.
_ACQUISITION_PARAM_SCANS = 5


def _json_safe(value):
    """Coerce a trailer value into something ``json.dump`` can write.

    Trailer values arrive as plain scalars from OpenTFRaw, as boxed .NET types
    from the Thermo DLLs, and occasionally as numpy scalars. ``.props`` is
    written with ``json.dump``, so anything not natively serializable is
    stringified rather than allowed to fail the whole file.
    """
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", errors="replace")
    # numpy (and .NET) scalars expose .item(); unwrap before the isinstance
    # checks below, since np.int64/np.bool_ do not subclass int/bool.
    if hasattr(value, "item") and not isinstance(value, (str, bool, int, float)):
        try:
            value = value.item()
        except Exception:
            return str(value)
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        # NaN/Infinity are accepted by Python's json but are not valid JSON.
        return value if math.isfinite(value) else str(value)
    return str(value)


def trailer_float(value) -> float | None:
    """A trailer value as a finite float, or None where it reads as none.

    OpenTFRaw gives trailer values as numbers, the Thermo library as text
    formatted in the current .NET culture. ``load_dotnet`` pins that to the
    invariant culture (``"-71050473.7320"``), but text captured before the
    pin is formatted in the culture of the server that read it, and is
    still read here: it may write a decimal comma (``"-71050473,7320"``)
    and, where the culture's data comes from ICU (sv-SE, nb-NO and others),
    the minus sign U+2212 rather than ``-``, in an exponent too. It writes
    no group separators, so a comma is always the decimal mark. A flag,
    empty or other text, and a non-finite number read as none.

    The text holds only the digits the library displays, so a number read
    from it is rounded. Read one to compute with from the file instead,
    with :meth:`ReaderBackend.trailer_numbers`; this is for a value already
    captured as text, such as a stream's ``acquisition_params``.

    :param value: One trailer value, as either reader gives it.
    :return: The number, or None.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip().replace(",", ".").replace("\u2212", "-")
        try:
            number = float(text)
        except ValueError:
            return None
    return number if math.isfinite(number) else None


def _stored_number(value) -> float | None:
    """A trailer value that is a stored number, as a finite float, or None.

    Both readers give a number the trailer stores as an int or a float:
    OpenTFRaw among the values of its trailer, the Thermo library from
    ``GetTrailerExtraValue``. Text is no number here, whatever it reads as,
    and neither is a switch, which they give as a bool.
    """
    if isinstance(value, bool) or not isinstance(
        value, (int, float, np.integer, np.floating)
    ):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _trailer_numbers(trailer: dict, labels: Iterable[str]) -> dict[str, float]:
    """:meth:`ReaderBackend.trailer_numbers` of a trailer read with its
    values typed, as OpenTFRaw reads every trailer."""
    numbers = {}
    for label in labels:
        number = _stored_number(trailer.get(label))
        if number is not None:
            numbers[label] = number
    return numbers


#: The trailer labels of an MS2 scan's isolation width, and of the
#: collision energy it was fragmented at, as text the instrument wrote.
MS2_ISOLATION_WIDTH = "MS2 Isolation Width:"
MS2_HCD_ENERGY = "HCD Energy V:"


def _common_isolation_width(widths: Iterable[float]) -> float | None:
    """The one isolation width these MS2 scans share, or ``None``.

    Rounded to six decimals first, away from the noise a 32-bit float
    carries into its 64-bit copy, so that identical widths dedupe. ``None``
    when the scans store more than one width, as the events of a targeted
    method may, or none at all.

    :param widths: The widths the scans' trailers store
        (:meth:`ReaderBackend.trailer_numbers`). A width a trailer holds as
        text is not among them.
    """
    distinct = {round(width, 6) for width in widths}
    return distinct.pop() if len(distinct) == 1 else None


def _isolation_width_counts(widths: Iterable[float]) -> list[dict]:
    """Every isolation width these MS2 scans used, with its scan count.

    ``[{"isolation_width": 1.0, "scan_count": 12}, ...]``, narrowest first,
    each width rounded as :func:`_common_isolation_width` rounds it, so the
    one width that function names is the one entry here when the scans
    share it.

    :param widths: The widths the scans' trailers store, one per scan that
        stores one.
    """
    counts: dict[float, int] = {}
    for width in widths:
        rounded = round(width, 6)
        counts[rounded] = counts.get(rounded, 0) + 1
    return [
        {"isolation_width": width, "scan_count": counts[width]}
        for width in sorted(counts)
    ]


def _ms2_isolation_widths(
    scan_idx_to_width: dict[int, float],
) -> tuple[float | None, dict[int, float]]:
    """``ms2_acquisition_info``'s widths: the common one and the per-scan ones.

    :raises ValueError: No scan stores a width. The message leaves its final
        period to the route's error handling, which appends one.
    """
    if not scan_idx_to_width:
        raise ValueError("No MS2 scan stores an isolation width")
    return _common_isolation_width(scan_idx_to_width.values()), scan_idx_to_width


#: The trailer label of the time an MS2 scan's ions were accumulated for.
MS2_INJECTION_TIME = "Ion Injection Time (ms):"

#: The numbers an MS2 scan record reads from the scan's trailer, as stored.
_MS2_RECORD_TRAILER_NUMBERS = (MS2_ISOLATION_WIDTH, MS2_INJECTION_TIME)

#: The fields of an MS2 scan record (:meth:`ReaderBackend.ms2_scan_records`),
#: each with where it is read from: the scan index, the scan's filter, or its
#: trailer.
MS2_SCAN_RECORD_SOURCES = {
    "scan_number": "index",
    "time_s": "index",
    "polarity": "filter",
    "precursor_mz": "filter",
    "activation": "filter",
    "activation_kind": "filter",
    "nce": "filter",
    "hcd_energy_v": "trailer",
    "isolation_width": "trailer",
    "low_mass": "filter",
    "high_mass": "filter",
    "injection_time_ms": "trailer",
    "tic": "index",
}

# One stage of an activation as _parse_ms2_event gives it: "hcd25.00", "etd".
_ACTIVATION_STAGE = re.compile(r"^([a-z]+)(\d+(?:\.\d+)?)?$")


def _activation_kind_and_nce(activation: str | None) -> tuple[str | None, float | None]:
    """The kind of an activation and its collision energy, as the filter
    renders them.

    ``"hcd25.00"`` is ``("hcd", 25.0)``. A chained activation names every
    stage, ``"cid30.00@hcd20.00"`` is ``("cid@hcd", None)``: it has an
    energy per stage, which ``activation`` keeps, and no one energy. One
    rendered without an energy (``"etd"``) has none either, and one whose
    energy does not read as a number has neither.
    """
    if not activation:
        return None, None
    stages = [_ACTIVATION_STAGE.match(stage) for stage in activation.split("@")]
    if not all(stages):
        return None, None
    kind = "@".join(stage.group(1) for stage in stages)
    energy = stages[0].group(2) if len(stages) == 1 else None
    return kind, None if energy is None else float(energy)


def _hcd_energy_volts(value) -> list[float] | None:
    """A trailer's ``"HCD Energy V:"`` as its volts, or None.

    The instrument writes one value per energy it stepped through within the
    scan, comma-separated (``"28.5,57.0,85.5"``); the Thermo library writes
    the text in the invariant culture, so no comma here is a decimal mark.
    An empty or unreadable value is None, never a part of it.
    """
    if value is None:
        return None
    parts = [part for part in str(value).split(",") if part.strip()]
    volts = [trailer_float(part) for part in parts]
    if not volts or any(v is None for v in volts):
        return None
    return volts


def _ms2_scan_record(
    scan_number: int,
    time_s: float,
    tic: float,
    filter_string: str | None,
    trailer_numbers: dict[str, float],
    hcd_energy: object,
) -> dict:
    """One MS2 scan's record, from what both backends read of it.

    :param scan_number: The scan's number, from 1.
    :param time_s: Its start time in seconds.
    :param tic: Its total ion current.
    :param filter_string: Its filter, as the backend renders it.
    :param trailer_numbers: The numbers its trailer stores under
        :data:`_MS2_RECORD_TRAILER_NUMBERS` (:meth:`ReaderBackend.trailer_numbers`);
        a label the trailer lacks is absent.
    :param hcd_energy: Its trailer's ``"HCD Energy V:"`` value as the backend
        reads it, None when the trailer has no such field.
    """
    event = _parse_ms2_event(filter_string or "")
    precursor_mz, activation = event if event else (None, None)
    activation_kind, nce = _activation_kind_and_nce(activation)
    parsed = parse_scan_filter(filter_string)
    ranges = parsed.scan_ranges
    record = {
        "scan_number": int(scan_number),
        "time_s": float(time_s),
        "polarity": parsed.polarity,
        "precursor_mz": precursor_mz,
        "activation": activation,
        "activation_kind": activation_kind,
        "nce": nce,
        "hcd_energy_v": _hcd_energy_volts(hcd_energy),
        "isolation_width": trailer_numbers.get(MS2_ISOLATION_WIDTH),
        "low_mass": min(low for low, _ in ranges) if ranges else None,
        "high_mass": max(high for _, high in ranges) if ranges else None,
        "injection_time_ms": trailer_numbers.get(MS2_INJECTION_TIME),
        "tic": float(tic),
    }
    record["sources"] = {
        field: None if record[field] is None else source
        for field, source in MS2_SCAN_RECORD_SOURCES.items()
    }
    return record


def _method_scan_event(index_event: int) -> int | None:
    """A scan's event as the acquisition method numbers it, or ``None``.

    The scan index counts a method's scan events from 0, where the method
    and the trailer's ``Scan Event:`` count them from 1; the two agree on
    every scan of every file of the internal regression corpus that records
    one. A file acquired with no method loaded records no event at all: its
    index holds :data:`_SCAN_INDEX_UNSET`, which the Thermo library reports
    as -1, and its trailers say 0. That is ``None`` here rather than a
    number, so that no caller can mistake it for an experiment.

    **Three conventions meet here, and this is the only bridge.** The scan
    index, and so the ``scan_event`` of the rows OpenTFRaw's scan selection
    filters, counts from 0 and holds :data:`_SCAN_INDEX_UNSET` where unset.
    ``ScanEventNumber`` in :meth:`ReaderBackend.scan_statistics` is the
    Thermo library's reading of the same word: from 0, with -1 where unset.
    The ``event`` of :meth:`ReaderBackend.scan_filters`, and the
    ``scan_event`` of a scan stream, count from 1 with ``None``. Anything
    that compares a stream's event with a scan's must do it on this side of
    the bridge.

    :param index_event: The scan index's event, as either backend reports it.
    :return: The event counted from 1, or ``None`` where none was recorded.
    """
    if index_event < 0 or index_event == _SCAN_INDEX_UNSET:
        return None
    return index_event + 1


def _method_experiment(
    index_segment: int, index_event: int
) -> tuple[int | None, int | None]:
    """A scan's ``(segment, event)`` as the acquisition method numbers them.

    A method numbers its scan events within each of its segments, so the
    pair is what names an experiment. Both are counted from 1
    (:func:`_method_scan_event`), and both are ``None`` where the file
    records no event.

    The segment needs the event to be read at all. Where it was never set
    the index holds :data:`_SCAN_INDEX_UNSET`, but the Thermo library reports
    that as 0, which is also its number for a method's first segment. So a
    scan with an event and no segment reads as segment 1 under either
    backend, and a scan with no event has no segment: on every file of the
    internal regression corpus the two words are set or unset together.

    That an event has its number within a segment is how the Thermo library
    addresses a method's events: ``IScanEvents``, the type of an open file's
    ``ScanEvents``, gives a count of ``Segments``, ``GetEventCount(segment)``
    for each, and ``GetEvent(segment, eventNumber)``. On every corpus file
    that records events, each scan's pair is one of the pairs that table
    holds. Every one of those files is in one segment, though, so that a
    second segment starts again at event 1 is read off that interface and
    not off a file.

    :param index_segment: The scan index's segment, as either backend
        reports it.
    :param index_event: The scan index's event, as either backend reports it.
    :return: ``(segment, event)``, each counted from 1, or ``(None, None)``.
    """
    event = _method_scan_event(index_event)
    if event is None:
        return None, None
    unset = index_segment < 0 or index_segment == _SCAN_INDEX_UNSET
    return (1 if unset else index_segment + 1), event


def _stream_clause(stream: str | None) -> str:
    """How a selection's error names the stream it asked for, if it did."""
    return "" if stream is None else f", stream='{stream}'"


def _scan_kind(scan: dict) -> tuple[int, str]:
    """A scan-table row's MS order and polarity: what the first scan is
    compared within when no stream is asked for."""
    return int(scan["ms_level"]), scan["polarity"]


def _sample_evenly(items: list, count: int) -> list:
    """Up to *count* items spread evenly across *items*, endpoints included."""
    if count <= 0 or not items:
        return []
    if len(items) <= count:
        return list(items)
    step = (len(items) - 1) / (count - 1) if count > 1 else 0
    return [items[round(i * step)] for i in range(count)]


def _summarize_acquisition_parameters(source: str, per_scan: list[dict]) -> dict:
    """Split sampled per-scan trailers into method-level and per-scan parameters.

    A trailer mixes settings that describe the acquisition *method* (resolution,
    AGC target, source voltages, application mode) with values measured per
    *scan* (ion injection time, charge state, precursor m/z). Only keys whose
    value is identical across every sampled scan are reported under
    ``constant`` -- those are the method-level candidates. Keys that differed
    are reported by name only under ``varying``, because one scan's measurement
    is not method metadata and storing it would invite exactly that mistake.

    Values are kept verbatim, so their type depends on the backend: Thermo's
    ``GetTrailerExtraInformation().Values`` is a .NET ``string[]`` and reports
    everything as text, while OpenTFRaw parses the same trailer into typed
    scalars. Normalising them here would mean deciding the type of 70+
    heterogeneous instrument fields, which is the schema call this capture
    exists to defer -- hence ``source``, so a reader can normalise per backend.
    Thermo's text is in the invariant culture (``load_dotnet``), but a capture
    made before that was pinned holds the format of the server that read it;
    :func:`trailer_float` reads a number from either.

    :param source: Backend that produced the trailers ("opentfraw"/"thermo").
    :param per_scan: Trailer dicts, one per sampled scan.
    :return: ``{"source", "scans_sampled", "constant", "varying"}``
    :rtype: dict
    """
    per_scan = [scan for scan in per_scan if scan]
    if not per_scan:
        return {"source": source, "scans_sampled": 0, "constant": {}, "varying": []}

    first, *rest = per_scan
    constant = {key: _json_safe(value) for key, value in first.items()}
    varying: set[str] = set()

    for scan in rest:
        for key in list(constant):
            if key not in scan or _json_safe(scan[key]) != constant[key]:
                del constant[key]
                varying.add(key)
        # A key absent from the first scan cannot be treated as constant.
        varying.update(key for key in scan if key not in constant)

    return {
        "source": source,
        "scans_sampled": len(per_scan),
        "constant": constant,
        "varying": sorted(varying),
    }


def _trailer_table(trailers: dict[int, dict]) -> dict:
    """Per-scan trailers as one table, in the shape ``scan_acquisition_settings``
    returns.

    A raw file lays out its trailer once for all of its scans, so every scan's
    trailer normally carries the same labels in the same order, and
    ``header_labels`` is those labels. Rows are filled by label rather than by
    position: a scan whose trailer lacks a label gets None there, and a scan
    with no trailer at all gets a row of None. The table keeps one label list
    and every scan keeps every label. A label only some scans carry is kept,
    in the order first met.

    :param trailers: ``{scan_number: {label: value}}``, in scan order.
    :return: ``{"header_labels": [...], "settings": {scan_number: [...]}}``
    :rtype: dict
    """
    header_labels = list(
        dict.fromkeys(label for trailer in trailers.values() for label in trailer)
    )
    settings = {
        scan: [trailer.get(label) for label in header_labels]
        for scan, trailer in trailers.items()
    }
    return {"header_labels": header_labels, "settings": settings}


def _scan_rows(statistics: dict[int, dict], trailers: dict[int, dict]) -> dict:
    """Per-scan statistics and trailers as one row per scan, in the shape
    ``scan_rows`` returns.

    A row is the scan's statistics followed by its trailer under the
    trailer's labels, aligned by :func:`_trailer_table` so that every row
    carries every label. It is the row
    :meth:`mascope_thermo.thermo.RawFileMetadataLegacy.to_dict` builds from
    ``scan_statistics`` and ``scan_acquisition_settings``.

    :param statistics: ``{scan_number: {field: value}}``, in scan order.
    :param trailers: ``{scan_number: {label: value}}`` for the same scans.
    :return: ``{scan_number: {field or label: value}}``
    :rtype: dict
    """
    table = _trailer_table(trailers)
    labels = table["header_labels"]
    return {
        scan: {**stats, **dict(zip(labels, table["settings"][scan]))}
        for scan, stats in statistics.items()
    }


def _scan_window(
    polarity: Polarity | None,
    t_min: float | None,
    t_max: float | None,
    first_scan: int | None,
    last_scan: int | None,
) -> Callable[[int, float, str | None], bool]:
    """The test ``scan_rows`` narrows the scans it describes by.

    One function for every backend, so that a window names the same scans
    whichever backend read the file.

    :raises PolarityError: ``polarity`` is neither ``"+"`` nor ``"-"``.
    :raises InvalidRangeError: A range ends before it starts.
    :return: ``holds(scan_number, start_time_s, polarity)``, true for a scan
        inside every bound given. Both ends of a range are inside it.
    """
    from mascope_thermo.thermo import InvalidRangeError, PolarityError

    if polarity and polarity not in ("-", "+"):
        raise PolarityError(
            f"Invalid polarity '{polarity}' provided. Polarity must be '+' or '-'."
        )
    if t_min is not None and t_max is not None and t_min > t_max:
        raise InvalidRangeError(
            f"Invalid time range: t_min={t_min} s > t_max={t_max} s"
        )
    if first_scan is not None and last_scan is not None and first_scan > last_scan:
        raise InvalidRangeError(
            f"Invalid scan range: first_scan={first_scan} > last_scan={last_scan}"
        )

    def holds(scan_number: int, start_time_s: float, scan_polarity: str | None):
        return (
            (not polarity or scan_polarity == polarity)
            and (t_min is None or start_time_s >= t_min)
            and (t_max is None or start_time_s <= t_max)
            and (first_scan is None or scan_number >= first_scan)
            and (last_scan is None or scan_number <= last_scan)
        )

    return holds


def _vendor_flags(centroid_stream) -> np.ndarray:
    """The :data:`CENTROID_FLAGS` of each centroid of a Thermo CentroidStream,
    its other PeakOptions bits cleared."""
    if centroid_stream is None or centroid_stream.Length == 0:
        return np.zeros(0, dtype=np.int64)
    return (
        np.fromiter(
            (int(flag) for flag in centroid_stream.Flags),
            dtype=np.int64,
            count=centroid_stream.Length,
        )
        & _CENTROID_FLAG_BITS
    )


def _centroids_meta(scans: Iterable[tuple[int, float, dict]]) -> dict:
    """``iter_centroids_meta``'s scans gathered into the dict ``centroids_meta``
    returns: ``{"time": [...], "data": [...]}``."""
    result = {"time": [], "data": []}
    for _, time_s, data in scans:
        result["time"].append(time_s)
        result["data"].append(data)
    return result


# Output grid resolution (constant ppm) for average_profile. Fine enough to
# sample per-peak FWHM (~4-8 ppm on Orbitrap) at many points while collapsing
# the between-scan jitter duplicates into one cell per native position.
_AVG_PROFILE_GRID_PPM = 0.2

_AVG_PROFILE_FREQ_NEWTON = 4  # Newton iterations for the m/z -> frequency inverse
_AVG_PROFILE_GAP_DF = 2.0  # zero a scan's interp beyond this * FFT bin from its samples
_AVG_PROFILE_END_DF = 0.5  # a scan's end samples reach grid points this * FFT bin out
_AVG_PROFILE_PEAK_GAP_DF = 1.5  # grid points further apart than this * FFT bin: a gap
_AVG_CENTROID_HEIGHT_PPM = 3.0  # window to source centroid height from profile apex
_AVG_CENTROID_HEIGHT_BAND = (0.85, 1.15)  # apply the apex only as a modest refinement
_AVG_CENTROID_MERGE_FWHM = 0.5  # merge centroids whose gap is below this * local FWHM
# ... or below this, if the scans hold one or the other side, not both:
_AVG_CENTROID_EXCLUSIVE_MERGE_FWHM = 1.5
_AVG_CENTROID_EXCLUSIVE_OVERLAP = 0.2  # max share of the smaller side in shared scans
_AVG_CENTROID_EXCLUSIVE_COVERAGE = 0.6  # min fraction of the scans the two sides span
_AVG_CENTROID_EXCLUSIVE_MIN_SIDE = 0.35  # min fraction of the scans on each side
_AVG_CENTROID_EXCLUSIVE_MIN_ALTERNATIONS = (
    2  # side changes along the scans; a hand-over is 1
)
# min per-scan S:N on each side; below it a real ion's label often misses a scan
_AVG_CENTROID_EXCLUSIVE_MIN_SN = 10.0
# cap on a label's resolution, times its scan's median at that m/z
# (_bound_label_resolutions)
_AVG_CENTROID_RESOLUTION_MAX_RATIO = 2.0
_ZEROFILL_GAP_FACTOR = 4.0  # relative step > this * the median one: a cluster boundary
_ZEROFILL_EDGE_PPM = 2.0  # place baseline zeros this far outside each cluster edge


def _label_peaks(
    centroid_scan,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Extract ``(masses, intensities, resolutions, signal_to_noise)`` from a
    Thermo CentroidScan's label peaks, or four empty arrays if there are none.
    """
    if centroid_scan is None or centroid_scan.Length == 0:
        return (
            np.array([], dtype=np.float64),
            np.array([], dtype=np.float64),
            np.array([], dtype=np.float64),
            np.array([], dtype=np.float64),
        )
    peaks = centroid_scan.GetLabelPeaks()
    n = len(peaks)
    return (
        np.fromiter((c.Mass for c in peaks), dtype=np.float64, count=n),
        np.fromiter((c.Intensity for c in peaks), dtype=np.float64, count=n),
        np.fromiter((c.Resolution for c in peaks), dtype=np.float64, count=n),
        np.fromiter((c.SignalToNoise for c in peaks), dtype=np.float64, count=n),
    )


def _ppm_bin(
    mz: np.ndarray,
    intensity: np.ndarray,
    extras: list[np.ndarray],
    ppm: float,
    groups: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, list[np.ndarray], np.ndarray, list | None]:
    """Greedily cluster ``(mz, intensity)`` points within ``ppm`` and aggregate.

    Points (pooled across scans) are sorted by m/z; a new bin starts wherever
    the gap to the previous point exceeds ``ppm`` (relative to the lower m/z).
    Per bin: intensity-weighted mean m/z, summed intensity, and an
    intensity-weighted mean of each array in ``extras`` (e.g. resolution, S:N).
    Vectorized with ``np.add.reduceat`` so it scales to the hundreds of
    thousands of profile points a multi-scan window produces.

    Returns ``(binned_mz, summed_intensity, [binned_extra, ...], counts,
    members)`` where ``counts`` is the number of pooled points in each bin (=
    scans contributing a centroid, used to scale the averaged S:N) and
    ``members`` is ``(scans, intensities, starts, ends)``: the ``groups`` id
    and the intensity of every point in bin order, and where each bin starts
    and ends in them -- or None when ``groups`` is not given. Nothing is
    sliced up front; a consumer takes the bins it looks at.
    """
    empty = np.array([], dtype=np.float64)
    if mz.size == 0:
        empty_idx = np.array([], dtype=np.intp)
        return (
            empty,
            empty,
            [empty for _ in extras],
            empty,
            None if groups is None else (empty_idx, empty, empty_idx, empty_idx),
        )

    order = np.argsort(mz, kind="stable")
    mz = mz[order]
    intensity = intensity[order]
    extras = [e[order] for e in extras]

    if mz.size == 1:
        starts = np.array([0])
    else:
        gap_ppm = np.diff(mz) / mz[:-1] * 1e6
        starts = np.concatenate(([0], np.flatnonzero(gap_ppm > ppm) + 1))

    members = (
        None
        if groups is None
        else (groups[order], intensity, starts, np.append(starts[1:], mz.size))
    )
    counts = np.diff(np.append(starts, mz.size))
    isum = np.add.reduceat(intensity, starts)
    # Guard against zero-intensity bins (fall back to a plain mean for m/z and
    # the extras there).
    safe = np.where(isum > 0, isum, 1.0)
    nonzero = isum > 0

    wmz = np.add.reduceat(mz * intensity, starts) / safe
    plain_mz = np.add.reduceat(mz, starts) / counts
    binned_mz = np.where(nonzero, wmz, plain_mz)

    binned_extras = []
    for e in extras:
        we = np.add.reduceat(e * intensity, starts) / safe
        plain_e = np.add.reduceat(e, starts) / counts
        binned_extras.append(np.where(nonzero, we, plain_e))

    return binned_mz, isum, binned_extras, counts.astype(np.float64), members


def _bound_label_resolutions(mz: np.ndarray, resolution: np.ndarray) -> np.ndarray:
    """One Orbitrap scan's label resolutions, capped at what the scan gives.

    An Orbitrap's resolution falls as one over the square root of m/z, so
    ``resolution * sqrt(mz)`` is about the same for every label of a scan.
    The labels the instrument flags Exception, its side lobes, can carry a
    resolution far above that: on the published demo raws 1.7 % of the MS1
    labels sit more than twice above their scan's median, almost all of them
    flagged, and single ones read up to 8e8 at m/z 229. Averaged into a peak,
    one such label made its resolution millions (GitHub #2780), so its width,
    its area and its Exception-flag window shrank to nothing. The Thermo
    backend re-centroids the averaged profile and measures the real width.

    Each label is capped at ``_AVG_CENTROID_RESOLUTION_MAX_RATIO`` times the
    scan's median at its m/z, the median taken over the labels that have a
    resolution. Labels below the cap are kept as written: a broad peak is
    real. Capping rather than replacing keeps a peak the scan
    resolves better than its median, which Thermo's re-centroid also reads
    narrow: on the demo raws no averaged peak then reads more than three times
    Thermo's resolution, against 187 before, and none falls further below it.

    :param mz: The scan's label m/z.
    :param resolution: Their resolutions, finite.
    :return: The resolutions, capped.
    """
    valid = resolution > 0
    if not valid.any():
        return resolution
    root = np.sqrt(mz)
    cap = (
        _AVG_CENTROID_RESOLUTION_MAX_RATIO
        * np.median(resolution[valid] * root[valid])
        / root
    )
    return np.minimum(resolution, cap)


def _raise_if_unfinished(datafile_path: str, cause: BaseException) -> None:
    """Name a failure to open as an unfinished acquisition, when it is one.

    Neither reader reports a file written without a run header as what it is.
    OpenTFRaw fails on an address it read from the wrong place, the Thermo
    library on a file with no MS controller to select, and both look like any
    other failure to open. So the file itself is asked
    (:func:`mascope_thermo.run_header.records_no_run_header`), and only once
    a reader has already failed on it: the question costs a file that opens
    nothing, and cannot be why one does not.

    :param datafile_path: Path to the raw file the reader could not open.
    :param cause: The reader's own error, kept as the cause.
    :raises UnfinishedAcquisitionError: When the file records no run header.
    """
    if not records_no_run_header(datafile_path):
        return
    from mascope_thermo.thermo import UnfinishedAcquisitionError

    raise UnfinishedAcquisitionError(
        "No scans found: the file records no run header, so the acquisition "
        "was never finished."
    ) from cause


# The scan ranges that close a filter, "[40.0000-600.0000]" or several
# separated by ", ", as mascope_thermo.scan_filter finds them.
_FILTER_RANGES = re.compile(r"\[([^\[\]]*)\]\s*$")


def _thermo_filter_text(scan_filter) -> str:
    """A scan's filter as the Thermo library renders it, its scan ranges as
    OpenTFRaw renders them.

    The method holds a range bound as a double (``181.636952``), and the
    Thermo library rounds that to four decimals (``181.6370``). OpenTFRaw
    reads the bound as a single-precision float (``181.636948``), as the
    scan index stores it, and its four decimals can differ in the last one
    (``181.6369``). The parser normalises the text to four decimals but cannot
    undo a rounding, so the two backends keyed such a stream apart (GitHub
    #2658). Each bound is narrowed to single precision here before it is
    written, which gives OpenTFRaw's text: on the internal regression corpus,
    every MS2 stream of the files that differed.

    A filter whose text closes on as many ranges as the filter holds gets them
    rewritten; any other is left as the library renders it.

    :param scan_filter: The scan's ``IScanFilter``.
    :return: The filter text.
    """
    text = scan_filter.ToString()
    count = int(scan_filter.MassRangeCount)
    match = _FILTER_RANGES.search(text)
    if not match or match.group(1).count(",") + 1 != count:
        return text
    ranges = (scan_filter.GetMassRange(k) for k in range(count))
    rendered = ", ".join(
        f"{float(np.float32(r.Low)):.4f}-{float(np.float32(r.High)):.4f}"
        for r in ranges
    )
    return f"{text[: match.start()]}[{rendered}]"


class ThermoBackend:
    """:class:`ReaderBackend` backed by Thermo RawFileReader via pythonnet.

    Wraps the existing ``RawFileManager`` + ``ScanSelector`` machinery in
    :mod:`mascope_thermo.thermo` (imported lazily to avoid an import cycle).
    """

    def __init__(self, datafile_path: str):
        self.datafile_path = datafile_path
        self._mgr = None
        self._raw = None
        self._stream_keys: list[str] | None = None
        self._number_fields: dict[str, int] | None = None

    def __enter__(self) -> ThermoBackend:
        from mascope_thermo.thermo import RawFileManager

        self._mgr = RawFileManager(self.datafile_path)
        try:
            self._raw = self._mgr.__enter__()
        except Exception as e:
            # The library opens such a file and fails selecting its MS
            # controller, so the handle it took has to be given back here.
            self._mgr.__exit__(None, None, None)
            self._mgr = None
            _raise_if_unfinished(self.datafile_path, e)
            raise
        return self

    def __exit__(self, *exc) -> None:
        try:
            if self._mgr is not None:
                self._mgr.__exit__(*exc)
        finally:
            self._mgr = None
            self._raw = None
            self._stream_keys = None
            self._number_fields = None

    def _selector(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ):
        from mascope_thermo.thermo import ScanSelector

        return ScanSelector(
            self._raw,
            polarity=polarity,
            t_min=t_min,
            t_max=t_max,
            ms_type=ms_type,
            stream=stream,
            stream_keys=None if stream is None else self._scan_stream_keys(),
        )

    def _scan_stream_keys(self) -> list[str]:
        """Every scan's stream key, in scan order, read once per open file."""
        if self._stream_keys is None:
            from mascope_thermo.streams import scan_stream_keys

            self._stream_keys = scan_stream_keys(self)
        return self._stream_keys

    def polarities(self) -> set[str]:
        out: set[str] = set()
        for scan_filter in self._selector(ms_type=None).raw_scan_filters:
            verbose = scan_filter.Polarity.ToString()
            if verbose == "Positive":
                out.add("+")
            elif verbose == "Negative":
                out.add("-")
        return out

    def scan_times(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> np.ndarray:
        return self._selector(polarity, t_min, t_max, ms_type, stream).scan_times

    def tic_per_scan(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        selector = self._selector(polarity, t_min, t_max, ms_type, stream)
        times = selector.scan_times
        tic = np.asarray(
            [
                self._raw.GetScanStatsForScanNumber(i).TIC
                for i in selector.scan_indices_1based
            ],
            dtype=np.float64,
        )
        return times, tic

    def instrument_details(self) -> dict:
        data = self._raw.GetInstrumentData()
        return {field: getattr(data, field) for field in INSTRUMENT_FIELDS}

    def num_scans(self) -> int:
        return self._raw.RunHeaderEx.SpectraCount

    def created(self):
        from datetime import datetime

        d = self._raw.CreationDate
        return datetime(d.Year, d.Month, d.Day, d.Hour, d.Minute, d.Second)

    def method_file(self) -> str:
        return str(self._raw.SampleInformation.InstrumentMethodFile or "")

    def scan_acquisition_settings(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> dict:
        # The file defines its trailer's labels once for all of its scans
        # (GetTrailerExtraHeaderInformation), so each scan's values line up
        # with the first scan's labels by position.
        selector = self._selector(polarity, t_min, t_max, ms_type, stream)
        settings: dict[int, list] = {}
        header_labels = None
        for i in selector.scan_indices_1based:
            header = self._raw.GetTrailerExtraInformation(i)
            if header_labels is None:
                header_labels = list(header.Labels)
            settings[i] = list(header.Values)
        return {"header_labels": header_labels, "settings": settings}

    def acquisition_parameters(
        self,
        max_scans: int = _ACQUISITION_PARAM_SCANS,
        scan_numbers: list[int] | None = None,
    ) -> dict:
        if scan_numbers is None:
            scan_numbers = self._selector(None, None, None, "Ms").scan_indices_1based
        per_scan = [
            self.scan_trailer(i) for i in _sample_evenly(list(scan_numbers), max_scans)
        ]
        return _summarize_acquisition_parameters("thermo", per_scan)

    def scan_filters(self) -> list[dict]:
        selector = self._selector(ms_type=None)
        rows = []
        for scan_number, scan_filter, stats in zip(
            selector.all_scan_indices,
            selector.raw_scan_filters,
            selector.raw_scan_stats,
        ):
            segment, event = _method_experiment(
                int(stats.SegmentNumber), int(stats.ScanEventNumber)
            )
            rows.append(
                {
                    "scan": scan_number,
                    "time_s": stats.StartTime * _SECONDS_PER_MINUTE,
                    "filter": _thermo_filter_text(scan_filter),
                    "segment": segment,
                    "event": event,
                }
            )
        return rows

    def scan_trailer(self, scan_number: int) -> dict:
        header = self._raw.GetTrailerExtraInformation(scan_number)
        return dict(zip(list(header.Labels), list(header.Values)))

    def _trailer_number_fields(self) -> dict[str, int]:
        """``{label: field index}`` of the trailer's fields that store a
        number, read once per open file."""
        if self._number_fields is None:
            # The file defines its trailer's fields once for all of its
            # scans, each with a label and a DataType. IsNumeric is the
            # library's reading of that type: the integer and floating-point
            # types are numbers, and text, switches and section headings are
            # not. A label the trailer repeats is read at its last field, the
            # one scan_trailer's dict keeps.
            fields = {
                item.Label: (index, item.IsNumeric)
                for index, item in enumerate(
                    self._raw.GetTrailerExtraHeaderInformation()
                )
            }
            self._number_fields = {
                label: index for label, (index, numeric) in fields.items() if numeric
            }
        return self._number_fields

    def trailer_numbers(
        self,
        scan_number: int,
        labels: Iterable[str],
        trailer: dict | None = None,
    ) -> dict[str, float]:
        # GetTrailerExtraValue gives the field's stored value, a .NET double
        # or integer that pythonnet hands over as a float or an int, where
        # scan_trailer's text, and so a trailer given, is formatted from it
        # and rounded. It is a call into the library per value, which costs
        # far less than the scan's whole trailer as text.
        fields = self._trailer_number_fields()
        numbers = {}
        for label in labels:
            index = fields.get(label)
            if index is None:
                continue
            number = _stored_number(self._raw.GetTrailerExtraValue(scan_number, index))
            if number is not None:
                numbers[label] = number
        return numbers

    def status_log(self, scan_number: int) -> dict | None:
        # The library keeps the log by time and gives the record nearest the
        # scan's start. A file without one, or a library that cannot read
        # it, gives no record rather than failing the caller.
        try:
            entry = self._raw.GetStatusLogForRetentionTime(
                self._raw.RetentionTimeFromScanNumber(scan_number)
            )
            labels, values = list(entry.Labels), list(entry.Values)
        except Exception:
            return None
        return dict(zip(labels, values)) or None

    def scan_statistics(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> dict:
        selector = self._selector(polarity, t_min, t_max, ms_type, stream)
        return {
            scan_index: {
                **{
                    name: getattr(selector.raw_scan_stats[scan_index - 1], name)
                    for name in SCAN_STAT_FIELDS
                },
                # Scan type isn't in ScanStats; read it from the filter.
                "MsType": selector.raw_scan_filters[scan_index - 1].MSOrder.ToString(),
            }
            for scan_index in selector.scan_indices_1based
        }

    def scan_rows(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        first_scan: int | None = None,
        last_scan: int | None = None,
    ) -> dict[int, dict]:
        holds = _scan_window(polarity, t_min, t_max, first_scan, last_scan)
        # The selector is asked for nothing but the file's own scan list, as
        # in scan_filters(): its selection would drop an outlier first scan.
        selector = self._selector(ms_type=None)
        statistics: dict[int, dict] = {}
        for scan_number, scan_filter, stats in zip(
            selector.all_scan_indices,
            selector.raw_scan_filters,
            selector.raw_scan_stats,
        ):
            scan_polarity = {"Positive": "+", "Negative": "-"}.get(
                scan_filter.Polarity.ToString()
            )
            if not holds(
                scan_number, stats.StartTime * _SECONDS_PER_MINUTE, scan_polarity
            ):
                continue
            statistics[scan_number] = {
                **{name: getattr(stats, name) for name in SCAN_STAT_FIELDS},
                "MsType": scan_filter.MSOrder.ToString(),
            }
        return _scan_rows(
            statistics, {scan: self.scan_trailer(scan) for scan in statistics}
        )

    def scan_indices(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> list[int]:
        return self._selector(
            polarity, t_min, t_max, ms_type, stream
        ).scan_indices_1based

    def centroids_per_scan(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = None,
        mz_min: float | None = None,
        mz_max: float | None = None,
        stream: str | None = None,
        exclude: Iterable[str] = (),
    ) -> list[dict]:
        from mascope_thermo.thermo import _validate_mz_range

        excluded = centroid_flag_mask(exclude)
        mz_min, mz_max = _validate_mz_range(self._raw, mz_min, mz_max)
        selector = self._selector(polarity, t_min, t_max, ms_type, stream)

        out: list[dict] = []
        for scan_number, scan, timestamp in zip(
            selector.scan_indices_1based, selector.scans, selector.scan_times
        ):
            masses, intensities, resolutions, signal_to_noise = _label_peaks(
                scan.CentroidScan
            )
            flags = _vendor_flags(scan.CentroidScan)
            mask = (
                (mz_min <= masses)
                & (masses <= mz_max)
                & _has_label_data(resolutions, signal_to_noise)
                & ((flags & excluded) == 0)
            )
            out.append(
                {
                    "scan": scan_number,
                    "masses": masses[mask],
                    "intensities": intensities[mask],
                    "resolutions": resolutions[mask],
                    "signal_to_noise": signal_to_noise[mask],
                    "flags": flags[mask],
                    "timestamp": timestamp,
                }
            )
        return out

    def centroid_flags(self, scan_number: int) -> np.ndarray:
        # Reference and exception peaks included, as everywhere else here
        # (RawFileManager sets IncludeReferenceAndExceptionData).
        return _vendor_flags(self._raw.GetCentroidStream(scan_number, True))

    def centroid_masses(self, scan_number: int) -> np.ndarray:
        # The stream centroid_flags reads, so the masses are in its order.
        stream = self._raw.GetCentroidStream(scan_number, True)
        if stream is None or stream.Length == 0:
            return np.zeros(0, dtype=np.float64)
        return np.frombuffer(stream.Masses).copy()

    def average_centroids(
        self,
        scan_indices: list[int],
        ppm: int = 1,
        average: bool = False,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        from mascope_thermo.thermo import _average_scans_centroids

        masses, intensities, resolutions, signal_to_noise = _average_scans_centroids(
            self._raw, scan_indices, ppm=ppm, average=average
        )
        # The library keeps a label of infinite resolution in the average too
        # (its intensity 0 there); OpenTFRaw pools none to begin with.
        keep = _has_label_data(resolutions, signal_to_noise)
        return (
            masses[keep],
            intensities[keep],
            resolutions[keep],
            signal_to_noise[keep],
        )

    def centroids_meta(self, exclude: Iterable[str] = ()) -> dict:
        return _centroids_meta(self.iter_centroids_meta(exclude))

    def iter_centroids_meta(
        self, exclude: Iterable[str] = ()
    ) -> Iterator[tuple[int, float, dict]]:
        # The Thermo library hands over the scans of a selection together
        # (selector.scans), so here only their conversion to lists - most of
        # what a scan costs in Python - waits for the scan's turn.
        excluded = centroid_flag_mask(exclude)
        selector = self._selector(ms_type=None)
        for scan_number, timestamp, scan in zip(
            selector.scan_indices_1based, selector.scan_times, selector.scans
        ):
            centroid_scan = scan.CentroidScan
            if centroid_scan is not None and centroid_scan.Length > 0:
                mzs = np.frombuffer(centroid_scan.Masses)
                intensities = np.frombuffer(centroid_scan.Intensities)
                resolutions = np.frombuffer(centroid_scan.Resolutions)
                noises = np.frombuffer(centroid_scan.Noises)
                flags = _vendor_flags(centroid_scan)

                valid = (
                    np.isfinite(resolutions)
                    & (resolutions > 0)
                    & np.isfinite(intensities)
                    & (intensities > 0)
                    & ((flags & excluded) == 0)
                )
                mzs = mzs[valid].tolist()
                intensities = intensities[valid].tolist()
                resolutions = resolutions[valid].tolist()
                noises = noises[valid].tolist()
                flags = flags[valid].tolist()
            else:
                mzs = []
                intensities = []
                resolutions = []
                noises = []
                flags = []
            yield (
                scan_number,
                timestamp,
                {
                    "scan": scan_number,
                    "intensities": intensities,
                    "mzs": mzs,
                    "resolutions": resolutions,
                    "noises": noises,
                    "flags": flags,
                },
            )

    def mass_range(self) -> tuple[float, float]:
        header = self._raw.RunHeaderEx
        return header.LowMass, header.HighMass

    def run_time_range(self) -> tuple[float, float]:
        header = self._raw.RunHeaderEx
        return (
            header.StartTime * _SECONDS_PER_MINUTE,
            header.EndTime * _SECONDS_PER_MINUTE,
        )

    def scan_profile(self, scan_number: int) -> tuple[np.ndarray, np.ndarray]:
        from ThermoFisher.CommonCore.Data import Extensions

        # The scan profile_per_scan reads its segmented scan from.
        scan = list(Extensions.GetScans(self._raw, scan_number, scan_number))[0]
        return (
            np.frombuffer(scan.SegmentedScan.Positions).copy(),
            np.frombuffer(scan.SegmentedScan.Intensities).copy(),
        )

    def profile_per_scan(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        mz_min: float | None = None,
        mz_max: float | None = None,
        stream: str | None = None,
    ) -> tuple[list[np.ndarray], list[np.ndarray], np.ndarray]:
        from mascope_thermo.thermo import _validate_mz_range

        mz_min, mz_max = _validate_mz_range(self._raw, mz_min, mz_max)
        selector = self._selector(polarity, t_min, t_max, ms_type, stream)

        scan_mzs: list[np.ndarray] = []
        scan_specs: list[np.ndarray] = []
        for scan in selector.scans:
            positions = np.frombuffer(scan.SegmentedScan.Positions)
            intensities = np.frombuffer(scan.SegmentedScan.Intensities)
            mz_mask = np.logical_and(mz_min <= positions, positions <= mz_max)
            scan_mzs.append(positions[mz_mask])
            scan_specs.append(intensities[mz_mask])
        return scan_mzs, scan_specs, selector.scan_times

    def average_profile(
        self,
        scan_indices: list[int],
        ppm: int = 1,
        average: bool = False,
    ) -> tuple[np.ndarray, np.ndarray, int]:
        from System.Collections.Generic import List
        from ThermoFisher.CommonCore.Data import Extensions, ToleranceUnits
        from ThermoFisher.CommonCore.Data.Business import MassOptions

        dotnet_indices = List[int]()
        for index in scan_indices:
            dotnet_indices.Add(index)

        average_scan = Extensions.AverageScans(
            self._raw, dotnet_indices, MassOptions(ppm, ToleranceUnits.ppm)
        )
        segmented = average_scan.SegmentedScan
        num_combined = average_scan.ScansCombined
        mz = np.frombuffer(segmented.Positions)
        intensities = np.frombuffer(segmented.Intensities)
        if not average:
            intensities = intensities * num_combined
        return mz, intensities, num_combined

    def xic(
        self,
        mzs,
        ppm: float = 5,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        from ThermoFisher.CommonCore.Data.Business import (
            ChromatogramSignal,
            ChromatogramTraceSettings,
            Range,
            TraceType,
        )

        mzs = np.asarray(mzs, dtype=float)
        selector = self._selector(polarity, t_min, t_max, ms_type, stream)
        selected_scans = selector.scan_indices_1based

        intensities = np.zeros((len(mzs), len(selected_scans)), dtype=np.float64)
        mz_lows = mzs - (mzs * ppm / 1e6)
        mz_highs = mzs + (mzs * ppm / 1e6)

        settings = []
        for mz_low, mz_high in zip(mz_lows, mz_highs):
            mz_range = Range()
            mz_range.Low = mz_low
            mz_range.High = mz_high
            setting = ChromatogramTraceSettings(TraceType.MassRange)
            setting.MassRanges = [mz_range]
            settings.append(setting)

        # -1, -1 -> the chromatogram's full scan range. Align each trace to the
        # selected scans by scan number, not positionally: on some files Thermo's
        # GetChromatogramData under-covers the scan list (it can return points for
        # only a subset, even a single scan), which made positional slicing
        # overrun. Scans a trace does not cover are filled below.
        chromatogram = self._raw.GetChromatogramData(settings, -1, -1)
        traces = ChromatogramSignal.FromChromatogramData(chromatogram)
        rows: list[np.ndarray] = []
        has_gaps = False
        for trace in traces:
            scans = np.fromiter(
                trace.Scans, dtype=np.int64, count=len(trace.Scans)
            ).tolist()
            values = np.fromiter(
                trace.Intensities, dtype=np.float64, count=len(trace.Intensities)
            ).tolist()
            by_scan = dict(zip(scans, values))
            row = np.array(
                [by_scan.get(sn, np.nan) for sn in selected_scans], dtype=np.float64
            )
            has_gaps = has_gaps or bool(np.isnan(row).any())
            rows.append(row)

        # Where GetChromatogramData under-covered scans, fill the gaps with the
        # per-scan centroid-window sum -- the same quantity it returns where it
        # does have data -- so the XIC spans every selected scan. Only read the
        # centroids when there is actually a gap (the common path has none).
        if has_gaps:
            per_scan = self.centroids_per_scan(
                polarity=polarity,
                t_min=t_min,
                t_max=t_max,
                ms_type=ms_type,
                stream=stream,
            )
            scan_centroids = [(d["masses"], d["intensities"]) for d in per_scan]
            for i, row in enumerate(rows):
                for j in np.flatnonzero(np.isnan(row)):
                    mz_arr, int_arr = scan_centroids[j]
                    in_window = (mz_arr >= mz_lows[i]) & (mz_arr <= mz_highs[i])
                    row[j] = float(int_arr[in_window].sum())

        for i, row in enumerate(rows):
            intensities[i] = np.nan_to_num(row, nan=0.0)

        return intensities, selector.scan_times

    def ms2_events_by_scan(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
    ) -> dict[int, tuple[float, str]]:
        selector = self._selector(polarity, t_min, t_max, ms_type="Ms2")
        out: dict[int, tuple[float, str]] = {}
        for scan_idx, scan_filter in zip(
            selector.scan_indices_1based, selector.scan_filters, strict=True
        ):
            event = _parse_ms2_event(scan_filter.ToString())
            if event:
                out[scan_idx] = event
        return out

    def ms2_acquisition_info(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
    ) -> tuple[float | None, dict[int, float], dict[int, str]]:
        acq = self.scan_acquisition_settings(polarity, t_min, t_max, ms_type="Ms2")
        # Some instruments label the energy otherwise ("HCD Energy:",
        # "HCD Energy eV:"); their scans have none here, as under OpenTFRaw.
        labels = acq["header_labels"] or []
        hcd_label_idx = (
            labels.index(MS2_HCD_ENERGY) if MS2_HCD_ENERGY in labels else None
        )

        # The HCD energy is text the instrument wrote; the width is a number
        # it stored, read as stored rather than from the text.
        scan_idx_to_width: dict[int, float] = {}
        scan_idx_to_hcd: dict[int, str] = {}
        for scan_idx, trailer_values in acq["settings"].items():
            width = self.trailer_numbers(scan_idx, (MS2_ISOLATION_WIDTH,))
            if MS2_ISOLATION_WIDTH in width:
                scan_idx_to_width[scan_idx] = width[MS2_ISOLATION_WIDTH]
            hcd = None if hcd_label_idx is None else trailer_values[hcd_label_idx]
            scan_idx_to_hcd[scan_idx] = "" if hcd is None else str(hcd)
        return *_ms2_isolation_widths(scan_idx_to_width), scan_idx_to_hcd

    def ms2_scan_records(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
    ) -> list[dict]:
        selector = self._selector(polarity, t_min, t_max, ms_type="Ms2")
        records = []
        for scan_idx, scan_filter, scan_stats in zip(
            selector.scan_indices_1based,
            selector.scan_filters,
            selector.scan_stats,
            strict=True,
        ):
            records.append(
                _ms2_scan_record(
                    scan_idx,
                    scan_stats.StartTime * _SECONDS_PER_MINUTE,
                    scan_stats.TIC,
                    _thermo_filter_text(scan_filter),
                    self.trailer_numbers(scan_idx, _MS2_RECORD_TRAILER_NUMBERS),
                    self.scan_trailer(scan_idx).get(MS2_HCD_ENERGY),
                )
            )
        return records

    def ms2_centroids_for_scans(
        self, scan_indices: list[int]
    ) -> tuple[list[dict], list[float]]:
        from ThermoFisher.CommonCore.Data import Extensions

        from mascope_thermo.thermo import SECONDS_PER_MINUTE

        centroids: list[dict] = []
        tic_values: list[float] = []
        for scan_idx in scan_indices:
            scan_obj = list(Extensions.GetScans(self._raw, scan_idx, scan_idx))[0]
            stats = self._raw.GetScanStatsForScanNumber(scan_idx)
            masses, intensities, resolutions, signal_to_noise = _label_peaks(
                scan_obj.CentroidScan
            )
            centroids.append(
                {
                    "masses": masses,
                    "intensities": intensities,
                    "resolutions": resolutions,
                    "signal_to_noise": signal_to_noise,
                    "timestamp": stats.StartTime * SECONDS_PER_MINUTE,
                }
            )
            tic_values.append(float(stats.TIC))
        return centroids, tic_values


class OpenTFRawBackend:
    """:class:`ReaderBackend` backed by the open-source OpenTFRaw reader.

    Reads centroids, profiles and metadata directly from OpenTFRaw, and
    reimplements in NumPy the operations Thermo's .NET library computes natively
    (ppm-binned averaging, the XIC). The profile, per-peak label and scan-event
    accessors it relies on are provided by the ``opentfraw`` package.
    """

    def __init__(self, datafile_path: str):
        self.datafile_path = datafile_path
        self._raw = None
        self._scans: list[dict] | None = None
        self._stream_keys: list[str] | None = None

    def __enter__(self) -> OpenTFRawBackend:
        import opentfraw

        try:
            self._raw = opentfraw.RawFile(self.datafile_path)
        except OSError as e:
            _raise_if_unfinished(self.datafile_path, e)
            raise
        return self

    def __exit__(self, *exc) -> None:
        self._raw = None
        self._scans = None
        self._stream_keys = None

    # -- scan selection: mirrors thermo.ScanSelector over OpenTFRaw scan dicts --

    def _all_scans(self) -> list[dict]:
        """Every scan's metadata, in scan order, without its peaks.

        ``scan_table()`` reads the scan index and the scan events and no peak
        data at all, where ``iter_scans()`` decodes every scan's arrays -- for
        a selection that only ever looks at times, polarities and MS orders,
        and throws the arrays away. The rows carry the same keys minus ``mz``
        and ``intensity``; the one caller that wants peaks (:meth:`xic`) reads
        them per scan, for the scans it selected.

        The scans' analyzers are judged here, on the table read anyway, so
        opening a file costs what it did and every selection is judged.

        :raises MisreadScanEventsError: When the file's scan events are
            misread (:mod:`mascope_thermo.scan_events`).
        """
        if self._scans is None:
            table = self._raw.scan_table()
            refuse_misread_analyzers(
                self._raw.instrument_model, table.get("analyzer", ())
            )
            columns = list(table)
            self._scans = [
                dict(zip(columns, values))
                for values in zip(*(table[name] for name in columns))
            ]
        return self._scans

    @staticmethod
    def _bad_first_scan(scans: list[dict]) -> bool:
        """Whether the first of ``scans``, the scans it is compared with, is
        an outlier among them, by the rule both backends share
        (:func:`mascope_thermo.first_scan.is_outlier`), so they select the
        same scans: a Mascope-side guard for a common Thermo raw-file quirk,
        a first scan whose spectrum is scaled up as a whole."""
        if not scans:
            return False
        tic = [s["total_ion_current"] for s in scans]
        # The experiment that recorded a scan: its filter, and its method
        # segment and scan event, which tell apart two experiments one
        # filter names (as the stream keys do)
        experiments = [
            (s.get("filter_string"), s.get("scan_segment"), s.get("scan_event"))
            for s in scans
        ]
        alike = [experiment == experiments[0] for experiment in experiments]
        return first_scan_is_outlier(tic, alike)

    def _scan_stream_keys(self) -> list[str]:
        """Every scan's stream key, in scan order, read once per open file."""
        if self._stream_keys is None:
            from mascope_thermo.streams import scan_stream_keys

            self._stream_keys = scan_stream_keys(self)
        return self._stream_keys

    def _selected(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> list[dict]:
        from mascope_thermo.thermo import (
            InvalidRangeError,
            NoScansFoundError,
            PolarityError,
            ScanTypeError,
            UnknownStreamError,
        )

        scans = self._all_scans()
        # dtype=bool on every mask below: for a file with no scans the list
        # comprehensions are empty and numpy would otherwise infer float64,
        # making `mask &=` raise TypeError instead of letting the empty
        # selection fall through to the NoScansFoundError this method exists
        # to raise.
        mask = np.ones(len(scans), dtype=bool)

        if polarity:
            if polarity not in ("-", "+"):
                raise PolarityError(
                    f"Invalid polarity '{polarity}' provided. "
                    "Polarity must be '+' or '-'."
                )
            mask &= np.array([s["polarity"] == polarity for s in scans], dtype=bool)

        if t_min is not None or t_max is not None:
            start_s = np.array(
                [s["retention_time"] * _SECONDS_PER_MINUTE for s in scans]
            )
            low = start_s.min() if t_min is None else t_min
            high = start_s.max() if t_max is None else t_max
            if low > high:
                raise InvalidRangeError(
                    f"Invalid time range: t_min={low} s > t_max={high} s"
                )
            eps = np.finfo(np.float64).eps * high
            mask &= (low - eps < start_s) & (start_s < high + eps)

        if ms_type:
            level = {"Ms": 1, "Ms2": 2}.get(ms_type)
            if level is None:
                raise ScanTypeError(
                    f"Invalid scan type '{ms_type}' provided. "
                    "MS scan type must be 'Ms' or 'Ms2'."
                )
            mask &= np.array([int(s["ms_level"]) == level for s in scans], dtype=bool)

        if stream is not None:
            keys = self._scan_stream_keys()
            in_stream = np.array([key == stream for key in keys], dtype=bool)
            # The key of every scan is in hand, so "no stream of this file
            # has that key" can be told from "this stream has no scan in this
            # selection", and is: the second is an empty selection, the first
            # is a stale key. A file with no scans holds no key, and stays
            # the empty selection its handling is built on.
            if in_stream.size and not in_stream.any():
                raise UnknownStreamError(stream, keys)
            mask &= in_stream

        # Mirror the ThermoBackend first-scan-outlier exclusion (thermo.py
        # scan_indices_1based) so both backends select the same scan set: the
        # first scan is judged only by a selection that holds it, against the
        # other scans of the stream asked for, or else of its MS order and
        # polarity - never against scans that measure something else, whose
        # ion current can be a small fraction of its own.
        if mask.size and mask[0]:
            if stream is None:
                kind = _scan_kind(scans[0])
                compared = [s for s in scans if _scan_kind(s) == kind]
            else:
                compared = [s for s, keep in zip(scans, in_stream) if keep]
            if self._bad_first_scan(compared):
                from mascope_thermo.runtime import runtime

                # INFO: a data quirk of the file, re-evaluated on every scan
                # selection (see thermo.py scan_indices_1based)
                runtime.logger.info(
                    "The first scan appears to be an outlier with abnormally high "
                    "TIC. Excluding the first scan from selection."
                )
                mask[0] = False

        selected = [s for s, keep in zip(scans, mask) if keep]
        if not selected:
            raise NoScansFoundError(
                "No scans found matching the specified filters: "
                f"polarity='{polarity}', time_range=({t_min}, {t_max}), "
                f"ms_type='{ms_type}'" + _stream_clause(stream)
            )
        return selected

    # -- clean mappings (implemented) --

    def polarities(self) -> set[str]:
        return {s["polarity"] for s in self._all_scans() if s["polarity"] in ("+", "-")}

    def scan_times(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> np.ndarray:
        return np.array(
            [
                s["retention_time"] * _SECONDS_PER_MINUTE
                for s in self._selected(polarity, t_min, t_max, ms_type, stream)
            ]
        )

    def tic_per_scan(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        selected = self._selected(polarity, t_min, t_max, ms_type, stream)
        times = np.array([s["retention_time"] * _SECONDS_PER_MINUTE for s in selected])
        tic = np.array([s["total_ion_current"] for s in selected], dtype=np.float64)
        return times, tic

    def num_scans(self) -> int:
        return int(self._raw.num_scans)

    def created(self):
        from datetime import datetime, timezone

        # ``RawFile.created`` is the Xcalibur audit timestamp: the instrument's
        # local wall-clock encoded as a Windows FILETIME, with no timezone in the
        # file. Interpret it as UTC to recover that exact wall-clock independent of
        # this machine's timezone, then drop tzinfo to match the legacy (naive)
        # CreationDate. Returns None for files without an audit timestamp.
        ts = self._raw.created
        if ts is None:
            return None
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).replace(tzinfo=None)

    def method_file(self) -> str:
        # The sample-information block of the file header; reading it touches
        # no scan data.
        info = self._raw.sample_info or {}
        return str(info.get("inst_method") or "")

    def scan_indices(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> list[int]:
        return [
            int(s["scan_number"])
            for s in self._selected(polarity, t_min, t_max, ms_type, stream)
        ]

    def mass_range(self) -> tuple[float, float]:
        from mascope_thermo.thermo import NoScansFoundError

        scans = self._all_scans()
        if not scans:
            # min()/max() over an empty file would raise a bare ValueError
            # ("arg is an empty sequence"), which reads as a fault. Every other
            # accessor reports a scanless file with NoScansFoundError, and
            # callers are built on that.
            raise NoScansFoundError("No scans found: the file holds no scans.")
        return (
            float(min(s["low_mz"] for s in scans)),
            float(max(s["high_mz"] for s in scans)),
        )

    def run_time_range(self) -> tuple[float, float]:
        from mascope_thermo.thermo import NoScansFoundError

        for controller in self._raw.controllers():
            if controller.get("is_ms_controller"):
                return (
                    float(controller["start_time"]) * _SECONDS_PER_MINUTE,
                    float(controller["end_time"]) * _SECONDS_PER_MINUTE,
                )
        raise NoScansFoundError("No scans found: the file has no MS controller.")

    # -- Phase-4 metadata remap --

    def instrument_details(self) -> dict:
        # OpenTFRaw detects only the instrument model (it does not parse the
        # structured InstID block), so Model / Name are populated and the rest
        # (serial number, software/hardware version, axis labels, flags) are
        # absent. Model is the field downstream relies on. The same keys as the
        # Thermo backend are returned so the shape is stable; missing values are
        # None. (Populating the rest needs OpenTFRaw InstID parsing -- ticket.)
        model = self._raw.instrument_model
        details = {field: None for field in INSTRUMENT_FIELDS}
        details["Model"] = model or ""
        details["Name"] = model or ""
        details["IsValid"] = model is not None
        return details

    def scan_acquisition_settings(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> dict:
        # The trailer scan_trailer() reads, so the labels and their order are
        # the ones the Thermo backend reports. Rows are aligned by label
        # (_trailer_table): opentfraw gives a scan with no trailer record no
        # entries at all.
        return _trailer_table(
            {
                int(s["scan_number"]): self.scan_trailer(int(s["scan_number"]))
                for s in self._selected(polarity, t_min, t_max, ms_type, stream)
            }
        )

    def acquisition_parameters(
        self,
        max_scans: int = _ACQUISITION_PARAM_SCANS,
        scan_numbers: list[int] | None = None,
    ) -> dict:
        if scan_numbers is None:
            scan_numbers = [int(s["scan_number"]) for s in self._selected(ms_type="Ms")]
        per_scan = [
            self.scan_trailer(n) for n in _sample_evenly(list(scan_numbers), max_scans)
        ]
        return _summarize_acquisition_parameters("opentfraw", per_scan)

    def scan_filters(self) -> list[dict]:
        rows = []
        for s in self._all_scans():
            segment, event = _method_experiment(
                int(s["scan_segment"]), int(s["scan_event"])
            )
            rows.append(
                {
                    "scan": int(s["scan_number"]),
                    "time_s": s["retention_time"] * _SECONDS_PER_MINUTE,
                    "filter": s["filter_string"] or "",
                    "segment": segment,
                    "event": event,
                }
            )
        return rows

    def scan_trailer(self, scan_number: int) -> dict:
        # scan_parameters() is the instrument's own trailer-extra table (tens
        # of entries: application mode, FT resolution, AGC target, S-Lens RF,
        # FAIMS state, source CID), under the labels Thermo's
        # GetTrailerExtraInformation gives and in the same order. Values are
        # typed where Thermo gives text: numbers at full precision, where
        # Thermo rounds to the digits it displays, True/False for On/Off and
        # Yes/No, and None for the "=== ... ===:" section headings. It is a
        # dict, so a label the trailer repeats appears here once, where
        # GetTrailerExtraInformation lists it each time.
        return self._raw.scan_parameters(scan_number) or {}

    def trailer_numbers(
        self, scan_number: int, labels: Iterable[str], trailer: dict | None = None
    ) -> dict[str, float]:
        # The trailer's numbers are the stored ones here, so a trailer the
        # caller has read holds them.
        if trailer is None:
            trailer = self.scan_trailer(scan_number)
        return _trailer_numbers(trailer, labels)

    def status_log(self, scan_number: int) -> dict | None:
        # None where the scan has no record. OpenTFRaw 3.0.0 raises where the
        # log cannot be read at all, which says the same to a caller.
        try:
            return self._raw.status_log(scan_number) or None
        except Exception:
            return None

    def scan_statistics(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> dict:
        # Map the per-scan stats OpenTFRaw exposes onto Thermo's ScanStats field
        # names. StartTime is in minutes, matching Thermo's ScanStats.StartTime.
        # ScanType is the scan filter as opentfraw renders it, and IsCentroidScan
        # reads that filter's scan data type. PacketCount, SegmentNumber and
        # ScanEventNumber come from the scan index, which is where Thermo reads
        # them too -- the trailer's "Scan Event:" was a stand-in from before the
        # reader passed the index words to Python, and agrees with them on every
        # scan measured. The detector fields take the values ScanStats holds for
        # MS scans (MS_SCAN_DETECTOR_STATS), and the fields opentfraw does not
        # expose are None, not faked (OPENTFRAW_UNAVAILABLE_SCAN_STATS). MsType
        # mirrors Thermo's MSOrder.ToString() ("Ms" / "Ms2").
        return {
            int(s["scan_number"]): self._scan_stats(s)
            for s in self._selected(polarity, t_min, t_max, ms_type, stream)
        }

    @staticmethod
    def _scan_stats(s: dict) -> dict:
        """One scan's entry of :meth:`scan_statistics`, from its scan-table row."""
        scan_filter = s["filter_string"] or None
        data_type = parse_scan_filter(scan_filter).data_type
        scan_event = int(s["scan_event"])
        segment = int(s["scan_segment"])
        return {
            **dict.fromkeys(SCAN_STAT_FIELDS),
            **MS_SCAN_DETECTOR_STATS,
            "TIC": float(s["total_ion_current"]),
            "StartTime": float(s["retention_time"]),
            "BasePeakMass": float(s["base_peak_mz"]),
            "BasePeakIntensity": float(s["base_peak_intensity"]),
            "LowMass": float(s["low_mz"]),
            "HighMass": float(s["high_mz"]),
            "ScanNumber": int(s["scan_number"]),
            "PacketCount": int(s["data_size"]),
            "ScanEventNumber": -1 if scan_event == _SCAN_INDEX_UNSET else scan_event,
            "SegmentNumber": 0 if segment == _SCAN_INDEX_UNSET else segment,
            "ScanType": scan_filter,
            "IsCentroidScan": None if data_type is None else data_type == "c",
            "MsType": "Ms" if int(s["ms_level"]) == 1 else f"Ms{int(s['ms_level'])}",
        }

    def scan_rows(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        first_scan: int | None = None,
        last_scan: int | None = None,
    ) -> dict[int, dict]:
        holds = _scan_window(polarity, t_min, t_max, first_scan, last_scan)
        # Straight from the scan table rather than through _selected(), which
        # would drop an outlier first scan and raise on an empty selection.
        statistics = {
            int(s["scan_number"]): self._scan_stats(s)
            for s in self._all_scans()
            if holds(
                int(s["scan_number"]),
                s["retention_time"] * _SECONDS_PER_MINUTE,
                s["polarity"],
            )
        }
        return _scan_rows(
            statistics, {scan: self.scan_trailer(scan) for scan in statistics}
        )

    def _validate_mz_range(
        self, mz_min: float | None, mz_max: float | None
    ) -> tuple[float, float]:
        from mascope_thermo.thermo import InvalidRangeError

        low, high = self.mass_range()
        low = low if mz_min is None else mz_min
        high = high if mz_max is None else mz_max
        if low > high:
            raise InvalidRangeError(
                f"Invalid m/z range: mz_min={low}, mz_max={high}, where mz_min > mz_max"
            )
        return low, high

    def centroids_per_scan(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = None,
        mz_min: float | None = None,
        mz_max: float | None = None,
        stream: str | None = None,
        exclude: Iterable[str] = (),
    ) -> list[dict]:
        excluded = centroid_flag_mask(exclude)
        mz_min, mz_max = self._validate_mz_range(mz_min, mz_max)
        selected = self._selected(polarity, t_min, t_max, ms_type, stream)

        out: list[dict] = []
        for s in selected:
            scan_number = int(s["scan_number"])
            labels = self._raw.centroid_labels(scan_number)
            masses = np.asarray(labels["mz"], dtype=np.float64)
            intensities = np.asarray(labels["intensity"], dtype=np.float64)
            resolutions = np.asarray(labels["resolution"], dtype=np.float64)
            signal_to_noise = np.asarray(labels["signal_to_noise"], dtype=np.float64)
            flags = centroid_flags_from_descriptor(labels["descriptor"])
            # Keep only FT label peaks (_has_label_data), mirroring Thermo,
            # where non-FT scans return no centroid label peaks at all.
            mask = (
                (mz_min <= masses)
                & (masses <= mz_max)
                & _has_label_data(resolutions, signal_to_noise)
                & ((flags & excluded) == 0)
            )
            out.append(
                {
                    "scan": scan_number,
                    "masses": masses[mask],
                    "intensities": intensities[mask],
                    "resolutions": resolutions[mask],
                    "signal_to_noise": signal_to_noise[mask],
                    "flags": flags[mask],
                    "timestamp": s["retention_time"] * _SECONDS_PER_MINUTE,
                }
            )
        return out

    def centroid_flags(self, scan_number: int) -> np.ndarray:
        labels = self._raw.centroid_labels(int(scan_number))
        return centroid_flags_from_descriptor(labels["descriptor"])

    def centroid_masses(self, scan_number: int) -> np.ndarray:
        labels = self._raw.centroid_labels(int(scan_number))
        return np.asarray(labels["mz"], dtype=np.float64)

    def average_centroids(
        self,
        scan_indices: list[int],
        ppm: int = 1,
        average: bool = False,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        # NumPy reimplementation of Thermo's AverageScans over centroids: pool
        # the per-scan FT label peaks, key them by physical frequency, and
        # ppm-bin them for m/z (sub-ppm exact), resolution and S:N
        # (approximate). The HEIGHT, however, is then sourced from the
        # frequency-averaged profile apex (below): Thermo re-centroids the
        # averaged profile, whose apex incurs an interpolation loss that a
        # per-scan centroid-apex sum does not, so the ppm-bin sum runs ~5-6%
        # high; the profile apex matches Thermo to ~1-2%.
        if ppm <= 0:
            raise ValueError(f"Invalid ppm value: {ppm}. ppm must be > 0.")

        # A scan with the Orbitrap's B/C has its label resolutions capped at
        # what the scan gives before they are averaged
        # (_bound_label_resolutions).
        params = [self._profile_conversion_params(int(n)) for n in scan_indices]
        mz_parts, int_parts, res_parts, sn_parts, scan_parts = [], [], [], [], []
        for ordinal, scan_number in enumerate(scan_indices):
            labels = self._raw.centroid_labels(int(scan_number))
            mz = np.asarray(labels["mz"], dtype=np.float64)
            intensity = np.asarray(labels["intensity"], dtype=np.float64)
            resolution = np.asarray(labels["resolution"], dtype=np.float64)
            signal_to_noise = np.asarray(labels["signal_to_noise"], dtype=np.float64)
            keep = _has_label_data(resolution, signal_to_noise)
            mz, resolution = mz[keep], resolution[keep]
            if params[ordinal][0] is not None:
                resolution = _bound_label_resolutions(mz, resolution)
            mz_parts.append(mz)
            int_parts.append(intensity[keep])
            res_parts.append(resolution)
            sn_parts.append(signal_to_noise[keep])
            scan_parts.append(np.full(int(keep.sum()), ordinal, dtype=np.intp))

        num_combined = len(scan_indices)
        mz_all = np.concatenate(mz_parts) if mz_parts else np.array([])
        int_all = np.concatenate(int_parts) if int_parts else np.array([])
        res_all = np.concatenate(res_parts) if res_parts else np.array([])
        sn_all = np.concatenate(sn_parts) if sn_parts else np.array([])
        scan_all = (
            np.concatenate(scan_parts) if scan_parts else np.array([], dtype=np.intp)
        )

        # Bin by frequency, report by label. The bin key is each scan's m/z
        # re-expressed on one calibration (_labels_on_one_calibration), so a
        # calibration step between scans cannot put one peak's centroids into
        # two bins; the reported m/z stays the intensity-weighted mean of the
        # labels as the instrument wrote them, which is what a merged peak has
        # always reported. Labels bin as written when a scan carries no B/C.
        # Each bin also remembers which scans its centroids came from, for the
        # scan-exclusive merge below.
        key_parts = self._labels_on_one_calibration(params, mz_parts)
        if key_parts is None:
            masses, summed, (resolutions, signal_to_noise), present, members = _ppm_bin(
                mz_all, int_all, [res_all, sn_all], ppm, groups=scan_all
            )
        else:
            key_all = np.concatenate(key_parts) if key_parts else np.array([])
            _, summed, (resolutions, signal_to_noise, masses), present, members = (
                _ppm_bin(key_all, int_all, [res_all, sn_all, mz_all], ppm, scan_all)
            )
            # Bins come out in key order. Two close bins with different scan
            # membership can have their label means in the other order, and
            # the merge and the profile-apex lookup below need sorted masses.
            order = np.argsort(masses, kind="stable")
            masses, summed, present = masses[order], summed[order], present[order]
            resolutions, signal_to_noise = resolutions[order], signal_to_noise[order]
            scans_sorted, weights_sorted, bin_starts, bin_ends = members
            members = (scans_sorted, weights_sorted, bin_starts[order], bin_ends[order])
        # Merge jitter-splits: the residual between-scan m/z wobble can still
        # exceed the ppm bin, splitting one peak's per-scan centroids into
        # adjacent bins. Collapse neighbours whose gap is well below the local
        # FWHM (so a real peak's split merges, while genuinely-resolved peaks
        # stay separate) -- mirroring Thermo's profile re-centroid, which never
        # splits one peak -- and, up to a wider gap, neighbours the scans hold
        # one or the other of, which is how one ion looks when its position
        # jitters from scan to scan by about its own width.
        (
            masses,
            summed,
            resolutions,
            signal_to_noise,
            present,
        ) = self._merge_split_centroids(
            masses, summed, resolutions, signal_to_noise, present, members, num_combined
        )
        # Scale the pooled per-scan S:N up to the averaged-spectrum S:N. Thermo
        # reads S:N off the noise-reduced *averaged* profile: averaging N scans
        # drops the noise ~sqrt(N), so a peak present in n of the N scans has
        # averaged S:N ~= (mean per-scan S:N) * n / sqrt(N) (the averaged peak
        # height carries n/N of the signal, the noise floor sqrt(N) less). The
        # intensity-weighted per-scan mean alone omits this and runs ~sqrt(N) too
        # low, which would drop near-threshold peaks the weak-peak filter keeps
        # under Thermo. S:N is intensity-scale-invariant, so this is independent
        # of the sum/mean (`average`) choice.
        if num_combined > 0:
            signal_to_noise = signal_to_noise * present / np.sqrt(num_combined)
        intensities = summed / num_combined if (average and num_combined) else summed

        # Source the height from the frequency-averaged profile apex (matches
        # Thermo's re-centroid-of-the-averaged-profile), falling back to the
        # ppm-bin value where the profile has no peak.
        if masses.size:
            grid_mz, profile, _ = self.average_profile(
                scan_indices, ppm=ppm, average=average
            )
            if grid_mz.size:
                intensities = self._heights_from_profile_apex(
                    masses, intensities, grid_mz, profile
                )
        return masses, intensities, resolutions, signal_to_noise

    def _labels_on_one_calibration(
        self,
        params: list[tuple[float | None, float | None]],
        mz_parts: list[np.ndarray],
    ) -> list[np.ndarray] | None:
        """Re-express each scan's centroid m/z on one scan's calibration.

        An ion's frequency is the same in every scan; what moves its centroid
        m/z between scans is the per-scan frequency->m/z calibration, i.e. the
        Conversion Parameters B/C, which carry the lock-mass and other
        compensations. Usually that is a sub-ppm wobble, but when a lock mass
        engages part-way through a file (the instrument finds the lock-mass ion
        only after the first scans) the calibration steps by a few ppm at once.
        At low m/z, where the FWHM is itself only a few ppm, such a step is
        wider than the ppm bin and than half a FWHM, so one peak's centroids
        land in two bins and the jitter-split merge cannot recover them.
        Converting every scan's labels to frequency with its own B/C and back
        with one reference calibration removes the step -- the profile
        averaging keys by frequency the same way, though it writes each peak
        back on the weighted mean of the scans' calibrations, see
        ``_frequency_grid_to_mz`` -- so the bin groups a peak's centroids by
        physical frequency.

        ``params`` holds each selected scan's B/C, as
        ``_profile_conversion_params`` reads them, aligned with ``mz_parts``.
        Returns one array per scan, aligned with ``mz_parts``, or None when a
        selected scan carries no B/C (non-FTMS data), in which case the caller
        bins the labels as written.
        """
        if not params or any(b is None for b, _ in params):
            return None
        # The reference only fixes the key's scale, so any scan serves: the
        # densest one.
        ref = max(range(len(mz_parts)), key=lambda i: mz_parts[i].size)
        b_ref, c_ref = params[ref]
        keys = []
        for (b, c), mz in zip(params, mz_parts):
            if mz.size == 0 or (b == b_ref and c == c_ref):
                keys.append(mz)
                continue
            key = mz.astype(np.float64, copy=True)
            ok = np.isfinite(mz) & (mz > 0)
            f2 = self._mz_to_freq(mz[ok], b, c) ** 2
            key[ok] = b_ref / f2 + c_ref / (f2 * f2)
            keys.append(key)
        return keys

    @staticmethod
    def _merge_split_centroids(
        masses: np.ndarray,
        intensities: np.ndarray,
        resolutions: np.ndarray,
        sn: np.ndarray,
        present: np.ndarray,
        members: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray],
        n_scans: int,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Merge adjacent centroids that are a jitter-split of one peak.

        Cluster where the m/z gap to the neighbour is below
        ``_AVG_CENTROID_MERGE_FWHM`` * the local FWHM (= m/z / resolution): a
        peak's split (gap << FWHM) collapses, while genuinely-resolved peaks
        (gap >= FWHM) stay separate. Per cluster: intensity-weighted m/z, summed
        intensity, intensity-weighted resolution / S:N, and summed ``present``
        (the split halves' scans add up to the merged peak's scan count).

        A second, wider rule applies up to ``_AVG_CENTROID_EXCLUSIVE_MERGE_FWHM``
        * the local FWHM, read from ``members`` (the scan and intensity of every
        pooled centroid in bin order, with each bin's start and end into them,
        as ``_ppm_bin`` returns them) and ``n_scans`` (how many scans were
        pooled): neighbours are merged when the scans hold one side or the
        other, not both, and alternate between them. An ion whose measured
        position jitters from scan to scan by about its own width (seen on a
        dominant ion at a few million counts per scan, with the calibration
        steady) yields one centroid per scan, landing now in one bin and now
        in the other; two ions that close are resolved within a scan, so their
        bins share scans; and two ions that hand over in time, one present
        before a transition and the other after, share no scan either but
        change side only once. Concretely, at most
        ``_AVG_CENTROID_EXCLUSIVE_OVERLAP`` of the smaller side's intensity may
        sit in scans where the other side has a centroid too -- a stray weak
        label in one scan does not veto the merge, while a real minor ion
        beside a major one, present in the same scans, does; each side must
        hold at least ``_AVG_CENTROID_EXCLUSIVE_MIN_SIDE`` of the scans, which
        one ion alternating between two positions does and the wobbling
        fragments beside an intense peak, present in a couple of scans each,
        do not, and which also keeps two noise labels from different scans
        apart (on any window the alternation count below can pass, that share
        is two scans or more); the two sides together must cover at least
        ``_AVG_CENTROID_EXCLUSIVE_COVERAGE`` of the scans, which only decides
        when they overlap in scans; and, walking the scans in order, the side
        holding more intensity must change at least
        ``_AVG_CENTROID_EXCLUSIVE_MIN_ALTERNATIONS`` times. All of that reads
        a scan without a label as a scan without the ion, which holds only
        for an ion well above the noise: each side's intensity-weighted
        per-scan S:N must reach ``_AVG_CENTROID_EXCLUSIVE_MIN_SN``. Below it
        a real ion's label misses scans routinely, so two weak neighbours --
        the 18O and 13C2 isotopologues of one ion, say, a FWHM apart -- that
        take turns clearing the noise look exactly like one alternating ion.
        The per-scan intensities are carried along the cluster on both sides
        of the pair under test, so a fence of satellites cannot chain through
        a peak pair by pair, and each side's S:N is weighed over the same
        bins.
        """
        if masses.size <= 1:
            return masses, intensities, resolutions, sn, present
        fwhm_ppm = np.where(resolutions > 0, 1e6 / resolutions, np.inf)
        gap_ppm = np.diff(masses) / masses[:-1] * 1e6
        local = np.minimum(fwhm_ppm[:-1], fwhm_ppm[1:])
        merge = gap_ppm < _AVG_CENTROID_MERGE_FWHM * local
        exclusive = np.flatnonzero(
            (gap_ppm < _AVG_CENTROID_EXCLUSIVE_MERGE_FWHM * local) & ~merge
        )
        if n_scans and exclusive.size:
            scans, weights, bin_starts, bin_ends = members
            min_side = _AVG_CENTROID_EXCLUSIVE_MIN_SIDE * n_scans
            min_covered = _AVG_CENTROID_EXCLUSIVE_COVERAGE * n_scans

            def per_scan(first: int, last: int) -> np.ndarray:
                """Intensity per scan over bins ``first`` to ``last`` inclusive."""
                acc = np.zeros(n_scans)
                for k in range(first, last + 1):
                    part = slice(bin_starts[k], bin_ends[k])
                    acc += np.bincount(
                        scans[part], weights=weights[part], minlength=n_scans
                    )
                return acc

            def per_scan_sn(first: int, last: int) -> float:
                """Intensity-weighted per-scan S:N over bins ``first`` to ``last``."""
                part = slice(first, last + 1)
                total = intensities[part].sum()
                if total <= 0:
                    return 0.0
                return float((sn[part] * intensities[part]).sum() / total)

            # `left` accumulates the cluster from bin `left_start` to bin
            # `left_end`. The next pair either begins at that bin, carrying the
            # cluster forward, or starts one of its own, running back over the
            # merged pairs whose decisions are final by now.
            left, left_start, left_end = None, -1, -1
            for i in exclusive:
                if left is None or left_end != i:
                    left_start = i
                    while left_start > 0 and merge[left_start - 1]:
                        left_start -= 1
                    left = per_scan(left_start, i)
                # The right side runs forward over the pairs already merged
                # unconditionally, so a bin that will join it either way is
                # weighed now rather than slipping in afterwards.
                end = i + 1
                while end < masses.size - 1 and merge[end]:
                    end += 1
                right = per_scan(i + 1, end)
                smaller = min(left.sum(), right.sum())
                shared = np.minimum(left, right).sum()
                held = (left > 0) | (right > 0)
                side = min(np.count_nonzero(left > 0), np.count_nonzero(right > 0))
                dominant = (right > left)[held]
                alternations = np.count_nonzero(dominant[1:] != dominant[:-1])
                if (
                    smaller > 0
                    and shared <= _AVG_CENTROID_EXCLUSIVE_OVERLAP * smaller
                    and side >= min_side
                    and np.count_nonzero(held) >= min_covered
                    and alternations >= _AVG_CENTROID_EXCLUSIVE_MIN_ALTERNATIONS
                    and min(per_scan_sn(left_start, i), per_scan_sn(i + 1, end))
                    >= _AVG_CENTROID_EXCLUSIVE_MIN_SN
                ):
                    merge[i] = True
                    left += right
                else:
                    left, left_start = right, i + 1
                left_end = end
        starts = np.concatenate(([0], np.flatnonzero(~merge) + 1))
        isum = np.add.reduceat(intensities, starts)
        counts = np.diff(np.append(starts, masses.size))
        safe = np.where(isum > 0, isum, 1.0)
        nonzero = isum > 0

        def agg(values: np.ndarray) -> np.ndarray:
            wmean = np.add.reduceat(values * intensities, starts) / safe
            pmean = np.add.reduceat(values, starts) / counts
            return np.where(nonzero, wmean, pmean)

        present_merged = np.add.reduceat(present, starts)
        return agg(masses), isum, agg(resolutions), agg(sn), present_merged

    @staticmethod
    def _heights_from_profile_apex(
        masses: np.ndarray,
        fallback: np.ndarray,
        grid_mz: np.ndarray,
        profile: np.ndarray,
    ) -> np.ndarray:
        """Re-centroid the averaged profile for height: detect profile local
        maxima, take each one's parabolic-vertex apex (which recovers the
        continuous apex the discrete max under-shoots), and assign it to its
        nearest centroid within a tight window. Each profile peak maps to one
        centroid (via maximum.at), so dense centroids cannot share a neighbour's
        apex; centroids with no matched profile peak keep the ppm-bin `fallback`.
        """
        out = fallback.astype(np.float64).copy()
        if profile.size < 3 or masses.size == 0:
            return out
        # profile local maxima
        mid = profile[1:-1]
        pk = np.where((mid > profile[:-2]) & (mid >= profile[2:]) & (mid > 0))[0] + 1
        if pk.size == 0:
            return out
        # parabolic-vertex apex height per peak (the continuous apex the discrete
        # max under-shoots), clamped so a flat/noisy top (denom -> 0) cannot blow
        # the vertex up far above the sampled max.
        y0, y1, y2 = profile[pk - 1], profile[pk], profile[pk + 1]
        denom = y0 - 2.0 * y1 + y2
        corr = np.where(denom < 0, -0.125 * (y2 - y0) ** 2 / denom, 0.0)
        apex = y1 + np.minimum(corr, 0.25 * y1)
        # nearest centroid to each profile peak, kept only within the window
        pmz = grid_mz[pk]
        j = np.clip(np.searchsorted(masses, pmz), 1, masses.size - 1)
        left_closer = np.abs(pmz - masses[j - 1]) <= np.abs(pmz - masses[j])
        nidx = np.where(left_closer, j - 1, j)
        within = np.abs(masses[nidx] - pmz) / pmz * 1e6 <= _AVG_CENTROID_HEIGHT_PPM
        # one height per centroid (tallest matched peak wins)
        cand = np.full(masses.size, -np.inf)
        np.maximum.at(cand, nidx[within], apex[within])
        # Apply the profile apex only where it is a MODEST refinement of the
        # ppm-bin (the interpolation-loss regime, ~0.93x). A large disagreement
        # means an intermittent/weak peak (whose averaged-profile apex is far
        # below the per-scan-apex sum) or a noise maximum -- there the ppm-bin is
        # the safer estimate. This corrects the systematic ~5-6% high on real
        # peaks without destabilising the weak-peak aggregate.
        valid = (cand > -np.inf) & (fallback > 0)
        ratio = np.zeros(masses.size)
        ratio[valid] = cand[valid] / fallback[valid]
        apply = (
            valid
            & (ratio >= _AVG_CENTROID_HEIGHT_BAND[0])
            & (ratio <= _AVG_CENTROID_HEIGHT_BAND[1])
        )
        out[apply] = cand[apply]
        return out

    def centroids_meta(self, exclude: Iterable[str] = ()) -> dict:
        return _centroids_meta(self.iter_centroids_meta(exclude))

    def iter_centroids_meta(
        self, exclude: Iterable[str] = ()
    ) -> Iterator[tuple[int, float, dict]]:
        excluded = centroid_flag_mask(exclude)
        for s in self._all_scans():
            scan_number = int(s["scan_number"])
            labels = self._raw.centroid_labels(scan_number)
            mzs = np.asarray(labels["mz"], dtype=np.float64)
            intensities = np.asarray(labels["intensity"], dtype=np.float64)
            resolutions = np.asarray(labels["resolution"], dtype=np.float64)
            noises = np.asarray(labels["noise"], dtype=np.float64)
            flags = centroid_flags_from_descriptor(labels["descriptor"])

            valid = (
                np.isfinite(resolutions)
                & (resolutions > 0)
                & np.isfinite(intensities)
                & (intensities > 0)
                & ((flags & excluded) == 0)
            )
            yield (
                scan_number,
                s["retention_time"] * _SECONDS_PER_MINUTE,
                {
                    "scan": scan_number,
                    "intensities": intensities[valid].tolist(),
                    "mzs": mzs[valid].tolist(),
                    "resolutions": resolutions[valid].tolist(),
                    "noises": noises[valid].tolist(),
                    "flags": flags[valid].tolist(),
                },
            )

    def profile_per_scan(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        mz_min: float | None = None,
        mz_max: float | None = None,
        stream: str | None = None,
    ) -> tuple[list[np.ndarray], list[np.ndarray], np.ndarray]:
        mz_min, mz_max = self._validate_mz_range(mz_min, mz_max)
        selected = self._selected(polarity, t_min, t_max, ms_type, stream)

        scan_mzs: list[np.ndarray] = []
        scan_specs: list[np.ndarray] = []
        for s in selected:
            mz, intensities = self._profile(int(s["scan_number"]))
            mask = np.logical_and(mz_min <= mz, mz <= mz_max)
            scan_mzs.append(mz[mask])
            scan_specs.append(intensities[mask])
        times = np.array([s["retention_time"] * _SECONDS_PER_MINUTE for s in selected])
        return scan_mzs, scan_specs, times

    def scan_profile(self, scan_number: int) -> tuple[np.ndarray, np.ndarray]:
        return self._profile(int(scan_number))

    def profile_chunks(self, scan_number: int) -> dict | None:
        """How the scan's profile is stored: each chunk's first FFT bin,
        number of points and m/z correction (``fudge``), with the bin axis.

        OpenTFRaw's ``RawFile.profile_chunks``, as it returns it; None for a
        scan with no stored profile. Only this backend has it: the axis
        fingerprint checks its band table against the corrections
        (:mod:`mascope_thermo.axis_fingerprint.direct`).
        """
        return self._raw.profile_chunks(int(scan_number))

    def average_profile(
        self,
        scan_indices: list[int],
        ppm: int = 1,
        average: bool = False,
    ) -> tuple[np.ndarray, np.ndarray, int]:
        # NumPy reimplementation of Thermo's AverageScans over profile data.
        # AverageScans averages in the FREQUENCY domain: an ion's
        # physical frequency is identical across scans, and the between-scan
        # "jitter" lives only in the per-scan freq->m/z calibration. Averaging in
        # frequency therefore aligns the peaks (no broadening: FWHM == single
        # scan) and yields the mean profile on a native-density grid -- whereas a
        # constant-ppm m/z grid + interpolate-and-sum inflates the apex (~+8%, no
        # interpolation loss) and leaves peaks asymmetric (~2 ppm). Steps:
        #   1. Convert each scan's profile m/z back to frequency using that
        #      scan's Conversion Parameter B/C (m/z = B/f^2 + C/f^4).
        #   2. Output grid = the union of the scans' frequencies, quantized to a
        #      native-density (FFT-bin) grid -- occupied cells only, so it is
        #      bounded and matches the density Thermo emits (~30k points).
        #   3. Linear-interpolate each scan onto the freq grid and sum. The peaks
        #      are aligned, so the sum keeps a single scan's FWHM and its apex is
        #      the scans' apexes summed; no integral rescale is needed. Thermo's
        #      own AverageScans keeps the peak area but widens the peaks past
        #      its single scans' FWHM (a few to several tens of percent), so do
        #      not tune this toward its shape: the test_backend_parity
        #      averaged-profile test measures the shape against single scans.
        #   4. Convert the freq grid back to m/z, each profile peak on the
        #      intensity-weighted mean of the scans' calibrations, the one its
        #      averaged centroid sits on.
        # Falls back to a constant-ppm m/z grid when the Conversion Parameters
        # are unavailable (non-FTMS data).
        if ppm <= 0:
            raise ValueError(f"Invalid ppm value: {ppm}. ppm must be > 0.")

        num_combined = len(scan_indices)
        scans: list[tuple[np.ndarray, np.ndarray, float | None, float | None]] = []
        for scan_number in scan_indices:
            mz, intensity = self._profile(int(scan_number))
            if mz.size:
                b, c = self._profile_conversion_params(int(scan_number))
                scans.append((mz, intensity, b, c))
        if not scans:
            return np.array([]), np.array([]), num_combined

        judge_on = None
        if all(b is not None for (_, _, b, _) in scans):
            grid, summed, judge_on = self._average_profile_in_frequency(scans)
        else:
            grid, summed = self._average_profile_in_mz(scans)

        if average and num_combined:
            summed = summed / num_combined

        grid, summed = self._zerofill_baseline(grid, summed, judge_on)
        return grid, summed, num_combined

    @staticmethod
    def _zerofill_baseline(
        grid: np.ndarray, summed: np.ndarray, judge_on: np.ndarray | None = None
    ) -> tuple[np.ndarray, np.ndarray]:
        """Insert baseline zeros around peak clusters. OpenTFRaw's profile()
        omits the zeros Thermo's SegmentedScan carries around each peak, so the
        averaged profile (occupied cells only) never returns to 0 between
        clusters. Add a zero just outside each cluster edge, so the profile
        drops to baseline between peaks, matching Thermo and the pipeline's
        other paths (which fillna(0)).

        A cluster ends at a step to the next sample that is large against the
        median step, each step taken relative to where it lies. ``judge_on``
        is the axis the steps are read off, sample for sample alongside
        ``grid``. The frequency path passes its frequency grid: each peak of
        its ``grid`` is written on a calibration of its own, which stretches
        or squeezes the step between two neighbouring peaks by up to a few
        ppm, so a threshold on ``grid`` would move with the scans'
        calibrations, and the cells the scans occupied do not. m/z goes as
        1/f^2, so a relative step in frequency is half the one in m/z all
        along the grid, and on one calibration the two axes pick the same
        gaps. Without ``judge_on`` the steps are read off ``grid`` itself,
        which is all the m/z fallback has.

        The threshold is relative, not a number of bins. A bin is a smaller
        share of the frequency the lower the m/z, so a cluster ends at one
        missing bin high in the mass range and only at several low in it.
        """
        if grid.size < 2:
            return grid, summed
        axis = grid if judge_on is None else judge_on
        step_ppm = np.abs(np.diff(axis)) / np.minimum(axis[:-1], axis[1:]) * 1e6
        med = float(np.median(step_ppm))
        if not np.isfinite(med) or med <= 0:
            return grid, summed
        boundary = np.flatnonzero(step_ppm > _ZEROFILL_GAP_FACTOR * med)
        if boundary.size == 0:
            return grid, summed
        off = _ZEROFILL_EDGE_PPM / 1e6
        left_z = grid[boundary] * (1 + off)
        right_z = grid[boundary + 1] * (1 - off)
        # A gap narrower than twice the offset has no room for both: the two
        # zeros would pass each other, and under half that width land among
        # the neighbouring cluster's samples. Such a gap takes one zero, at
        # its middle, which is where the two meet as a gap narrows to that
        # width, so the baseline does not jump there.
        narrow = right_z <= left_z
        middle = (grid[boundary] + grid[boundary + 1]) / 2
        zeros = np.concatenate([np.where(narrow, middle, left_z), right_z[~narrow]])
        new_mz = np.concatenate([grid, zeros])
        new_v = np.concatenate([summed, np.zeros(zeros.size)])
        order = np.argsort(new_mz, kind="stable")
        return new_mz[order], new_v[order]

    def _profile(self, scan_number: int) -> tuple[np.ndarray, np.ndarray]:
        """One scan's profile, ``(mz, intensity)``, as float64 arrays.

        The m/z is the reader's, and a scan the reader gives no m/z for
        refuses the file here, before a ``NaN`` reaches a range mask, which
        would drop the scan's points without a word, or an average, which
        would lose every other scan's to it.

        :raises UnconvertedProfileError: When a point of the scan's profile
            has no finite m/z (:mod:`mascope_thermo.scan_events`).
        """
        mz, intensity = self._raw.profile(scan_number)
        mz = np.asarray(mz, dtype=np.float64)
        refuse_unconverted_profile(
            scan_number, mz, f"OpenTFRaw {_distribution_version('opentfraw')}"
        )
        return mz, np.asarray(intensity, dtype=np.float64)

    def _profile_conversion_params(
        self, scan_number: int
    ) -> tuple[float | None, float | None]:
        """Per-scan freq->m/z Conversion Parameter B/C from the trailer, or
        (None, None) if unavailable (non-FTMS data)."""
        params = self._raw.scan_parameters(scan_number)
        if not params:
            return None, None
        b = params.get("Conversion Parameter B:")
        c = params.get("Conversion Parameter C:")
        if isinstance(b, (int, float)) and isinstance(c, (int, float)) and b:
            return float(b), float(c)
        return None, None

    @staticmethod
    def _mz_to_freq(mz: np.ndarray, b: float, c: float) -> np.ndarray:
        """Invert the Orbitrap m/z = B/f^2 + C/f^4 conversion (Newton's method).

        Frequency is calibration-independent, so this recovers the physical
        frequency axis on which a peak aligns across scans.
        """
        f = np.sqrt(b / mz)
        for _ in range(_AVG_PROFILE_FREQ_NEWTON):
            f2 = f * f
            g = b / f2 + c / (f2 * f2) - mz
            dg = -2.0 * b / (f2 * f) - 4.0 * c / (f2 * f2 * f)
            f = f - g / dg
        return f

    def _average_profile_in_frequency(
        self, scans: list[tuple[np.ndarray, np.ndarray, float, float]]
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
        """Average profiles in the frequency domain (see average_profile).

        Returns the m/z grid, the sum, and the frequency of each grid point,
        which ``_zerofill_baseline`` reads the cluster boundaries off.
        """
        freqs = [self._mz_to_freq(mz, b, c) for (mz, _, b, c) in scans]
        ref = max(range(len(freqs)), key=lambda i: freqs[i].size)  # densest scan
        d = np.diff(np.sort(freqs[ref]))
        d = d[d > 0]
        # native FFT bin spacing = the within-cluster spacing (robust to the
        # large inter-cluster gaps via the lower half of the diffs).
        df = float(np.median(d[d <= np.median(d)])) if d.size else 0.0
        if df <= 0:
            return (*self._average_profile_in_mz(scans), None)

        # Quantize the scans' samples into native-density cells, then place each
        # grid point at the MEAN OF THE REAL FREQUENCIES in its cell rather than
        # at the cell's centre. Every scan of a file is transformed on the same
        # FFT bin grid, so a cell holds one sample per scan, and in over half
        # the cells they agree to a few percent of a bin: their mean is a
        # frequency the instrument actually sampled, and the interpolation
        # below returns the measured value there instead of a chord across it.
        #
        # A synthetic cell centre does not, and the stored profile is far too
        # sparse to forgive that -- a raw file keeps about 3 points per FWHM, so
        # a chord drawn across the top of a peak cuts several percent off it.
        # Measured on a single scan, where the apex must reproduce the
        # instrument's own centroid label because nothing is averaged: cell
        # centres read 0.96 of the label, cell means 0.99.
        #
        # Worse, the loss is not even constant. Recovering frequency from m/z
        # leaves a residual scale error, so the phase between the cell lattice
        # and the samples ramps across the mass range (measured: half a bin end
        # to end), and the height ripples with it by several percent, in a
        # pattern that depends on nothing physical -- only on how the reader
        # happened to write the m/z axis. Anchoring the grid on the samples
        # removes that dependence: the averaged-centroid bias against the Thermo
        # library differs by 0.1 percentage points between reader 1.4.0 and
        # 2.0.0 here, against 1.3 for cell centres.
        f_all = np.concatenate(freqs)
        f0 = float(f_all.min())
        cells = np.floor((f_all - f0) / df).astype(np.int64)
        _, inverse = np.unique(cells, return_inverse=True)
        fgrid = np.bincount(inverse, weights=f_all) / np.bincount(inverse)

        # Beside the sum, keep what each scan contributes to a grid point times
        # how far its calibration is from the mean: the back-conversion below
        # weights the scans' calibrations by it (_frequency_grid_to_mz).
        b_mean = float(np.mean([b for (_, _, b, _) in scans]))
        c_mean = float(np.mean([c for (_, _, _, c) in scans]))
        summed = np.zeros(fgrid.shape, dtype=np.float64)
        b_drift = np.zeros(fgrid.shape, dtype=np.float64)
        c_drift = np.zeros(fgrid.shape, dtype=np.float64)
        end_reach = _AVG_PROFILE_END_DF * df
        for f, (_, intensity, b, c) in zip(freqs, scans):
            order = np.argsort(f, kind="stable")
            f_sorted, int_sorted = f[order], intensity[order]
            # A grid point is the mean of what every scan sampled in its cell.
            # Where another scan sampled the cell of this scan's first or last
            # sample too, that grid point lies outside this scan's own range
            # as often as inside it. Half a bin beyond either end takes it in
            # and stops short of the next bin, and np.interp holds the end
            # sample's value there.
            lo = int(np.searchsorted(fgrid, f_sorted[0] - end_reach, side="left"))
            hi = int(np.searchsorted(fgrid, f_sorted[-1] + end_reach, side="right"))
            if hi <= lo:
                continue
            seg = fgrid[lo:hi]
            vals = np.interp(seg, f_sorted, int_sorted)
            # Zero this scan's contribution in its inter-cluster gaps. OpenTFRaw's
            # profile() omits points between peak clusters, so np.interp would ramp
            # straight across a gap; summed over scans those spurious ramps inflate
            # and flat-top sparse/intermittent peaks (a peak present in one scan
            # picks up 11 ramps from the others). Keep only grid points within a
            # couple of FFT bins of an actual sample of this scan. The threshold
            # sits on a lattice distance: the grid point two bins past one of
            # the scan's clusters is two bins give or take the scan's sub-bin
            # offset away, so it is kept for one sign of the offset and zeroed
            # for the other.
            j = np.clip(np.searchsorted(f_sorted, seg), 1, f_sorted.size - 1)
            near = np.minimum(np.abs(seg - f_sorted[j - 1]), np.abs(seg - f_sorted[j]))
            vals[near > _AVG_PROFILE_GAP_DF * df] = 0.0
            summed[lo:hi] += vals
            b_drift[lo:hi] += vals * (b - b_mean)
            c_drift[lo:hi] += vals * (c - c_mean)

        mz_grid = self._frequency_grid_to_mz(
            fgrid, df, summed, b_mean, c_mean, b_drift, c_drift
        )
        order = np.argsort(mz_grid)
        return mz_grid[order], summed[order], fgrid[order]

    @staticmethod
    def _frequency_grid_to_mz(
        fgrid: np.ndarray,
        df: float,
        summed: np.ndarray,
        b_mean: float,
        c_mean: float,
        b_drift: np.ndarray,
        c_drift: np.ndarray,
    ) -> np.ndarray:
        """Write the averaged profile's frequency grid out in m/z, each profile
        peak on the calibration its averaged centroid sits on.

        An ion's frequency is the same in every scan; what moves its m/z from
        scan to scan is the calibration each scan was written with, and a lock
        mass that engages, steps or drifts part-way through a file moves that by
        up to a few ppm. An averaged centroid reports the intensity-weighted
        mean of its labels as written, which is the ion's frequency on the
        intensity-weighted mean of the scans' calibrations, m/z being linear in
        B and C. For an ion present alike in every scan that is the plain mean
        (``b_mean``, ``c_mean``). An ion that comes and goes leans towards the
        scans it was in, so where the calibration drifts over a long
        acquisition, ions with different time courses sit on different
        calibrations and no one axis fits them all. Measured on the plain mean:
        an acquisition of 1,486 scans drifting by 2.6 ppm had its strong peaks
        a median 0.33 ppm off their centroids, and one whose scans alternate
        between two mass ranges 0.28, against 0.07 and 0.02 here.

        So every profile peak is written on its own calibration. A peak is the
        run of samples between two valleys of the sum, or up to a gap in the
        grid. It takes the weighted mean calibration at its tallest sample, the
        weights being what each scan contributes there, as in its centroid
        (``b_drift`` and ``c_drift`` hold that contribution times the scan's
        distance from the mean, which keeps the precision of a difference in
        the sixth digit). The whole peak moves together, so its width stays
        what the frequency axis gives it. Weighting each grid point by itself
        does not keep it: a weak scan stores less of a peak's flanks than a
        strong one, the flanks then lean towards the strong scans, and on
        drifting acquisitions 18% of the strong peaks came out more than 5%
        wider or narrower.

        Neighbouring peaks on different calibrations move against each other,
        and at low m/z, where a grid step is about one ppm, two that overlap
        can cross. Peaks that would cross are written on one calibration,
        weighted over the tallest sample of each, and so on until the grid
        descends throughout (it ascends in frequency), so the samples stay in
        the order they were measured in. Falling back on the plain mean there
        is worse where a mass range is in some of the scans only, the plain
        mean being no ion's calibration then: the strong peaks below m/z 100 of
        the acquisition alternating between two ranges read 0.19 ppm that way,
        against 0.04.
        """
        f2 = fgrid * fgrid
        if fgrid.size < 3 or not (b_drift.any() or c_drift.any()):
            return b_mean / f2 + c_mean / (f2 * f2)

        # A peak begins after a gap and at a valley. A valley lies between
        # samples of one run: the last sample before a gap is lower than the one
        # before it, and is no valley for being lower than whatever begins the
        # next run as well. Counted as one, it would be a peak of its own,
        # written on the weights of a flank.
        gap = np.diff(fgrid) > _AVG_PROFILE_PEAK_GAP_DF * df
        new_peak = np.zeros(fgrid.size, dtype=bool)
        new_peak[0] = True
        new_peak[1:] = gap
        new_peak[1:-1] |= (
            (summed[1:-1] <= summed[:-2]) & (summed[1:-1] < summed[2:]) & ~gap[1:]
        )
        peak = np.cumsum(new_peak) - 1
        # Sorted by peak with the tallest sample first, a peak's first entry is
        # its tallest sample.
        top = np.lexsort((-summed, peak))[np.flatnonzero(new_peak)]
        weight, b_pull, c_pull = summed[top], b_drift[top], c_drift[top]
        while True:
            lit = weight > 0
            b_shift = np.divide(b_pull, weight, out=np.zeros_like(weight), where=lit)
            c_shift = np.divide(c_pull, weight, out=np.zeros_like(weight), where=lit)
            mz_grid = (b_mean + b_shift[peak]) / f2 + (c_mean + c_shift[peak]) / (
                f2 * f2
            )
            crossed = np.flatnonzero(np.diff(mz_grid) >= 0)
            crossed = crossed[peak[crossed] != peak[crossed + 1]]
            if crossed.size == 0:
                return mz_grid
            # The peak after each crossing joins the one before it.
            apart = np.ones(weight.size, dtype=bool)
            apart[peak[crossed + 1]] = False
            joined = np.cumsum(apart) - 1
            weight = np.bincount(joined, weights=weight)
            b_pull = np.bincount(joined, weights=b_pull)
            c_pull = np.bincount(joined, weights=c_pull)
            peak = joined[peak]

    def _average_profile_in_mz(
        self,
        scans: list[tuple[np.ndarray, np.ndarray, float | None, float | None]],
    ) -> tuple[np.ndarray, np.ndarray]:
        """Fallback: constant-ppm m/z grid + integral-conserving interpolation
        sum, used when the freq->m/z Conversion Parameters are unavailable."""
        mz_all = np.concatenate([mz for (mz, _, _, _) in scans])
        lo = float(mz_all.min())
        log_step = np.log1p(_AVG_PROFILE_GRID_PPM / 1e6)
        occupied = np.unique(np.floor(np.log(mz_all / lo) / log_step).astype(np.int64))
        grid = lo * np.exp((occupied + 0.5) * log_step)

        summed = np.zeros(grid.shape, dtype=np.float64)
        target_integral = 0.0
        for mz, intensity, _, _ in scans:
            order = np.argsort(mz, kind="stable")
            mz_sorted, int_sorted = mz[order], intensity[order]
            target_integral += float(np.trapezoid(int_sorted, mz_sorted))
            a = int(np.searchsorted(grid, mz_sorted[0], side="left"))
            b = int(np.searchsorted(grid, mz_sorted[-1], side="right"))
            if b > a:
                summed[a:b] += np.interp(grid[a:b], mz_sorted, int_sorted)
        grid_integral = float(np.trapezoid(summed, grid))
        if grid_integral > 0:
            summed *= target_integral / grid_integral
        return grid, summed

    def xic(
        self,
        mzs,
        ppm: float = 5,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
        ms_type: MsType | None = "Ms",
        stream: str | None = None,
    ) -> tuple[np.ndarray, np.ndarray]:
        # NumPy reimplementation of the Thermo MassRange chromatogram: for each
        # target m/z, sum the centroid intensities falling in its ppm
        # window [mz(1-ppm), mz(1+ppm)], per selected scan.
        #
        # Vectorized per scan via a sorted prefix sum: peaks in [low, high] are
        # the half-open index range [searchsorted(left), searchsorted(right)),
        # so the window sum is cumsum[right] - cumsum[left] for all targets at
        # once. Scales to "all peaks as targets" on large files.
        mzs = np.asarray(mzs, dtype=float)
        selected = self._selected(polarity, t_min, t_max, ms_type, stream)
        lows = mzs - mzs * ppm / 1e6
        highs = mzs + mzs * ppm / 1e6

        intensities = np.zeros((len(mzs), len(selected)), dtype=np.float64)
        for j, scan in enumerate(selected):
            # The selection carries no peaks (see _all_scans), so read them
            # here -- only for the scans this chromatogram is over.
            peaks = self._raw.scan(int(scan["scan_number"]))
            scan_mz = np.asarray(peaks["mz"], dtype=np.float64)
            scan_int = np.asarray(peaks["intensity"], dtype=np.float64)
            order = np.argsort(scan_mz)
            scan_mz = scan_mz[order]
            prefix = np.concatenate(([0.0], np.cumsum(scan_int[order])))
            left = np.searchsorted(scan_mz, lows, side="left")
            right = np.searchsorted(scan_mz, highs, side="right")
            intensities[:, j] = prefix[right] - prefix[left]

        times = np.array([s["retention_time"] * _SECONDS_PER_MINUTE for s in selected])
        return intensities, times

    def ms2_events_by_scan(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
    ) -> dict[int, tuple[float, str]]:
        # Mirror the Thermo path: parse the event from the rendered filter
        # string. OpenTFRaw's build_filter now renders it for Exploris too once
        # the scan-event reaction is decoded (e.g. "... ms2 100.0757@hcd3.00").
        out: dict[int, tuple[float, str]] = {}
        for s in self._selected(polarity, t_min, t_max, ms_type="Ms2"):
            scan_number = int(s["scan_number"])
            filter_string = self._raw.scan_filter(scan_number) or s.get("filter_string")
            if not filter_string:
                continue
            event = _parse_ms2_event(filter_string)
            if event:
                out[scan_number] = event
        return out

    def ms2_acquisition_info(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
    ) -> tuple[float | None, dict[int, float], dict[int, str]]:
        # The calibrated "HCD Energy V:" and "MS2 Isolation Width:" live in the
        # per-scan trailer (generic record), surfaced by the scan_parameters()
        # accessor.
        scan_idx_to_width: dict[int, float] = {}
        scan_idx_to_hcd: dict[int, str] = {}
        for s in self._selected(polarity, t_min, t_max, ms_type="Ms2"):
            scan_number = int(s["scan_number"])
            params = self._raw.scan_parameters(scan_number) or {}
            width = _trailer_numbers(params, (MS2_ISOLATION_WIDTH,))
            if MS2_ISOLATION_WIDTH in width:
                scan_idx_to_width[scan_number] = width[MS2_ISOLATION_WIDTH]
            hcd = params.get(MS2_HCD_ENERGY)
            scan_idx_to_hcd[scan_number] = "" if hcd is None else str(hcd)
        return *_ms2_isolation_widths(scan_idx_to_width), scan_idx_to_hcd

    def ms2_scan_records(
        self,
        polarity: Polarity | None = None,
        t_min: float | None = None,
        t_max: float | None = None,
    ) -> list[dict]:
        records = []
        for s in self._selected(polarity, t_min, t_max, ms_type="Ms2"):
            scan_number = int(s["scan_number"])
            trailer = self.scan_trailer(scan_number)
            records.append(
                _ms2_scan_record(
                    scan_number,
                    s["retention_time"] * _SECONDS_PER_MINUTE,
                    s["total_ion_current"],
                    self._raw.scan_filter(scan_number) or s.get("filter_string"),
                    _trailer_numbers(trailer, _MS2_RECORD_TRAILER_NUMBERS),
                    trailer.get(MS2_HCD_ENERGY),
                )
            )
        return records

    def ms2_centroids_for_scans(
        self, scan_indices: list[int]
    ) -> tuple[list[dict], list[float]]:
        by_num = {int(s["scan_number"]): s for s in self._all_scans()}
        centroids: list[dict] = []
        tic_values: list[float] = []
        for scan_idx in scan_indices:
            s = by_num[int(scan_idx)]
            labels = self._raw.centroid_labels(int(scan_idx))
            masses = np.asarray(labels["mz"], dtype=np.float64)
            intensities = np.asarray(labels["intensity"], dtype=np.float64)
            resolutions = np.asarray(labels["resolution"], dtype=np.float64)
            signal_to_noise = np.asarray(labels["signal_to_noise"], dtype=np.float64)
            # Keep only FT label peaks (finite resolution / S:N), as elsewhere.
            mask = np.isfinite(resolutions) & np.isfinite(signal_to_noise)
            centroids.append(
                {
                    "masses": masses[mask],
                    "intensities": intensities[mask],
                    "resolutions": resolutions[mask],
                    "signal_to_noise": signal_to_noise[mask],
                    "timestamp": s["retention_time"] * _SECONDS_PER_MINUTE,
                }
            )
            tic_values.append(float(s["total_ion_current"]))
        return centroids, tic_values


def backend_name() -> str:
    """The reader backend ``MASCOPE_THERMO_BACKEND`` selects.

    :return: ``"opentfraw"`` (the default) or ``"thermo"``
    :rtype: str
    :raises ValueError: When the variable names neither.
    """
    name = os.environ.get(ENV_BACKEND, "opentfraw").lower()
    if name not in ("thermo", "opentfraw"):
        raise ValueError(
            f"Unknown {ENV_BACKEND}={name!r}; expected 'thermo' or 'opentfraw'."
        )
    return name


def open_backend(datafile_path: str) -> ReaderBackend:
    """Open ``datafile_path`` with the backend selected by ``MASCOPE_THERMO_BACKEND``.

    Returns a context manager. Defaults to the OpenTFRaw backend; set
    ``MASCOPE_THERMO_BACKEND=thermo`` to use the legacy Thermo RawFileReader.
    """
    if backend_name() == "thermo":
        return ThermoBackend(datafile_path)
    return OpenTFRawBackend(datafile_path)


def averaged_profile_signature() -> str:
    """What computes an averaged profile, as a short tag safe in a file name.

    Names the reader ``MASCOPE_THERMO_BACKEND`` selects and, for OpenTFRaw, the
    reader's version and :data:`AVERAGED_PROFILE_GENERATION`:
    ``"otf2.0.0-g5"``. The Thermo library averages by itself and is named
    alone, ``"thermo"``.

    A profile one signature computed is not what another computes - reader
    2.0.0 moved the per-scan profile axis by several ppm, and generation 2
    the averaged heights by about 3% - so anything that caches a profile keys
    it on this. A reader upgrade changes it by itself; a change to the
    averaging has to bump the generation.

    :return: The signature, e.g. ``"otf2.0.0-g5"``
    :rtype: str
    """
    if backend_name() == "thermo":
        return "thermo"
    version = _distribution_version("opentfraw")
    return f"otf{version}-g{AVERAGED_PROFILE_GENERATION}"


@functools.cache
def _distribution_version(distribution: str) -> str:
    """Installed version of ``distribution``, read once per process."""
    return importlib.metadata.version(distribution)
