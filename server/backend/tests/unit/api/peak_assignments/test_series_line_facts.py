"""A batch peak's isotope lines read along the batch's series
(``series_line_facts``), and the per-sample 13C gate, recorded as facts
(MAS-1700).

The batch is stated: its batch peaks, each sample's members of them, and each
sample's peak list, in which every line stands where its reading's own peak
places it. The test's arithmetic is the library's
(``libraries/tools/tests/test_series_lines.py``); what is proven here is what
the series reads: which members are its files, what occupies a line, which
readings calibrate the run's bands, and what each batch peak records.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from mascope_backend.api.new.peak_assignments import batch_level, series_line_facts
from mascope_backend.api.new.peak_assignments.batch_peak_terms import (
    DEFAULT_DRIFT_MARGIN_PPM,
    ROLE_CODES,
)
from mascope_backend.api.new.peak_assignments.batch_stage_records import (
    BATCH_CHECKS_KEY,
    STAMPED_ISOTOPOLOGUE_OF_KEY,
    VETOES_KEY,
)
from mascope_backend.api.new.peak_assignments.batch_vetoes import ISO_VETO, LABEL_VETO
from mascope_backend.api.new.peak_assignments.isotope_line_facts import (
    ISOTOPE_LINES,
    record_isotope_lines,
)
from mascope_backend.api.new.peak_assignments.line_facts import predicted_envelope
from mascope_backend.api.new.peak_assignments.mass_gate import SpectrumLines
from mascope_backend.api.new.peak_assignments.peak_facts import PEAK_FACTS
from mascope_backend.api.new.peak_assignments.series_line_facts import (
    KIND_ARTIFACT,
    KIND_LINE,
    KIND_READING,
    KIND_REAGENT,
    SERIES_LINES,
    WHY_NO_FILE,
    WHY_NO_SNR,
    WHY_TOF,
    Reading,
    SampleSeries,
    Stamp,
    batch_series_lines,
    match_window,
    occupied,
    plan_readings,
    probe,
    stamp_of,
)
from mascope_tools.composition.line_tests import (
    ABSENT,
    FREE,
    NITRATE_14N,
    NITRATE_15N,
    OCCUPIED,
    OFFSCAN,
    SHADOWED,
)
from mascope_tools.composition.series_lines import (
    C13_OPEN,
    SOURCE_BIN,
    SOURCE_FIXED,
)


#: Every reading's channel, by its mechanism.
CHANNELS = {"im-1": "[M-H]-", "im-ln": NITRATE_15N, "im-n": NITRATE_14N}
MODE = "mode-1"
#: A frozen tolerance minted at a resolving power of 100 000.
TOL_PPM = DEFAULT_DRIFT_MARGIN_PPM + 0.5e6 / 100_000
MATCH_PPM = 3.0
HEIGHT = 1.0e5
SNR = 1000.0


def anchor(peak_id, formula=None, ion=None, **kw):
    return SimpleNamespace(
        batch_peak_id=peak_id,
        consensus_formula=formula,
        consensus_ion_formula=ion,
        consensus_role=kw.get("role"),
        isotopologue_of=kw.get("isotopologue_of"),
        ionization_mechanism_id=kw.get("mechanism", "im-1" if formula else None),
        ionization_mode_id=kw.get("mode", MODE),
        intensity_variable=kw.get("unit", "sum_peak_heights"),
        mz_tol_ppm=kw.get("tol", TOL_PPM),
        provenance=kw.get("provenance", {}),
    )


def vetoed(peak, key=ISO_VETO):
    """A batch peak carrying a standing veto of its reading."""
    peak.provenance = {
        BATCH_CHECKS_KEY: {
            "formula": peak.consensus_formula,
            "ion_formula": peak.consensus_ion_formula,
            "ionization_mechanism_id": peak.ionization_mechanism_id,
            VETOES_KEY: {key: [{"check": "C", "record": "carbon_count"}]},
        }
    }
    return peak


def lines_of(ion):
    """An ion's lines by label: offset from its own line and share."""
    mzs, shares, labels = predicted_envelope(ion, 1e-4, None)
    return {
        str(label): (float(mz) - float(mzs[0]), float(share))
        for mz, share, label in zip(mzs, shares, labels)
    }


