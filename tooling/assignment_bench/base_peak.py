"""``bench base-peak``: what the limits set against the brightest peak let
through where a scan starts above the reagent ion.

    bench.py base-peak [--card PATH] [--more FILE]

Three limits of ``mascope_tools.composition.reagents`` are a share of the
spectrum's brightest peak, its base peak: the probe that opens a secondary
channel, a reagent claim with its anchors, and the core a solvent ladder grows
from. The reagent ion is usually the base peak. A scan that starts above it
measures the same share of something fainter, so a fainter trace passes.

It reads the peak lists of the in-app control runs of develop's rolling
baseline card (or of the card named), each as its run read it, and prints:

- **Where the scans start**: per set, the files that start above the reagent
  ion, and their brightest peak. The reagent ion is the lightest anchor of the
  profile's library.
- **The cut**: every file that holds the reagent ion is cut above each of its
  anchors in turn, :data:`CUT_DA` above it so that its isotope lines go too, and
  read again with the engine's own functions. What opens or is claimed on the
  cut alone is counted. The cut is read a second time at the heights the whole
  scan asked for (``at full height``): what goes away there passed on the lower
  limit alone, and what stays came with the anchors that the cut took.
- **The channels opened on a probe**: how tall the probe is against the base
  peak and against the file's faint peaks, what the run made of its peak, and
  the rows committed through the channel.
- **A limit off the noise**: the files that would open each channel if its probe
  were asked for :data:`FAINT_TIMES` times the file's faint peaks instead.
- **The files that start above it**: for each channel opened on a probe, whether
  that probe would have reached the limit of a full scan. Its height is
  estimated from every set of the same reagent that holds the ion, cut where
  this set starts, by how much taller the base peak of the whole scan is.
- **Opened unseen**: the channels no probe of which the scan could show, opened
  all the same (``when_unobservable``), and the committed rows through them.

``--more FILE`` adds sets from another env of the same dev stack, for reagents
and windows the bench lacks: ``{"env": NAME, "sets": {"A": [SAMPLE, ...]}}``,
each sample by its newest completed in-app run. A set's name is a letter or two
and a digit. The file holds sample ids, so it stays out of the repository.

It reads as ``bench mass-scatter`` does (``mass_scatter.py``): through read-only
database sessions, without the bench's lock, writing nothing, every line
through the card's scrub.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import inspection  # noqa: E402
import mass_scatter  # noqa: E402
import run as bench_run  # noqa: E402

from mascope_tools.composition.mechanism_notation import mechanism_key  # noqa: E402
from mascope_tools.composition.profiles import get_reagent_profile  # noqa: E402
from mascope_tools.composition.reagents import (  # noqa: E402
    DEFAULT_ANCHOR_MIN_RELATIVE_INTENSITY,
    DEFAULT_CHANNEL_MATCH_PPM,
    DEFAULT_CHANNEL_MIN_RELATIVE_INTENSITY,
    DEFAULT_LADDER_CORE_MIN_RELATIVE_INTENSITY,
    DEFAULT_REAGENT_MIN_RELATIVE_INTENSITY,
    STATUS_FOUND,
    STATUS_UNOBSERVABLE,
    ChannelEvidence,
    ReagentCalibration,
    ReagentCluster,
    detect_channels,
    ion_ladders,
    match_ion_ladders,
    match_reagent_clusters,
    present_notations,
    reagent_library,
    secondary_channels,
)


#: How far above an anchor a spectrum is cut, in Da: past its isotope lines one
#: and two mass units up, bromide's 81Br among them, and under the next ion.
CUT_DA = 2.5

#: Queries at once: the database is shared.
READERS = 3

#: The tiers of a row the run commits.
COMMITTED = ("assigned", "candidate")

#: The percentiles an estimate is given at: its low end, middle and high end.
PERCENTILES = (10, 50, 90)

#: The percentile of a file's peak heights that stands in for its noise.
FAINT = 5

#: The limit off the noise that is tried, in times a file's faint peaks. The
#: probes that are an isotope line of another ion stand 7.2 times above them at
#: most, and those of the full scans 22 times at least.
FAINT_TIMES = 10

#: The reagents, by profile, in the command's own words.
REAGENTS = {
    "BR": "bromide",
    "IODIDE": "iodide",
    "NO3": "nitrate",
    "NO3_15N": "15N nitrate",
    "UR": "uronium",
    "EASYIC_POS": "charge transfer, positive",
    "EASYIC_NEG": "charge transfer, negative",
}

_SET_NAME = re.compile(r"^[A-Z][A-Za-z]?\d?$")


class Own(str):
    """A table's cell in the command's own words: an ion or a channel of the
    library. The scrub reads it as a title is read, not as the bench's data."""


# ------------------------------------------------------------- the queries