def acid(n):
    """A CHO acid's neutral and [M-H]- ion of ``n`` carbons."""
    return f"C{n}H{2 * n - 4}O3", f"C{n}H{2 * n - 5}O3-"


def own_mz(ion):
    return float(predicted_envelope(ion, 1e-4, None)[0][0])


class Spectrum:
    """A sample's peaks, stated one by one, inside a scan of 50 to 900."""

    def __init__(self, span=(50.0, 900.0)):
        self.span = span
        self.peaks = []

    def add(self, peak_id, mz, height, snr=None):
        self.peaks.append(
            (peak_id, mz, height, SNR * height / HEIGHT if snr is None else snr)
        )
        return peak_id

    def series(self, tol_ppm=MATCH_PPM):
        ids, mzs, heights, snrs = zip(*self.peaks)
        return SampleSeries(
            SpectrumLines(ids, mzs, heights, snrs, None, self.span), tol_ppm
        )


def occurrence(peak_id, sample, sample_peak, role=None, owner=None):
    return SimpleNamespace(
        batch_peak_id=peak_id,
        sample_item_id=sample,
        sample_peak_id=sample_peak,
        role=None if role is None else ROLE_CODES[role],
        owner_batch_peak_id=owner,
    )


class Batch:
    """A batch: its batch peaks, and per sample its members and peak list."""

    def __init__(self):
        self.anchors = {}
        self.rows = []
        self.spectra = {}

    def peak(self, peak):
        self.anchors[peak.batch_peak_id] = peak
        return peak

    def member(self, peak_id, sample, mz, height, role=None, owner=None, snr=None):
        spectrum = self.spectra.setdefault(sample, Spectrum())
        sample_peak = spectrum.add(f"{sample}-{peak_id}", mz, height, snr)
        self.rows.append(occurrence(peak_id, sample, sample_peak, role, owner))
        return sample_peak

    def reading(self, peak_id, n, samples, factor=0.92, *, height=HEIGHT, **kw):
        """A CHO acid read in every sample named, its 13C line at ``factor``
        of its share."""
        neutral, ion = acid(n)
        self.peak(anchor(peak_id, neutral, ion, **kw))
        mz = own_mz(ion)
        offset, share = lines_of(ion)["13C"]
        for sample in samples:
            self.member(peak_id, sample, mz, height)
            if factor:
                self.member(
                    f"{peak_id}-13C", sample, mz + offset, height * share * factor
                )
        return mz

    async def run(self, monkeypatch, line_tests=None, windows=None):
        async def occurrences(_batch):
            return list(self.rows)

        async def sample_series(sample):
            spectrum = self.spectra.get(sample)
            if spectrum is None:
                return None
            return spectrum.series((windows or {}).get(sample, MATCH_PPM))

        async def channels_of(_ids):
            return CHANNELS

        monkeypatch.setattr(series_line_facts, "_occurrences", occurrences)
        monkeypatch.setattr(series_line_facts, "_sample_series", sample_series)
        monkeypatch.setattr(series_line_facts, "channels_of", channels_of)
        for row in self.rows:
            self.anchors.setdefault(row.batch_peak_id, anchor(row.batch_peak_id))
        return await batch_series_lines(
            "batch", list(self.anchors.values()), line_tests
        )


def line_entry(record, label="13C"):
    return next(entry for entry in record["lines"] if entry["label"] == label)


SAMPLES = ("s0", "s1", "s2")


def calibrated(batch, count=20, factor=0.92, start=30):
    """``count`` readings whose 13C lines read ``factor`` in every sample, a
    band of the run's from S/N 30."""
    for i in range(count):
        batch.reading(f"cal{i}", start + i, SAMPLES, factor)


# --- What the batch reads ------------------------------------------------------------


def test_a_peak_is_an_artifact_first_then_a_reading_a_reagent_a_line():
    reading = anchor("r", *acid(10))
    plain = anchor("u")
    assert stamp_of("artifact", None, reading, CHANNELS).kind == KIND_ARTIFACT
    assert stamp_of(None, None, anchor("a", role="artifact"), CHANNELS).kind == (
        KIND_ARTIFACT
    )
    # The batch's reading, whatever the member's own run read there.
    stamp = stamp_of("iso_child", "x", reading, CHANNELS)
    assert stamp == Stamp(KIND_READING, "r", (acid(10)[0], "[M-H]-"))
    assert stamp_of("reagent", None, reading, CHANNELS) == stamp
    assert stamp_of("reagent", None, plain, CHANNELS).kind == KIND_REAGENT
    assert stamp_of(None, None, anchor("g", role="reagent"), CHANNELS).kind == (
        KIND_REAGENT
    )
    # A line the batch folded under its parent, or stamped as its line.
    assert stamp_of(None, None, anchor("m", isotopologue_of="p"), CHANNELS) == Stamp(
        KIND_LINE, owner="p"
    )
    stamped = anchor(
        "s", provenance={STAMPED_ISOTOPOLOGUE_OF_KEY: {"batch_peak_id": "q"}}
    )
    assert stamp_of(None, None, stamped, CHANNELS) == Stamp(KIND_LINE, owner="q")
    # Or the member's own run read it as a line of another batch peak's.
    assert stamp_of("iso_child", "o", plain, CHANNELS) == Stamp(KIND_LINE, owner="o")
    assert stamp_of("iso_child", None, plain, CHANNELS) is None
    assert stamp_of("M0", None, plain, CHANNELS) is None


def reading_of(peak_id, n=10, *, mechanism="im-1", refuted=False):
    neutral, ion = acid(n)
    pair = (neutral, CHANNELS[mechanism])
    own = {pair}
    if pair[1] == NITRATE_15N:
        own.add((neutral, NITRATE_14N))
    return Reading(
        peak_id, ion, neutral, pair, (MODE, "orbi"), (), {}, frozenset(own), refuted, n
    )


def test_another_unrefuted_reading_a_reagent_or_another_ions_line_occupies():
    reading = reading_of("r")
    ions = {"r": reading.ion, "twin": reading.ion, "o": "C9H13O3-"}
    other = Stamp(KIND_READING, "o", ("C9H14O3", "[M-H]-"))
    assert occupied(other, reading, set(), ions)
    # A refuted reading occupies nothing.
    assert not occupied(other, reading, {"o"}, ions)
    # The reading's own pair on another batch peak is its own.
    assert not occupied(Stamp(KIND_READING, "d", reading.pair), reading, set(), ions)
    assert occupied(Stamp(KIND_REAGENT), reading, set(), ions)
    assert not occupied(Stamp(KIND_LINE, owner="r"), reading, set(), ions)
    assert not occupied(Stamp(KIND_LINE, owner="twin"), reading, set(), ions)
    assert occupied(Stamp(KIND_LINE, owner="o"), reading, set(), ions)
    assert not occupied(None, reading, set(), ions)


def test_a_labelled_readings_14n_twin_on_its_line_is_its_own():
    labelled = reading_of("r", mechanism="im-ln")
    twin = Stamp(KIND_READING, "t", (labelled.neutral, NITRATE_14N))
    assert not occupied(twin, labelled, set(), {})
    assert occupied(twin, reading_of("r"), set(), {})


def test_a_line_is_the_tallest_peak_no_artifact_holds():
    spectrum = Spectrum()
    spectrum.add("parent", 200.0, HEIGHT)
    spectrum.add("dim", 201.0033, 2e3)
    spectrum.add("line", 201.0034, 1e4)
    spectrum.add("ringing", 201.0035, 9e4)
    stamps = {"ringing": Stamp(KIND_ARTIFACT)}
    found = probe(spectrum.series().spectrum, stamps, 201.0034, 6e-4, bool)
    assert (found.state, found.height) == (FREE, 1e4)
    # Another reading's line there: occupied.
    found = probe(spectrum.series().spectrum, stamps, 201.0034, 6e-4, lambda _s: True)
    assert found.state == OCCUPIED