class Reader(mass_scatter.Reader):
    """The fixed queries this command makes, beside ``mass-scatter``'s own."""

    def newest_runs(self, samples: Iterable[str]) -> list[dict]:
        """Each sample's newest completed in-app control run."""
        # Through the row's JSON: an older schema has no ``decoy`` column.
        return self.query(
            "select distinct on (sample_item_id) sample_item_id as sample, "
            "peak_assignment_run_id as run from peak_assignment_run r "
            f"where sample_item_id in ({mass_scatter._ids(samples)}) "
            f"and engine = '{bench_run.ENGINE}' and status = 'completed' "
            "and to_jsonb(r) ->> 'decoy' is null "
            "and config -> 'resolved_profile' ->> 'profile' is not null "
            "order by sample_item_id, peak_assignment_run_utc_created desc, "
            "peak_assignment_run_id"
        )

    def chemistry(self, runs: Iterable[str]) -> list[dict]:
        """What each run resolved, and the mechanisms its sample's mode names."""
        return self.query(
            "select r.peak_assignment_run_id as run, "
            "config -> 'resolved_profile' as resolved, i.polarity, "
            "m.ionization_mechanism_ids as mode from peak_assignment_run r "
            "join sample_item i on i.sample_item_id = r.sample_item_id "
            "left join ionization_mode m "
            "on m.ionization_mode_id = i.ionization_mode_id "
            f"where r.peak_assignment_run_id in ({mass_scatter._ids(runs)}) "
            "order by r.peak_assignment_run_id"
        )

    def mechanisms(self) -> list[dict]:
        return self.query(
            "select ionization_mechanism_id as id, ionization_mechanism as notation, "
            "ionization_mechanism_polarity as polarity from ionization_mechanism "
            "order by ionization_mechanism_id"
        )

    def peaks(self, runs: Iterable[str]) -> list[dict]:
        """Every peak of the runs, a list per column, by rising m/z. A ledger
        holds one row for each peak its run read."""
        columns = {
            "mz": "sample_peak_mz",
            "height": "sample_peak_intensity",
            "role": "role",
            "tier": "tier",
            "mechanism": "ionization_mechanism_id",
            "ion": "ion_formula",
            # The pre-pass's own claim: not one made on the batch's word.
            "claim": "case when provenance -> 'reagent' ->> 'reason' is null "
            "then provenance -> 'reagent' ->> 'ion' end",
            "line": "isotope_label",
        }
        order = "order by sample_peak_mz, sample_peak_id"
        return self.query(
            "select peak_assignment_run_id as run, "
            + ", ".join(
                f'json_agg({sql} {order}) as "{name}"' for name, sql in columns.items()
            )
            + " from peak_assignment where peak_assignment_run_id in "
            f"({mass_scatter._ids(runs)}) group by 1 order by 1"
        )


# ------------------------------------------------------------- the spectra


@dataclass(frozen=True)
class Spectrum:
    """One file's peaks as its run read them, and what the run made of each.

    :ivar reach_ppm: The window its reagent claims were made in.
    :ivar mode: The channels its ionization mode declares.
    :ivar known: The channels the deployment can express, in its polarity.
    :ivar recorded: The run's own verdict per secondary channel.
    :ivar channel: Each row's channel, by its standard notation; None for none.
    :ivar claim: The source ion the run's pre-pass claimed the peak as.
    """

    mz: np.ndarray
    height: np.ndarray
    profile: str
    reach_ppm: float
    mode: tuple[str, ...]
    known: frozenset[str]
    recorded: dict[str, tuple[str, bool]]
    role: list[str]
    tier: list[str]
    channel: list[str | None]
    ion: list[str | None]
    claim: list[str | None]
    line: list[str | None]

    @property
    def base(self) -> float:
        return float(self.height.max())

    def above(self, start: float) -> np.ndarray:
        """The positions of the peaks from ``start`` up."""
        return np.flatnonzero(self.mz >= start)

    def starts_above(self, mz: float) -> bool:
        """Whether the scan starts above an ion, as ``detect_channels`` reads a
        scan's range: off its peaks."""
        return float(self.mz[0]) > mz * (1 + DEFAULT_CHANNEL_MATCH_PPM * 1e-6)

    def ends_below(self, mz: float) -> bool:
        """Whether the scan ends below an ion."""
        return float(self.mz[-1]) < mz * (1 - DEFAULT_CHANNEL_MATCH_PPM * 1e-6)

    def holds(self, mz: float) -> bool:
        """Whether an ion is inside the scan."""
        return not (self.starts_above(mz) or self.ends_below(mz))

    @property
    def faintest(self) -> float:
        """The height of its faint peaks, as a stand-in for the noise, which a
        ledger does not keep: the :data:`FAINT` percentile."""
        return float(np.percentile(self.height, FAINT))

    @property
    def commits(self) -> int:
        """The monoisotopic rows it commits."""
        return sum(
            role == mass_scatter.ROLE_M0 and tier in COMMITTED
            for role, tier in zip(self.role, self.tier, strict=True)
        )

    def committed(self, notation: str) -> Counter:
        """The monoisotopic rows committed through a channel, by tier."""
        key = mechanism_key(notation)
        return Counter(
            tier
            for role, tier, channel in zip(
                self.role, self.tier, self.channel, strict=True
            )
            if role == mass_scatter.ROLE_M0 and tier in COMMITTED and channel == key
        )


def anchors(profile: str) -> list[ReagentCluster]:
    """A profile's anchors by rising m/z; the first is its reagent ion."""
    return sorted((c for c in reagent_library(profile) if c.anchor), key=lambda c: c.mz)


@dataclass(frozen=True)
class Reading:
    """What the reagent pass makes of a spectrum, or of the part above a cut.
    Peaks are named by their position in the whole spectrum.

    :ivar channels: The evidence per secondary channel, by its notation.
    :ivar ions: The peaks claimed as a library ion, each with the ion.
    :ivar rungs: The peaks claimed as a rung of a solvent ladder.
    :ivar lines: The peaks claimed as an isotope line of either.
    :ivar calibration: What the anchors said of the mass axis.
    """

    channels: dict[str, ChannelEvidence]
    ions: dict[int, str]
    rungs: dict[int, str]
    lines: dict[int, str]
    calibration: ReagentCalibration

    @property
    def claimed(self) -> set[int]:
        return {*self.ions, *self.rungs, *self.lines}