def test_a_line_only_artifacts_hold_is_shadowed_none_absent_off_the_scan_offscan():
    spectrum = Spectrum(span=(50.0, 202.0))
    spectrum.add("parent", 200.0, HEIGHT)
    spectrum.add("ringing", 201.0034, 9e4)
    held = spectrum.series().spectrum
    stamps = {"ringing": Stamp(KIND_ARTIFACT)}
    assert probe(held, stamps, 201.0034, 6e-4, bool).state == SHADOWED
    assert probe(held, stamps, 200.9, 6e-4, bool).state == ABSENT
    # Within half a dalton of either end of the scan.
    assert probe(held, stamps, 201.6, 6e-4, bool).state == OFFSCAN
    assert probe(held, stamps, 50.3, 6e-4, bool).state == OFFSCAN
    assert probe(held, stamps, 50.6, 6e-4, bool).state == ABSENT


def test_a_reading_is_planned_with_its_lines_its_own_pairs_and_its_vetoes():
    neutral, ion = acid(10)
    plain = anchor("a", neutral, ion)
    labelled = anchor("b", "C10H16O4", "C10H16O4^NO3-", mechanism="im-ln")
    refuted = vetoed(anchor("c", *acid(11)))
    label_vetoed = vetoed(anchor("d", *acid(12)), LABEL_VETO)
    tof = anchor("t", *acid(13), unit="sum_peak_areas")
    others = [
        anchor("u"),
        anchor("r", "C2H4O2", "C2H3O2-", role="reagent"),
        anchor("i", neutral, "[13C]C9H15O3-"),
    ]
    readings, skipped = plan_readings(
        [plain, labelled, refuted, label_vetoed, tof, *others], CHANNELS
    )
    by_id = {r.batch_peak_id: r for r in readings}
    assert set(by_id) == {"a", "b", "c", "d"} and skipped == {"t": WHY_TOF}
    a = by_id["a"]
    assert a.pair == (neutral, "[M-H]-") and a.own == {a.pair} and a.n_c == 10
    assert not a.refuted and by_id["c"].refuted and by_id["d"].refuted
    assert by_id["b"].own == {
        ("C10H16O4", NITRATE_15N),
        ("C10H16O4", NITRATE_14N),
    }
    labels = [line.label for line in a.lines]
    assert "13C" in labels and "18O" in labels
    # Its lines in scope only, each with its main member's share.
    assert "14N" not in [line.label for line in by_id["b"].lines]
    assert a.ratio_main["13C"] == pytest.approx(lines_of(ion)["13C"][1], rel=1e-6)


def test_match_window_reads_the_runs_model_record_or_its_older_snapshot():
    assert (
        match_window({"measurement_model": {"scoring": {"mz_tolerance_ppm": 4.0}}})
        == 4.0
    )
    assert match_window({"pattern_scoring": {"mz_tolerance_ppm": 2.5}}) == 2.5
    assert match_window({"measurement_model": {}}) is None
    assert match_window(None) is None
    assert match_window({"pattern_scoring": {"mz_tolerance_ppm": 0}}) is None


# --- The batch ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_13c_line_read_in_the_runs_own_band_resolves_the_count(monkeypatch):
    # At the band's floor, +-0.08 in log R: one carbon off reads 8/7 or 8/9
    # times the line of eight carbons, outside it.
    batch = Batch()
    calibrated(batch)
    batch.reading("target", 8, SAMPLES, 0.92)

    records, summary = await batch.run(monkeypatch)

    record = records["target"]
    assert record["read"] is True
    assert (record["files"], record["files_read"], record["files_snr"]) == (3, 3, 3)
    entry = line_entry(record)
    assert (entry["pooled"], entry["tested"], entry["found"]) == (3, 3, 3)
    assert entry["r"] == pytest.approx(0.92, rel=1e-3)
    assert entry["in_band"] is True and entry["band"]["source"] == SOURCE_BIN
    assert entry["band"]["bin"] == "30+" and entry["band"]["points"] == 21
    assert record["c13"] == {
        "in_band": True,
        "carbon_count": 8,
        "range": "8",
        "resolved": True,
        "fact": "13C",
    }
    assert record["matched"] == {"neutral": ["C"], "adduct": [], "lines": ["13C"]}
    assert record["refuted"] is False
    # Only the lines a member pooled are listed: the 13C2 line, at a share of
    # 0.003, is predicted under S/N 10 in every member.
    assert "13C2" not in {entry["label"] for entry in record["lines"]}
    assert record["in_scope"] > len(record["lines"])
    # The run's bands: the mode's 13C band from S/N 30, from every reading.
    [mode] = summary["modes"]
    assert (mode["ionization_mode_id"], mode["instrument_type"]) == (MODE, "orbi")
    band = mode["bands"]["13C"]
    assert band["bins"]["30+"]["points"] == 21 and band["bins"]["10-15"] == {
        "points": 0
    }
    assert band["fallback"] == "own_label" and band["all"]["points"] == 21
    assert summary["samples_read"] == 3 and summary["c13_in_band"] == 21
    # Only the target resolves its count: 30 to 49 carbons lie within the
    # band of one another.
    assert summary["c13_resolved"] == 1 and summary["parents_read"] == 63
    assert mode["points"] == 21 and mode["calibration_readings"] == 21
    assert summary["thresholds"]["band_min_n"] == 15


@pytest.mark.asyncio
async def test_every_member_is_a_file_whatever_its_own_run_read(monkeypatch):
    # The target's members in s1 and s2 were read by their runs as nothing
    # and as another reading's line: both are files of the series.
    batch = Batch()
    calibrated(batch)
    neutral, ion = acid(12)
    batch.peak(anchor("target", neutral, ion))
    mz = own_mz(ion)
    offset, share = lines_of(ion)["13C"]
    for sample, role, owner in (
        ("s0", "M0", None),
        ("s1", None, None),
        ("s2", "iso_child", "x"),
    ):
        batch.member("target", sample, mz, HEIGHT, role=role, owner=owner)
        batch.member("target-13C", sample, mz + offset, HEIGHT * share * 0.92)

    records, _summary = await batch.run(monkeypatch)

    assert line_entry(records["target"])["tested"] == 3


@pytest.mark.asyncio
async def test_only_members_at_predicted_s_n_10_are_pooled(monkeypatch):
    # In s1 and s2 the parent stands at S/N 50: its 13C line, 0.13 of it,
    # predicted under 10, is never pooled however low it reads there.
    batch = Batch()
    calibrated(batch)
    neutral, ion = acid(12)
    batch.peak(anchor("target", neutral, ion))
    mz = own_mz(ion)
    offset, share = lines_of(ion)["13C"]
    batch.member("target", "s0", mz, HEIGHT)
    batch.member("target-13C", "s0", mz + offset, HEIGHT * share * 0.92)
    for sample in ("s1", "s2"):
        batch.member("target", sample, mz, HEIGHT / 4, snr=50.0)

    records, _summary = await batch.run(monkeypatch)

    entry = line_entry(records["target"])
    assert (entry["pooled"], entry["tested"]) == (1, 1)
    assert entry["r"] == pytest.approx(0.92, rel=1e-3) and entry["in_band"] is True


@pytest.mark.asyncio
async def test_a_line_another_reading_holds_is_untested_in_that_sample(monkeypatch):
    batch = Batch()
    calibrated(batch)
    mz = batch.reading("target", 12, ("s0", "s1"), 0.92)
    neutral, ion = acid(12)
    offset, share = lines_of(ion)["13C"]
    # In s2 a reagent's peak stands on the target's 13C line.
    batch.member("target", "s2", mz, HEIGHT)
    batch.peak(anchor("reagent", role="reagent"))
    batch.member("reagent", "s2", mz + offset, HEIGHT * share * 3)

    records, _summary = await batch.run(monkeypatch)

    entry = line_entry(records["target"])
    assert (entry["pooled"], entry["tested"]) == (3, 2)
    assert entry["in_band"] is True