def read(
    spectrum: Spectrum, start: float | None = None, full_height: bool = False
) -> Reading:
    """The engine's own reading of a spectrum: the channels it opens, the
    reagent's claims and the ladders', in the order of its reagent pass.

    :param start: Read the peaks from this m/z up alone.
    :param full_height: Keep every limit at the height the whole scan asked for.
    """
    at = np.arange(len(spectrum.mz)) if start is None else spectrum.above(start)
    mz, height = spectrum.mz[at], spectrum.height[at]
    if not len(at):
        return Reading({}, {}, {}, {}, ReagentCalibration(0.0, spectrum.reach_ppm))
    taller = spectrum.base / float(height.max()) if full_height else 1.0
    profile = get_reagent_profile(spectrum.profile)
    evidence = detect_channels(
        secondary_channels(profile.name),
        mz,
        height,
        min_relative_intensity=DEFAULT_CHANNEL_MIN_RELATIVE_INTENSITY * taller,
    )
    hits, calibration = match_reagent_clusters(
        reagent_library(profile.name),
        mz,
        height,
        claim_ppm=spectrum.reach_ppm,
        purity=profile.label_purity,
        min_relative_intensity=DEFAULT_REAGENT_MIN_RELATIVE_INTENSITY * taller,
        anchor_min_relative_intensity=DEFAULT_ANCHOR_MIN_RELATIVE_INTENSITY * taller,
    )
    opened = [n for n in present_notations(evidence) if n in spectrum.known]
    rungs, _ = match_ion_ladders(
        ion_ladders(profile.name),
        mz,
        height,
        calibration=calibration,
        taken=[hit.index for hit in hits],
        channels=[*spectrum.mode, *(n for n in opened if n not in spectrum.mode)],
        claim_ppm=spectrum.reach_ppm,
        purity=profile.label_purity,
        core_min_relative_intensity=DEFAULT_LADDER_CORE_MIN_RELATIVE_INTENSITY * taller,
        min_relative_intensity=DEFAULT_REAGENT_MIN_RELATIVE_INTENSITY * taller,
    )
    return Reading(
        channels={e.notation: e for e in evidence},
        ions={int(at[h.index]): h.cluster.label for h in hits if not h.is_isotopologue},
        rungs={
            int(at[h.index]): h.cluster.label for h in rungs if not h.is_isotopologue
        },
        lines={
            int(at[h.index]): h.cluster.label
            for h in (*hits, *rungs)
            if h.is_isotopologue
        },
        calibration=calibration,
    )


# ----------------------------------------------------------- the known answer


@dataclass
class CutChannel:
    """One channel over a set's cut files.

    :ivar full: Files whose whole scan opens it.
    :ivar cut: Files whose cut scan opens it.
    :ivar lower: Files it opens in on a probe only the lower limit lets through.
    :ivar over: How many times the whole file's faint peaks each such probe is.
    :ivar unseen: Files it opens in because the cut scan could not show it.
    :ivar wrong: Those of them whose whole scan leaves it shut.
    :ivar other: Files it opens in on the cut alone for any other reason.
    :ivar closed: Files the cut closes it in.
    """

    full: int = 0
    cut: int = 0
    lower: int = 0
    over: list[float] = field(default_factory=list)
    unseen: int = 0
    wrong: int = 0
    other: int = 0
    closed: int = 0


@dataclass
class Cut:
    """A set's files cut above one anchor.

    :ivar anchor: The anchor's label.
    :ivar files: The files that hold it and have a peak above the cut.
    :ivar taller: How much taller each file's base peak is than the cut's.
    :ivar channels: Per secondary channel.
    :ivar full: The library ions and rungs the whole scan claims above the cut.
    :ivar new: Those only the cut claims, on peaks the whole scan left.
    :ivar new_rungs: The rungs among them.
    :ivar new_lower: Those of them gone again at the whole scan's heights.
    :ivar new_lines: The isotope lines only the cut claims.
    :ivar lost: The ions and rungs the cut no longer claims.
    :ivar committed: The peaks of ``new`` the run commits an analyte on.
    :ivar labels: ``new`` by ion.
    :ivar moved: Each file's correction on the cut less the whole scan's, ppm.
    :ivar moved_lower: The part of it that is the lower limit's.
    :ivar unanchored: The files the cut leaves no anchor.
    :ivar new_anchors: The anchors only the cut reads, over the files.
    """

    anchor: str
    files: int = 0
    taller: list[float] = field(default_factory=list)
    channels: dict[str, CutChannel] = field(default_factory=dict)
    full: int = 0
    new: int = 0
    new_rungs: int = 0
    new_lower: int = 0
    new_lines: int = 0
    lost: int = 0
    committed: int = 0
    labels: Counter = field(default_factory=Counter)
    moved: list[float] = field(default_factory=list)
    moved_lower: list[float] = field(default_factory=list)
    unanchored: int = 0
    new_anchors: int = 0

    def add(self, spectrum: Spectrum, whole: Reading, start: float) -> None:
        """One file: the whole scan's reading beside the cut's."""
        at = spectrum.above(start)
        if not len(at):
            return
        cut, held = read(spectrum, start), read(spectrum, start, full_height=True)
        top = float(spectrum.height[at].max())
        self.files += 1
        self.taller.append(spectrum.base / top)
        for notation, now in cut.channels.items():
            count = self.channels.setdefault(notation, CutChannel())
            before = whole.channels[notation].present
            count.full += before
            count.cut += now.present
            count.closed += before and not now.present
            unseen = now.present and now.status == STATUS_UNOBSERVABLE
            count.unseen += unseen
            count.wrong += unseen and not before
            if now.present and not before and not unseen:
                if not held.channels[notation].present:
                    count.lower += 1
                    count.over += over_faint(spectrum, now, top)
                else:
                    count.other += 1
        before = {
            i: label
            for i, label in {**whole.ions, **whole.rungs}.items()
            if spectrum.mz[i] >= start
        }
        now = {**cut.ions, **cut.rungs}
        new = sorted(set(now) - whole.claimed)
        self.full += len(before)
        self.new += len(new)
        self.new_rungs += sum(i in cut.rungs for i in new)
        self.new_lower += sum(i not in held.claimed for i in new)
        self.new_lines += len(set(cut.lines) - whole.claimed)
        self.lost += len(set(before) - cut.claimed)
        self.committed += sum(
            spectrum.role[i] in (mass_scatter.ROLE_M0, mass_scatter.ROLE_ISOTOPE)
            and spectrum.tier[i] in COMMITTED
            for i in new
        )
        self.labels.update(now[i] for i in new)
        offset = cut.calibration.offset_ppm
        self.moved.append(offset - whole.calibration.offset_ppm)
        self.moved_lower.append(offset - held.calibration.offset_ppm)
        self.unanchored += not cut.calibration.anchors
        self.new_anchors += len(
            {a for a, _ in cut.calibration.anchors}
            - {a for a, _ in whole.calibration.anchors}
        )