@pytest.mark.asyncio
async def test_a_line_its_own_reading_holds_in_one_sample_is_free(monkeypatch):
    # The 13C line's member in s2 is the target's own line, as the batch
    # stamped it: free, read in band.
    batch = Batch()
    calibrated(batch)
    mz = batch.reading("target", 12, ("s0", "s1"), 0.92)
    neutral, ion = acid(12)
    offset, share = lines_of(ion)["13C"]
    batch.member("target", "s2", mz, HEIGHT)
    batch.peak(anchor("line", isotopologue_of="target"))
    batch.member("line", "s2", mz + offset, HEIGHT * share * 0.92)

    records, _summary = await batch.run(monkeypatch)

    assert line_entry(records["target"])["tested"] == 3


@pytest.mark.asyncio
async def test_refuted_readings_never_calibrate_the_band(monkeypatch):
    # Six of the twenty readings carry a batch veto: fourteen points are too
    # few for an own band, and the fixed band judges every line.
    batch = Batch()
    calibrated(batch, count=20)
    for i in range(6):
        vetoed(batch.anchors[f"cal{i}"])

    records, summary = await batch.run(monkeypatch)

    [mode] = summary["modes"]
    assert mode["points"] == 14 and mode["calibration_readings"] == 14
    assert mode["bands"]["13C"]["fallback"] == SOURCE_FIXED
    entry = line_entry(records["cal10"])
    assert entry["band"] == {"source": SOURCE_FIXED, "lo": 0.5, "hi": 2.0}
    # A refuted reading is still read, and says it is refuted.
    assert records["cal0"]["refuted"] is True and records["cal0"]["read"] is True
    # The fixed band never resolves a count.
    assert records["cal10"]["c13"]["resolved"] is False
    assert records["cal10"]["c13"]["fact"] == C13_OPEN


@pytest.mark.asyncio
async def test_the_fixed_band_reads_the_modes_line_efficiency(monkeypatch):
    batch = Batch()
    batch.reading("target", 12, SAMPLES, 0.40)
    tests = {
        "modes": [
            {
                "ionization_mode_id": MODE,
                "efficiency": {"C": {"efficiency": 0.7, "readings": 5}},
            }
        ]
    }

    without, _ = await batch.run(monkeypatch)
    within, summary = await batch.run(monkeypatch, line_tests=tests)

    assert line_entry(without["target"])["in_band"] is False
    assert line_entry(within["target"])["in_band"] is True
    assert line_entry(within["target"])["band"] == {
        "source": SOURCE_FIXED,
        "lo": 0.35,
        "hi": 1.4,
    }
    assert summary["modes"][0]["efficiency"] == {"C": 0.7}


@pytest.mark.asyncio
async def test_each_mode_calibrates_its_own_bands(monkeypatch):
    batch = Batch()
    calibrated(batch)
    batch.reading("other", 12, SAMPLES, 0.92, mode="mode-2")

    records, summary = await batch.run(monkeypatch)

    assert [m["ionization_mode_id"] for m in summary["modes"]] == [MODE, "mode-2"]
    assert line_entry(records["other"])["band"]["source"] == SOURCE_FIXED
    assert line_entry(records["cal0"])["band"]["source"] == SOURCE_BIN


@pytest.mark.asyncio
async def test_a_tof_batch_peak_is_not_read(monkeypatch):
    batch = Batch()
    batch.reading("tof", 12, SAMPLES, 0.92, unit="sum_peak_areas")

    records, summary = await batch.run(monkeypatch)

    assert records["tof"] == {"read": False, "why": WHY_TOF}
    assert summary["readings"] == 0 and summary["peaks_read"] == 0


@pytest.mark.asyncio
async def test_a_batch_peak_whose_samples_cannot_be_read_reads_nothing(monkeypatch):
    batch = Batch()
    batch.reading("target", 12, SAMPLES, 0.92)
    batch.spectra.clear()

    records, summary = await batch.run(monkeypatch)

    assert records["target"] == {"read": False, "why": WHY_NO_FILE, "files": 3}
    assert summary["samples_read"] == 0 and summary["samples"] == 3