def cuts(spectra: list[Spectrum]) -> list[Cut]:
    """A set's files that hold the reagent ion, cut above each anchor."""
    out = []
    series = anchors(spectra[0].profile)
    kept = whole_scans(spectra)
    wholes = [read(s) for s in kept]
    for anchor in series:
        cut = Cut(anchor.label)
        for spectrum, whole in zip(kept, wholes, strict=True):
            cut.add(spectrum, whole, anchor.mz + CUT_DA)
        if cut.files:
            out.append(cut)
    return out


# ------------------------------------------------- the files that start above


@dataclass(frozen=True)
class Estimate:
    """What a set of full scans says of a scan of the same reagent that starts
    higher.

    :ivar files: The full scans read.
    :ivar taller: How much taller their base peak is than the brightest from the
        start up, at :data:`PERCENTILES`.
    :ivar above: That brightest peak's height, the median.
    :ivar opens: Per channel, the full scans that open it on a probe.
    """

    files: int
    taller: tuple[float, ...]
    above: float
    opens: dict[str, int]


def whole_scans(spectra: list[Spectrum]) -> list[Spectrum]:
    """The files of a set that hold the reagent ion."""
    series = anchors(spectra[0].profile)
    return [s for s in spectra if series and s.holds(series[0].mz)]


def scan_start(spectra: list[Spectrum]) -> float:
    """Where a set's scans start, the median of the files: past the isotope
    lines of an anchor the scan starts just above, which a full scan would
    show brighter than anything that follows."""
    start = float(np.median([s.mz[0] for s in spectra]))
    passed = [a.mz + CUT_DA for a in anchors(spectra[0].profile) if a.mz < start]
    return max([start, *passed])


def estimate(full: list[Spectrum], start: float) -> Estimate | None:
    """The estimate for a scan from ``start``, off the files of ``full`` that
    hold the reagent ion; None where none does."""
    kept = [s for s in whole_scans(full) if len(s.above(start))]
    if not kept:
        return None
    above = [float(s.height[s.above(start)].max()) for s in kept]
    taller = [s.base / top for s, top in zip(kept, above, strict=True)]
    return Estimate(
        len(kept),
        tuple(float(v) for v in np.percentile(taller, PERCENTILES)),
        float(np.median(above)),
        {
            c.notation: shown(kept, c.notation)
            for c in secondary_channels(kept[0].profile)
        },
    )


def evidence(
    spectrum: Spectrum,
    notation: str,
    limit: float = DEFAULT_CHANNEL_MIN_RELATIVE_INTENSITY,
) -> ChannelEvidence:
    """What the spectrum says of one channel of its profile, its probe asked for
    ``limit`` of the base peak."""
    channels = [
        c for c in secondary_channels(spectrum.profile) if c.notation == notation
    ]
    return detect_channels(
        channels, spectrum.mz, spectrum.height, min_relative_intensity=limit
    )[0]


def over_faint(
    spectrum: Spectrum, found: ChannelEvidence, base: float | None = None
) -> list[float]:
    """How many times the file's faint peaks a channel's probe is; empty where
    those have no height. ``base`` is the base peak the evidence was read at,
    the spectrum's own unless it was cut."""
    faint = spectrum.faintest
    height = found.relative_intensity * (spectrum.base if base is None else base)
    return [height / faint] if faint > 0 else []


@dataclass(frozen=True)
class FaintLimit:
    """One channel over a set's files, its probe asked for :data:`FAINT_TIMES`
    the file's faint peaks instead of a share of the base peak.

    :ivar files: The files that could show a probe.
    :ivar now: Those that open the channel on one at the engine's limit.
    :ivar then: Those that open it at the limit tried.
    :ivar opened: Those only the limit tried opens it in.
    :ivar shut: Those it shuts it in.
    """

    files: int
    now: int
    then: int
    opened: int
    shut: int