@pytest.mark.asyncio
async def test_a_batch_peak_whose_peaks_give_no_s_n_is_not_read(monkeypatch):
    # "none": no member's peak gives an S/N, which leaves C to the 13C gate;
    # "some": one member's does, and is the only file pooled; "faint": every
    # member's does, too low for a line at S/N 10, which reads no line.
    batch = Batch()
    for peak_id, n, snrs in (
        ("none", 12, (math.nan,) * 3),
        ("some", 13, (math.nan, math.nan, None)),
        ("faint", 14, (50.0,) * 3),
    ):
        neutral, ion = acid(n)
        batch.peak(anchor(peak_id, neutral, ion))
        mz = own_mz(ion)
        offset, share = lines_of(ion)["13C"]
        for sample, snr in zip(SAMPLES, snrs):
            batch.member(peak_id, sample, mz, HEIGHT, snr=snr)
            batch.member(f"{peak_id}-13C", sample, mz + offset, HEIGHT * share * 0.92)

    records, summary = await batch.run(monkeypatch)

    assert records["none"] == {
        "read": False,
        "why": WHY_NO_SNR,
        "files": 3,
        "files_read": 3,
    }
    some = records["some"]
    assert some["read"] is True and some["files_snr"] == 1
    assert (line_entry(some)["pooled"], line_entry(some)["tested"]) == (1, 1)
    faint = records["faint"]
    assert faint["read"] is True and faint["files_snr"] == 3
    assert faint["lines"] == [] and faint["c13"] == {
        "in_band": False,
        "carbon_count": 14,
    }
    assert summary["peaks_read"] == 2 and summary["peaks_no_snr"] == 1


@pytest.mark.parametrize(("off_ppm", "found"), [(4.0, 4), (6.0, 3)])
@pytest.mark.asyncio
async def test_a_sample_without_its_match_window_reads_at_the_others_median(
    monkeypatch, off_ppm, found
):
    # The others read at 3, 5 and 8 ppm: s3 reads at 5. Its 13C line 4 ppm off
    # is found there but not at the smallest window, one 6 ppm off would be
    # at the largest but is not at the median.
    batch = Batch()
    batch.reading("target", 12, ("s0", "s1", "s2", "s3"), 0.92)
    spectrum = batch.spectra["s3"]
    for index, (peak_id, mz, height, snr) in enumerate(spectrum.peaks):
        if peak_id.endswith("-13C"):
            spectrum.peaks[index] = (peak_id, mz * (1 + off_ppm * 1e-6), height, snr)
    others = {"s0": 3.0, "s1": 5.0, "s2": 8.0}

    own, _ = await batch.run(monkeypatch, windows={**others, "s3": 3.0})
    median, summary = await batch.run(monkeypatch, windows={**others, "s3": None})

    # At its own window of 3 ppm, s3 misses the line either way.
    assert line_entry(own["target"])["found"] == 3
    assert line_entry(median["target"])["found"] == found
    assert summary["samples_window_by_median"] == 1


@pytest.mark.asyncio
async def test_a_composite_line_gives_its_other_element_and_13c2_waits_for_13c(
    monkeypatch,
):
    # A sulfonate, read at a resolving power that parts its 13C2 and 18O
    # lines, bright enough that they are predicted at S/N 10: its 13C line is
    # missing, its 13C2, 34S and 13C+34S lines in band.
    batch = Batch()
    calibrated(batch)
    neutral, ion = "C12H20O3S", "C12H19O3S-"
    batch.peak(anchor("target", neutral, ion, tol=DEFAULT_DRIFT_MARGIN_PPM + 1.0))
    mz = own_mz(ion)
    found = lines_of(ion)
    for sample in SAMPLES:
        batch.member("target", sample, mz, HEIGHT, snr=5000.0)
        for label in ("13C2", "34S", "13C+34S"):
            offset, share = found[label]
            batch.member(f"target-{label}", sample, mz + offset, HEIGHT * share)

    records, _summary = await batch.run(monkeypatch)

    record = records["target"]
    assert line_entry(record, "13C")["outcome"] == "absent"
    for label in ("13C2", "34S", "13C+34S"):
        assert line_entry(record, label)["in_band"] is True
    # No C without the 13C line: 13C2 gives nothing, the composite its S.
    assert record["matched"] == {
        "neutral": ["S"],
        "adduct": [],
        "lines": ["34S", "13C+34S"],
    }
    assert record["c13"] == {"in_band": False, "carbon_count": 12}


@pytest.mark.asyncio
async def test_the_level_records_the_series_beside_its_level(monkeypatch):
    found = {"a": {"read": True}, "gone": {"read": True}}

    async def series(_batch, _anchors, line_tests):
        assert line_tests == {"modes": []}
        return found, {"peaks": 2}

    monkeypatch.setattr(batch_level, "batch_series_lines", series)
    records = {"a": {"level": "4b"}}

    summary = await batch_level.record_series_lines("b", [], records, {"modes": []})

    assert summary == {"peaks": 2}
    assert records == {
        "a": {"level": "4b", "pair_facts": {SERIES_LINES: {"read": True}}}
    }


# --- The 13C gate, per sample -----------------------------------------------------------


def gate_sample(factors, *, tof=False):
    """One sample: an acid per factor, its 13C line at that factor of its
    share, committed."""
    spectrum = Spectrum()
    rows = []
    for i, factor in enumerate(factors):
        neutral, ion = acid(30 + i)
        mz = own_mz(ion)
        offset, share = lines_of(ion)["13C"]
        peak = spectrum.add(f"own{i}", mz, HEIGHT)
        spectrum.add(f"c13-{i}", mz + offset, HEIGHT * share * factor)
        rows.append(
            {
                "peak_assignment_id": f"row{i}",
                "sample_peak_id": peak,
                "role": "M0",
                "assigned_formula": neutral,
                "ion_formula": ion,
                "ionization_mechanism_id": "im-1",
                "provenance": {PEAK_FACTS: {}},
            }
        )
    # A filler of faint peaks far from every line, which sets the height gate.
    for i in range(300):
        spectrum.add(f"f{i}", 60.0 + 0.37 * i, 100.0 + i, 10.0)
    ids, mzs, heights, snrs = zip(*spectrum.peaks)
    record = record_isotope_lines(
        rows,
        spectrum=SpectrumLines(ids, mzs, heights, snrs, None, spectrum.span),
        heights=heights,
        mz_tolerance_ppm=MATCH_PPM,
        notation_by_id={"im-1": "[M-H]-"},
        sample="s0",
        instrument_type="tof" if tof else "orbi",
    )
    return record, [row["provenance"][PEAK_FACTS][ISOTOPE_LINES] for row in rows]


def test_each_row_records_its_13c_gate_against_the_runs_own_band():
    record, facts = gate_sample([0.92] * 20 + [0.70])
    band = record["c13_band"]
    assert band["calibrated"] is True and band["points"] == 21
    assert math.isclose(band["median"], 0.92, rel_tol=1e-3)
    assert facts[0]["c13_gate"] == {
        "fact": True,
        "source": "own",
        "tested": 1,
        "in_band": 1,
    }
    # 0.70 lies in 0.5 to 2 times its prediction, far below the run's band.
    assert facts[-1]["c13_gate"]["fact"] is False


def test_a_sample_short_of_points_judges_its_13c_gate_against_the_fixed_band():
    record, facts = gate_sample([0.70] * 3)
    assert record["c13_band"] == {"points": 3, "calibrated": False}
    assert all(
        f["c13_gate"]["fact"] and f["c13_gate"]["source"] == "fixed" for f in facts
    )


def test_a_tof_sample_records_no_13c_gate():
    record, facts = gate_sample([0.92] * 3, tof=True)
    assert record["c13_band"] is None
    assert all("c13_gate" not in f for f in facts)