def faint_limit(spectra: list[Spectrum], notation: str) -> FaintLimit:
    """What a limit off the noise would do to a channel."""
    found = []
    for s in spectra:
        now = evidence(s, notation)
        if now.status == STATUS_UNOBSERVABLE:
            continue
        then = evidence(s, notation, FAINT_TIMES * s.faintest / s.base)
        found.append((now.status == STATUS_FOUND, then.status == STATUS_FOUND))
    return FaintLimit(
        len(found),
        sum(now for now, _ in found),
        sum(then for _, then in found),
        sum(then and not now for now, then in found),
        sum(now and not then for now, then in found),
    )


def shown(spectra: list[Spectrum], notation: str) -> int:
    """How many of the files show a probe of the channel."""
    return sum(evidence(s, notation).status == STATUS_FOUND for s in spectra)


def on_a_probe(
    spectra: list[Spectrum],
) -> dict[str, list[tuple[Spectrum, ChannelEvidence]]]:
    """The files that open each channel on a probe, and on what."""
    found = {}
    for channel in secondary_channels(spectra[0].profile):
        seen = [(s, evidence(s, channel.notation)) for s in spectra]
        seen = [(s, e) for s, e in seen if e.status == STATUS_FOUND]
        if seen:
            found[channel.notation] = seen
    return found


def adds(spectrum: Spectrum, notation: str) -> bool:
    """Whether opening the channel adds it to the run: one the mode declares
    is searched whatever the spectrum says."""
    return notation in spectrum.known and notation not in spectrum.mode


def read_as(spectrum: Spectrum, mz: float) -> str:
    """What the run made of the peak at ``mz``, in the command's own words."""
    role = spectrum.role[int(np.argmin(np.abs(spectrum.mz - mz)))]
    return {
        "reagent": "source ion",
        mass_scatter.ROLE_ISOTOPE: "isotope line of another ion",
        mass_scatter.ROLE_M0: "analyte",
    }.get(role, "nothing")


def commits(spectra: list[Spectrum], notation: str) -> str:
    """The rows the files commit through a channel: assigned + candidate."""
    rows = sum((s.committed(notation) for s in spectra), Counter())
    return " + ".join(str(rows[tier]) for tier in COMMITTED)


# --------------------------------------------------------------- the command


@dataclass
class BasePeak(mass_scatter.MassScatter):
    """``bench base-peak``: the readings above, printed as ``inspect`` prints.

    :ivar more: The sets to read from another env (``--more``).
    :ivar elsewhere: That env's queries; None without ``more``.
    """

    command = "base-peak"
    more: dict[str, list[str]] = field(default_factory=dict)
    elsewhere: Reader | None = None

    def gather(self) -> None:
        self._tables = self.reader.tables()
        start, end = self._window_of_card()
        jobs = self._of_card(start, end)
        if taken := sorted({job[0] for job in jobs} & set(self.more)):
            raise inspection.InspectError(
                f"--more names a set the bench has: {', '.join(taken)}"
            )
        for name, samples in self.more.items():
            by_sample = {
                r["sample"]: r["run"] for r in self.elsewhere.newest_runs(samples)
            }
            jobs.append((name, samples, by_sample, self.elsewhere))
        with ThreadPoolExecutor(READERS) as pool:
            read_sets = list(pool.map(lambda job: self._spectra(*job), jobs))
        sets = {}
        for (name, samples, *_), spectra in zip(jobs, read_sets, strict=True):
            if len(spectra) < len(samples):
                self.say(
                    "set {name}: {n} of {of} samples have no run to read",
                    name=name,
                    n=len(samples) - len(spectra),
                    of=len(samples),
                )
            if len({s.profile for s in spectra}) > 1:
                raise inspection.InspectError(f"set {name} mixes reagents")
            if spectra:
                sets[name] = spectra
        if not sets:
            raise inspection.InspectError(
                "the bench holds no run of the card, as while a run puts its "
                "database back"
            )
        self._starts(sets)
        self._cuts({name: cuts(spectra) for name, spectra in sets.items()}, sets)
        self._probes(sets)
        self._faint_limit(sets)
        self._started_above(sets)
        self._unseen(sets)
        self._checks(sets)

    # ------------------------------------------------------------- reading

    def _of_card(self, start: str, end: str) -> list[tuple]:
        """The card's sets, as :meth:`_spectra` takes them."""
        # Oldest first, so the newest run of a sample stands.
        by_sample = {
            r["sample"]: r["run"] for r in self.reader.control_runs(start, end)
        }
        plans = bench_run.plan_sets(
            self.state,
            list(self.state.get("sets") or {}),
            self.state.get("reference") or {},
        )
        return [
            (name, plan.samples, by_sample, self.reader) for name, plan in plans.items()
        ]

    def _spectra(
        self, name: str, samples: list[str], by_sample: dict[str, str], reader: Reader
    ) -> list[Spectrum]:
        runs = [by_sample[s] for s in samples if s in by_sample]
        if not runs:
            return []
        mechanisms = reader.mechanisms()
        notation = {m["id"]: mechanism_key(m["notation"]) for m in mechanisms}
        chemistry = {r["run"]: r for r in reader.chemistry(runs)}
        peaks = {r["run"]: r for r in reader.peaks(runs)}
        if not peaks:
            raise inspection.InspectError(
                f"the runs of set {name} hold no ledger, as while a run puts the "
                "database back"
            )
        out = []
        for run in runs:
            if run not in peaks or run not in chemistry:
                continue
            held, said = peaks[run], chemistry[run]
            resolved = said["resolved"]
            out.append(
                Spectrum(
                    mz=np.array(held["mz"], dtype=float),
                    height=np.array(held["height"], dtype=float),
                    profile=resolved["profile"],
                    # The claims came before the sample's own width bounded
                    # the window.
                    reach_ppm=float(
                        (resolved.get("fitted_window") or {}).get(
                            "class_mz_precision_ppm"
                        )
                        or resolved["mz_precision_ppm"]
                    ),
                    mode=tuple(
                        notation[m] for m in said.get("mode") or [] if m in notation
                    ),
                    known=frozenset(
                        mechanism_key(m["notation"])
                        for m in mechanisms
                        if m["polarity"] == said["polarity"]
                    ),
                    recorded={
                        mechanism_key(e["channel"]): (e["status"], e["present"])
                        for e in resolved.get("channel_evidence") or []
                    },
                    role=held["role"],
                    tier=held["tier"],
                    channel=[notation.get(m) for m in held["mechanism"]],
                    ion=held["ion"],
                    claim=held["claim"],
                    line=held["line"],
                )
            )
        return out

    # ------------------------------------------------------------ printing

    def _table(self, title: str, heads: list[str], rows: list[list]) -> None:
        self.say("")
        self.say(title)
        self.say("")
        self.say("| " + " | ".join(heads) + " |")
        self.say("|" + "---|" * len(heads))
        for row in rows:
            # The command's own words go in the line, a value beside it.
            cells = {f"c{i}": v for i, v in enumerate(row) if not isinstance(v, Own)}
            self.say(
                "| "
                + " | ".join(
                    str(v) if isinstance(v, Own) else f"{{c{i}}}"
                    for i, v in enumerate(row)
                )
                + " |",
                **cells,
            )

    def _starts(self, sets: dict[str, list[Spectrum]]) -> None:
        body = []
        for name, spectra in sets.items():
            series = anchors(spectra[0].profile)
            tops: Counter = Counter()
            for s in spectra:
                i = int(np.argmax(s.height))
                kind = "reagent" if s.role[i] == "reagent" else "analyte"
                if s.role[i] not in ("reagent", mass_scatter.ROLE_M0):
                    kind = "neither"
                tops[(s.ion[i] or "-", kind, f"{s.mz[i]:.1f}")] += 1
            body.append(
                [
                    name,
                    Own(REAGENTS.get(spectra[0].profile, "other")),
                    len(spectra),
                    f"{min(s.mz[0] for s in spectra):.0f} to "
                    f"{max(s.mz[0] for s in spectra):.0f}",
                    *(
                        sum(
                            bool(series) and s.starts_above(series[at].mz)
                            for s in spectra
                        )
                        for at in (0, -1)
                    ),
                    sum(bool(series) and s.ends_below(series[0].mz) for s in spectra),
                    "; ".join(
                        f"{ion} at {mz}, {kind} ({n})"
                        for (ion, kind, mz), n in sorted(
                            tops.items(), key=lambda item: (-item[1], item[0])
                        )[:3]
                    ),
                ]
            )
        self._table(
            "Where the scans start. Above the ion: the files whose lowest peak is "
            "above the reagent ion. Above all: above every anchor of the library. "
            "Below the ion: the files whose highest peak is below it. "
            "Brightest: the three commonest brightest peaks, as the run read each.",
            [
                "set",
                "reagent",
                "files",
                "lowest peak",
                "above the ion",
                "above all",
                "below the ion",
                "brightest",
            ],
            body,
        )

    def _cuts(
        self, found: dict[str, list[Cut]], sets: dict[str, list[Spectrum]]
    ) -> None:
        channels, claims, moves = [], [], []
        for name, parts in found.items():
            for cut in parts:
                where = [name, Own(cut.anchor), cut.files]
                for notation, c in cut.channels.items():
                    channels.append(
                        [
                            *where,
                            Own(notation),
                            c.full,
                            c.cut,
                            c.lower,
                            f"{min(c.over):.1f} to {max(c.over):.1f}"
                            if c.over
                            else "-",
                            c.unseen,
                            c.wrong,
                            c.other,
                            c.closed,
                        ]
                    )
                claims.append(
                    [
                        *where,
                        f"{np.median(cut.taller):.1f}",
                        cut.full,
                        cut.new,
                        cut.new_lower,
                        cut.new_rungs,
                        cut.new_lines,
                        cut.committed,
                        cut.lost,
                        Own(
                            ", ".join(
                                f"{label} {n}"
                                for label, n in sorted(
                                    cut.labels.items(), key=lambda i: (-i[1], i[0])
                                )
                            )
                            or "-"
                        ),
                    ]
                )
                moved, lower = np.abs(cut.moved), np.abs(cut.moved_lower)
                moves.append(
                    [
                        *where,
                        cut.unanchored,
                        cut.new_anchors,
                        *(f"{v:.2f}" for v in (np.median(moved), moved.max())),
                        *(f"{v:.2f}" for v in (np.median(lower), lower.max())),
                        f"{np.median([s.reach_ppm for s in sets[name]]):g}",
                    ]
                )
        cut_at = (
            f"Cut {CUT_DA:g} Da above an anchor, in the files that hold the reagent "
            "ion. "
        )
        self._table(
            f"{cut_at}Channels, by files: opened on the whole scan and on the cut; "
            "opened on the cut alone by the lower limit, and how many times the "
            f"whole file's faint peaks, their {FAINT}th percentile, the probes of "
            "those are; opened unseen, because the "
            "cut could show no probe, and of those the ones the whole scan leaves "
            "shut; opened on the cut alone otherwise; closed by the cut.",
            [
                "set",
                "cut above",
                "files",
                "channel",
                "whole",
                "cut",
                "lower limit",
                "over faint",
                "unseen",
                "unseen, whole shut",
                "otherwise",
                "closed",
            ],
            channels,
        )
        self._table(
            f"{cut_at}Claims, summed over the files of each cut: an ion above two "
            "anchors of a file is in both their rows. Taller: the whole scan's base "
            "peak over the cut's, the median. Whole: the source ions the whole "
            "scan claims above the cut. New: those claimed on the cut alone; of "
            "them, those gone again at the whole scan's heights, the ladder's "
            "rungs, and the peaks the run commits an analyte on. Lines: isotope "
            "lines claimed on the cut alone. Lost: ions only the whole scan claims.",
            [
                "set",
                "cut above",
                "files",
                "taller",
                "whole",
                "new",
                "gone at full height",
                "rungs",
                "lines",
                "on an analyte",
                "lost",
                "new ions",
            ],
            claims,
        )
        self._table(
            f"{cut_at}The anchors' mass correction, in ppm: how far it moves, and "
            "the part of that the lower limit makes. No anchor: files the cut "
            "leaves none, which are read uncorrected. New: anchors only the cut "
            "reads. Window: what a claim is made in.",
            [
                "set",
                "cut above",
                "files",
                "no anchor",
                "new",
                "moved, median",
                "moved, most",
                "lower limit, median",
                "lower limit, most",
                "window",
            ],
            moves,
        )

    def _probes(self, sets: dict[str, list[Spectrum]]) -> None:
        body = []
        for name, spectra in sets.items():
            series = anchors(spectra[0].profile)
            for notation, seen in on_a_probe(spectra).items():
                shares = [100 * e.relative_intensity for _, e in seen]
                kinds = Counter(read_as(s, e.mz) for s, e in seen)
                over = [times for s, e in seen for times in over_faint(s, e)]
                added = [s for s, _ in seen if adds(s, notation)]
                body.append(
                    [
                        name,
                        Own(notation),
                        len(spectra),
                        len(seen),
                        sum(
                            bool(series) and s.starts_above(series[0].mz)
                            for s, _ in seen
                        ),
                        len(added),
                        f"{np.median(shares):.3g}",
                        f"{min(shares):.3g}",
                        *(
                            tuple(f"{f(over):.1f}" for f in (np.median, min, max))
                            if over
                            else ("-", "-", "-")
                        ),
                        f"{np.median([e.mz_error_ppm for _, e in seen]):.1f}",
                        Own(
                            ", ".join(
                                f"{kind} {n}"
                                for kind, n in sorted(
                                    kinds.items(), key=lambda k: (-k[1], k[0])
                                )
                            )
                        ),
                        commits(added, notation),
                        sum(s.commits for s in added),
                    ]
                )
        self._table(
            "The channels a file opens on a probe. Above: those of them that start "
            "above the reagent ion. Adds: those whose mode does not declare the "
            "channel, so that the probe decides. Probe: its height in % of the "
            f"file's base peak; over the file's faint peaks, their {FAINT}th "
            "percentile; and how far off its mass it sits. Read as: what the run "
            "made of the probe's peak. Rows: the monoisotopic rows the files it "
            "adds to commit through the channel, assigned + candidate, of all they "
            "commit.",
            [
                "set",
                "channel",
                "files",
                "opened",
                "above",
                "adds",
                "probe, median",
                "probe, least",
                "over faint, median",
                "over faint, least",
                "over faint, most",
                "off, ppm",
                "read as",
                "rows",
                "of",
            ],
            body,
        )

    def _faint_limit(self, sets: dict[str, list[Spectrum]]) -> None:
        body = []
        for name, spectra in sets.items():
            for channel in secondary_channels(spectra[0].profile):
                tried = faint_limit(spectra, channel.notation)
                if tried.files:
                    body.append(
                        [
                            name,
                            Own(channel.notation),
                            tried.files,
                            tried.now,
                            tried.then,
                            tried.opened,
                            tried.shut,
                        ]
                    )
        self._table(
            f"A limit off the noise instead: a probe asked for {FAINT_TIMES} times "
            f"the file's faint peaks, their {FAINT}th percentile, in place of a share "
            "of the base peak. Files: those whose scan could show a probe. Now, "
            "then: those that open the channel on one at the engine's limit and at "
            "this one. Opened, shut: those this one opens it in, and shuts it in.",
            ["set", "channel", "files", "now", "then", "opened", "shut"],
            body,
        )

    def _started_above(self, sets: dict[str, list[Spectrum]]) -> None:
        estimates, body, claims = [], [], []
        limit = DEFAULT_CHANNEL_MIN_RELATIVE_INTENSITY
        for name, spectra in sets.items():
            series = anchors(spectra[0].profile)
            above = [s for s in spectra if series and s.starts_above(series[0].mz)]
            if not above:
                continue
            found = on_a_probe(above)
            start = scan_start(above)
            readings = [(s, read(s)) for s in above]
            claimed = [
                s.height[i] / s.base for s, r in readings for i in {**r.ions, **r.rungs}
            ]
            for other, full in sets.items():
                if full[0].profile != spectra[0].profile:
                    continue
                said = estimate(full, start)
                if said is None:
                    continue
                estimates.append(
                    [
                        name,
                        f"{start:.0f}",
                        other,
                        said.files,
                        *(f"{v:.1f}" for v in said.taller),
                        f"{np.median([s.base for s in above]) / said.above:.2g}",
                    ]
                )
                for notation, seen in found.items():
                    under = [
                        [s for s, e in seen if e.relative_intensity < limit * taller]
                        for taller in said.taller
                    ]
                    body.append(
                        [
                            name,
                            Own(notation),
                            other,
                            *(f"{100 * limit * t:.3g}" for t in said.taller),
                            len(seen),
                            *(len(files) for files in under),
                            *(
                                commits([s for s in u if adds(s, notation)], notation)
                                for u in under
                            ),
                            f"{said.opens[notation]} of {said.files}",
                        ]
                    )
                if claimed:
                    least = DEFAULT_REAGENT_MIN_RELATIVE_INTENSITY
                    claims.append(
                        [
                            name,
                            other,
                            len(claimed),
                            *(sum(v < least * t for v in claimed) for t in said.taller),
                        ]
                    )
        ends = [f"{p} %" if p != 50 else "median" for p in PERCENTILES]
        self._table(
            "The files that start above the ion: how much taller the base peak of a "
            "full scan is. Full scans: the files of a set of the same reagent that "
            "hold the ion, cut at the median start, past the isotope lines of an anchor just below it. Taller: the "
            "base peak over the brightest from there up, over its files. Same peak: "
            "this set's base peak over the full scans' brightest from there up; "
            "near 1 where the two measure one source alike.",
            ["set", "start", "full scans", "files", *ends, "same peak"],
            estimates,
        )
        self._table(
            "The channels those files open on a probe, at the limit a full scan would "
            "have set, at the three estimates, in % of the file's own base peak. "
            "Under: the files whose probe does not reach it, and the rows they commit "
            "through the channel, assigned + candidate. Opened: the full scans that "
            "open the channel on a probe of their own.",
            [
                "set",
                "channel",
                "full scans",
                *(f"limit, {e}" for e in ends),
                "files",
                *(f"under, {e}" for e in ends),
                *(f"rows under, {e}" for e in ends),
                "opened",
            ],
            body,
        )
        self._table(
            "The source ions those files claim, and those of them under the limit a "
            "full scan would have set, at the three estimates.",
            ["set", "full scans", "claimed", *(f"under, {e}" for e in ends)],
            claims,
        )

    def _unseen(self, sets: dict[str, list[Spectrum]]) -> None:
        body = []
        for name, spectra in sets.items():
            for channel in secondary_channels(spectra[0].profile):
                notation = channel.notation
                said = [(s, evidence(s, notation)) for s in spectra]
                blind = [(s, e) for s, e in said if e.status == STATUS_UNOBSERVABLE]
                if not blind:
                    continue
                own = [s for s, e in blind if e.present and adds(s, notation)]
                full = {
                    other: [
                        s
                        for s in others
                        if evidence(s, notation).status != STATUS_UNOBSERVABLE
                    ]
                    for other, others in sets.items()
                    if others[0].profile == spectra[0].profile
                }
                body.append(
                    [
                        name,
                        Own(notation),
                        len(spectra),
                        len(blind),
                        sum(notation in s.mode for s, _ in blind),
                        len(own),
                        commits(own, notation),
                        sum(s.commits for s in own),
                        "; ".join(
                            f"{other} {shown(scans, notation)} of {len(scans)}"
                            for other, scans in full.items()
                            if scans
                        )
                        or "-",
                    ]
                )
        self._table(
            "Channels no probe of which the scan could show. In the mode: the mode "
            "declares the channel itself, so no evidence is asked. Opened: the other "
            "files that searched it all the same. Rows: the monoisotopic rows those "
            "commit through it, assigned + candidate, of all they commit. Shown: "
            "the files of each set of the same reagent that show a probe, of those "
            "whose scan could.",
            [
                "set",
                "channel",
                "files",
                "unseen",
                "in the mode",
                "opened",
                "rows",
                "of",
                "shown",
            ],
            body,
        )

    def _checks(self, sets: dict[str, list[Spectrum]]) -> None:
        """Whether the readings above are the runs' own, on the whole scans."""
        self.say("")
        for name, spectra in sets.items():
            same = of = both = ours = theirs = 0
            for s in spectra:
                whole = read(s)
                for notation, e in whole.channels.items():
                    if notation in s.recorded:
                        of += 1
                        same += s.recorded[notation] == (e.status, e.present)
                here = {*whole.ions, *whole.rungs}
                run = {
                    i
                    for i, (claim, line) in enumerate(zip(s.claim, s.line, strict=True))
                    if claim and not line
                }
                both += len(here & run)
                ours += len(here - run)
                theirs += len(run - here)
            self.say(
                "check {name}: {same} of {of} channel verdicts are the run's own; "
                "source ions claimed by both {both}, here alone {ours}, by the run "
                "alone {theirs}",
                name=name,
                same=same,
                of=of,
                both=both,
                ours=ours,
                theirs=theirs,
            )


def read_more(path: Path) -> tuple[str, dict[str, list[str]]]:
    """``--more``'s file: the env, and its sets' samples."""
    try:
        said = json.loads(path.read_text(encoding="utf-8"))
        env, sets = said["env"], said["sets"]
        named = all(_SET_NAME.match(name) for name in sets)
        listed = all(isinstance(s, list) and s for s in sets.values())
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise inspection.InspectError(
            f"--more cannot be read ({type(error).__name__})"
        ) from None
    if not (isinstance(env, str) and named and listed):
        raise inspection.InspectError(
            "--more wants an env, and sets named by a letter or two and a digit, "
            "each with its samples"
        )
    return env, sets
