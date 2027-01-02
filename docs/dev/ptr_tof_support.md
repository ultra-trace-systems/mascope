# Ionicon PTR-TOF support

- **Status:** building
- **As of:** 2027-01-02
- **Tracked in:** [Ionicon PTR-TOF support](https://linear.app/ultra-trace/project/ionicon-ptr-tof-support-dc94c3388a32)
  (Linear, MAS-1595 to MAS-1616 and MAS-1618, filed 2026-12-09, and MAS-1894: milestones 0 to 5 follow
  section 6; the untouched IoniTOF files are MAS-1596, the decision on concentrations MAS-1613)
- **What:** Reading Ionicon PTR-TOF data: IoniTOF's HDF5 layouts, ingest as a TOF with its own file format, PTR calibrants, H3O+ and SRI chemistry, and concentrations.

*The plan to read, ingest, calibrate and assign data from Ionicon's proton-transfer-reaction
time-of-flight instruments, a third vendor beside TOFWERK and Thermo. A PTR-TOF is a TOF: its
m/z axis, peak shape and units are the ones Mascope already handles. What is new is the file,
written by Ionicon's acquisition software IoniTOF in a layout of its own, and the chemistry:
H3O+ proton transfer, the SRI reagents, and the concentrations PTR users read their results
in. Section 2 records the format as it was found on 2026-12-09, and the third layout found on
2027-01-01; section 4 the decisions taken
that day; section 6 the milestones.*

## 1. Why

Ionicon PTR-TOF instruments are, with TOFWERK's, the most widely used online mass
spectrometers for volatile organic compounds. Their users want the same things from Mascope as
CIMS users do (peaks, formulas, time series across a campaign), plus concentrations.

**Goal:** an Ionicon `.h5` file, uploaded by hand or by the File Agent, is recognised, read,
calibrated and assigned the way a TOFWERK file is. Its chemistry is H3O+ (or the SRI reagents
NO+, O2+, NH4+), its drift-tube conditions are on record, and, once MAS-1613 decides the
method, it gets concentrations.

## 2. The IoniTOF file format, as found

### 2.1 Sources

* Ionicon's own Python package, PyTRMS (github.com/ionicon-analytik/PyTRMS, version 1.0.1,
  GPL-2.0). Its `pytrms/readers/ionitof_reader.py` is the best public description of the
  layout. It is a reference only: nothing of it is copied into Mascope (section 4.4).
* Three files read with h5py on 2026-12-09:
  * **File A:** a 2022 acquisition from an older-generation PTR-TOF, from PyTRMS's examples.
    It has 129 cycles of 154,914 bins.
  * **File A′:** the same acquisition after Ionicon's PTR-MS Viewer.
  * **File B:** `test3_7.h5` from Zenodo record 13869976 (Durif et al. 2025, CC-BY-4.0), a
    current-generation instrument. It has 481 cycles of 580,001 bins. Its authors opened it
    read-write with their own Julia package (AGPL-3.0), so it is not a pristine acquisition.
    Their published code reads `SPECdata/Intensities`, writes nothing outside `PROCESSED/`
    (plus a `MassSpec` group of its own), and deletes nothing outside `PROCESSED/TraceData`.
    Its spectra are therefore as IoniTOF wrote them: non-negative, non-integer counts, as file
    A's are. File A records its dead-time correction (`PoissonEnabled`, section 2.4); file B
    carries no such attribute, so what made its counts non-integer is not on record.
* Thirteen files of Bioconductor's ptairData package (version 1.22.0, GPL-3), read with h5py on
  2027-01-01 (MAS-1894). They come from an Ionicon PTR-TOF and are in TofDaq's layout, not
  IoniTOF's (section 2.6). None is as it was acquired:
  * **Exhaled air:** six files of February 2019. The package's authors cut the m/z axis to
    20.4-21.6 and 50-150.
  * **Mycobacteria headspace:** six files of July 2019, cut to 20.4-21.6 and 56.4-90.6.
  * **Simulated breath:** one file. Its authors put simulated spectra into a file acquired in
    November 2019, and the rest of that file is still there.

  The twelve measured files have lost every HDF5 attribute. Only the simulated file has kept
  them, so what this note says of this layout's attributes rests on that one file.
* ptairMS (version 1.22.0, GPL-3), the Bioconductor package that reads them. It reads two
  layouts: this one, and IoniTOF's acquisition layout, which its change log of 2022 calls the
  new version of Ionicon's HDF5 file, from a PTR-TOF 10k. Like PyTRMS it is a reference only.
* The "sniff" reader the plan first pointed to is gone: the page returns 404, no archive holds
  it and its repository was removed. The `sniff` package on PyPI is unrelated.

### 2.2 Root attributes

Scalars are stored as one-element arrays, and strings as fixed-length bytes in latin-1.

| Attribute | Example | Meaning |
|---|---|---|
| `InstrumentType` | `IoniTof` | Present in A, A′ and B; the cheapest content check |
| `InstSubType`, `InstSerial#` | absent in A, B | Read by PyTRMS when present; a model name may be here |
| `Timebin width (ps)` | 109.74 (A), 100 (B) | TDC bin width |
| `Pulsing Period (ns)` | 20,000 (A), 80,000 (B) | Extraction period. It holds the start delay as well as the axis, so the number of bins comes from the shape of `SPECdata/Intensities` |
| `Start Delay (ns)` | 22,000 (B) | The part of the period before the first bin: 22,000 ns and 580,001 bins of 0.1 ns make file B's 80,000 ns. Whether file A has it is not on record |
| `Single Spec Duration (ms)` | 1000 | One cycle |
| `PoissonDeadTime (ns)`, `PoissonEnabled` | 12, True (A) | Whether dead-time correction was applied at acquisition, and its dead time |
| `UTC_Offset` | 7200 | Seconds; local time = UTC + offset |
| `FileCreatedTime_UTC` | 3.73 × 10⁹ (A), absent in B | LabVIEW seconds (section 2.4) |
| `IC_StartTime` | 3.75 × 10⁹ (B) | LabVIEW seconds; the third column of file B's `Times` counts from it. It is hours before the first cycle, so it is not the file's start |
| `CPS` | 1 (B) | Not known (section 7) |
| `AutoCalEnabled`, `AutoCalPeriod (s)` | True, 60 (A) | Re-calibration during acquisition (section 2.7) |
| `FileBaseName` | `<year>_<month>_<day>\Data_<hour>_...` (A) | How IoniTOF names and folders files |
| `CountDevice` | a TDC model (A) | Counting electronics |

### 2.3 Groups and datasets

| Path | Shape, type | Content |
|---|---|---|
| `SPECdata/Intensities` | cycles × bins, float32, gzip, one chunk per cycle | The spectra, in counts per cycle |
| `SPECdata/Times` | cycles × 4 (A) or × 3 (B), float64 | A: relative cycle, absolute cycle, LabVIEW seconds, relative seconds. B: absolute cycle (21,690 in its first row), LabVIEW seconds, seconds since `IC_StartTime` |
| `SPECdata/AverageSpec` | bins (A) | Mean spectrum |
| `CALdata/Mapping` | 3 × 2 (A) | Calibration points: m/z, bin |
| `CALdata/Spectrum` | cycles × 2 (A) | Calibration `(a, b)` per cycle (section 2.5). B keeps its own in `AddTraces/Misc` |
| `AddTraces/<group>/Data`, `/Info` | cycles × n float32; 2 × n strings | Per-cycle instrument values; `Info` rows are names and units, as `_Set`/`_Act` pairs. A: `PTR-Reaction`, `PTR-Instrument`, `PTR-Misc`, `DataCollection`, `Sequencer`, `TOFSupply`. B: `PTR-Instrument`, and `Misc`, which holds IoniTOF's own calibration per cycle among its 56 traces (section 2.5) |
| `CalcTraces/Data`, `/Info` | cycles × n (A) | IoniTOF's calculated traces (primary-ion totals, PerMaSCal ratios), with their formulas in `Info` |
| `TRACEdata/TraceRaw`, `TraceCorrected`, `TraceConcentration`, `TraceInfo` | cycles × peaks (A) | IoniTOF's own peak traces; `TraceInfo` rows: index, label, centre, low, high, multiplier, k-rate, transmission |
| `PTR-PrimaryIons/Descriptions`, `/Masses_Factors` | 10; 10 × 2 × 10 (A) | Primary ions by index: name, then m/z and multiplier rows (H3O+ at 21.0221 × 500, i.e. measured on H3¹⁸O+) |
| `PTR-Transmission/Descriptions`, `/Masses_Factors`, `/Voltages` | (A) | Transmission curves: m/z and relative transmission rows |
| `PROCESSED/...` | (A′, B) | Written by the PTR-MS Viewer: `AverageSpectrum` (with a `MassAxis`), `MassCalibration` (`ParametersData` cycles × 2, `SettingsData` points), `PrimaryIonSettings`, `Transmission`, `TraceData` (peak table, raw, corrected and concentration traces), `Poisson` |
| `Detection Settings`, `GPS/...` | (A) | Counting-device settings; empty GPS datasets |

Ionicon's peak tables (`.ionipt`) are JSON lists of peaks with name, centre, borders, k-rate,
multiplier and resolution.

### 2.4 Units and conventions

* **Intensities** are TDC counts per cycle (≈ counts per second at 1 s cycles). They are
  dead-time corrected at acquisition when `PoissonEnabled` is set. That is a flag per file, so
  the reader records it (MAS-1601) rather than assume it. There is no single-ion signal to
  divide by. Mascope's TOF signal is ions per second per time bin (the TOFWERK reader converts
  TofDaq's mV to that), so the reader divides each row by the cycle length. Spectra are sparse:
  3% (B) to 11% (A) of bins are non-zero.
* **Cycle length:** one for the file. It is `Single Spec Duration (ms)` when any two cycles in
  a row are spaced by that length in `SPECdata/Times`, within 5%, or when the mean spacing is. A
  cycle is never longer than its spacing, so the longer ones are pauses. Late timestamps and a
  coarse clock even out in the mean. When neither agrees, the length is the median spacing.
  Spacings are counted per row, so a row that was never written makes no cycle longer. A file of
  two cycles with a pause between them reads the pause as the length: nothing in it tells them
  apart.
* **Times:** LabVIEW seconds count from 1904-01-01 UTC, 2,082,844,800 s before the Unix epoch.
  The root `UTC_Offset` gives local time. A file's start is its first cycle's time in
  `SPECdata/Times`, in both layouts. No root attribute gives it in both. When the clock was set
  back during the acquisition, the reader moves the later times on, so that they rise with the
  rows, and logs it.
* **Cycles never written:** a row with no time, and the rows at the end whose spectrum is all
  zero. The reader leaves them out and says how many there were.
* **AddTraces** values are float32 per cycle; units sit in the second `Info` row, sometimes
  padded with spaces (`sccm   `). Names can be padded too: in file B an actual value with a unit
  has a trailing space (`p-Drift_Act `). Names differ between generations (section 2.6).

### 2.5 Mass calibration

IoniTOF calibrates each cycle as `bin = a·√m + b`, with the bin index counted from zero. That
is TofDaq's mass calibration mode 0, `i = p1·√m + p2`, which Mascope already fits and applies
(`libraries/tofwerk/src/mascope_tofwerk/calibration.py`, `mz_calibrate` and `tof_to_mass`):
`p1 = a`, `p2 = b`.

Check on file A's first cycle: a = 6786.033, b = −25,766.73 puts m/z 21.0221 at bin 5,346.1,
and `CALdata/Mapping` lists 5,346.07. File A calibrates on H3¹⁸O+ (21.022), C6H5I+ (203.943)
and C6H4I2·H+ (330.848), the last two from Ionicon's PerMaSCal standard.

A file can hold more than one calibration. The reader takes the first of these that has a pair,
and returns which it was:

1. `CALdata/Spectrum`: a pair per cycle (the acquisition layout).
2. `CALdata/Mapping`, when `Spectrum` is empty: one pair for the file, fitted to the calibration
   points by least squares on `bin = a·√m + b`.
3. `AddTraces/Misc`: a pair per cycle, in the traces
   `Misc.DataCollection.ACQ_SRV_MassCal_a_Act` and `Misc.DataCollection.ACQ_SRV_MassCal_b_Act`
   (the reduced layout).
4. `PROCESSED/MassCalibration/ParametersData`: a later recalibration.

The acquisition's own comes first because an untouched file has nothing else. `PROCESSED` exists
only once a tool has been over the file, so a reader that leaned on it would read file B and fail
on a file straight from the instrument. File B's recalibration is its authors', on NH3+ (17.026),
C2H4O2·H+ (61.028) and C11H18·H+ (151.148). How accurate the chosen calibration is matters less:
milestone 3 refits the axis.

A cycle whose pair was never written goes by the last one before it. The pair for the whole file
is that of its reference period (section 2.7).

### 2.6 Two IoniTOF layouts, and TofDaq's

| | Acquisition layout (A) | Reduced layout (B) |
|---|---|---|
| `SPECdata/Times` | 4 columns | 3 columns |
| Calibration | `CALdata/Spectrum` per cycle, `CALdata/Mapping` | `AddTraces/Misc` per cycle; file B also has its authors' recalibration, `PROCESSED/MassCalibration` |
| Drift conditions | `AddTraces/PTR-Reaction`: `Udrift_Act`, `p-Drift_Act`, `T-Drift_Act`, `E/N_Act`, `PrimIon_Act`, `TransSet_Act` | no `PTR-Reaction`; `p-Drift_Act`, `T-Drift_Act` and `FUS_*` voltages in `PTR-Instrument`; no E/N, no primary-ion index |
| Primary ions, transmission | `PTR-PrimaryIons`, `PTR-Transmission` | only under `PROCESSED/` (H3O+, O2+, NH4+, NO+ listed) |
| IoniTOF traces | `TRACEdata`, `CalcTraces` | none |

Whether B's layout is what current IoniTOF writes is unknown until MAS-1596 brings untouched
files. The authors' published code does not remove groups (section 2.1), so the missing ones
were most likely never written, but a step not in the record could have removed them. The
reader (`libraries/ionicon/src/mascope_ionicon/ionitof.py`) therefore tells the layouts apart, by
the columns of `SPECdata/Times`, and has one accessor per layout. It refuses a layout it does not
know and says what the file holds. MAS-1618 checks it on untouched files.

**The third layout is TofDaq's, with Ionicon's PTR groups beside the spectra.** All thirteen
ptairData files have it (section 2.1). Ionicon's PTR-Manager acquired them through TOFWERK's
TofDaq: the simulated file names PTR-Manager 3.0.1, TofDaq 1.99 and a Cronologic Ndigo5G
digitiser. No file gives the instrument's model.

| | TofDaq layout with PTR groups (ptairData) |
|---|---|
| Spectra | `FullSpectra/TofData`, writes × 10 × 1 × bins: float32 and 199,488 bins in the simulated file; float64, 46,974 to 46,976 (exhaled air) and 18,909 (mycobacteria) bins in the cut ones. TofDaq's unit, mV |
| m/z axis | `FullSpectra/MassAxis`, one value per bin |
| Times | `TimingData/BufTimes`, writes × 10, float64, seconds from the start, 1 s apart; the unwritten tail of an aborted run is zero |
| Start | `AcquisitionLog/Log` (local time, text); the `AcquisitionTimeZero` attribute of `TimingData` (UTC) |
| Calibration | `FullSpectra/MassCalibration`, writes × 2, and mode 0 in the group's attributes, on m/z 21.022 and 203.943. The same `(a, b)` on every write of each file |
| Drift conditions | `AddTraces/PTR-Reaction` and `/PTR-Instrument`, as `TwData` (writes × 10 × n) and `TwInfo` (n). A name carries its unit: `Udrift[V]`, `p-Drift[mbar]`, `T-Drift[°C]`, `E/N[Td]`, `PrimIonIndex[Idx]` |
| Primary ions, transmission | `PTR-PrimaryIonSettings` and `PTR-Transmission`, as `Data` and `Info` |
| Ionicon's traces | `PTR-Concentration` (ppb), `PTR-Peaktable`; TofDaq's own are in `PeakData` |
| Root attributes | `IonMode`, `IC_SoftwareVersion`, `IC_StartTime`, `DAQ Hardware`, `TofDAQ Version`; no `InstrumentType` |
| Absent | `SPECdata`, `CALdata`, `TRACEdata`, `CalcTraces`, `PTR-PrimaryIons`, `PROCESSED` |

Mascope's TOFWERK reader was run on all thirteen (MAS-1894):

* **The simulated file, with its attributes, reads.** `get_polarity_options` gives `+`,
  `get_scan_timestamps` 199 scans, and `compute_sum_signal` and `get_tic_per_scan` both answer.
  So does every property `H5Processor` takes from the file itself. The TIC's size means
  nothing there: `get_tic_per_scan` scales by `FullSpectra/SumSpectrum`, which does not match
  the simulated spectra.
* **The twelve without attributes do not.** `get_scan_timestamps` reads 40 to 54 scans, and
  `get_polarity_options` returns nothing. `compute_sum_signal` and `get_tic_per_scan` raise a
  KeyError on `Single Ion Signal`, the first attribute they need to turn mV into ions. With the
  simulated file's attributes put on a copy of one of them, all four read. So it is the missing
  attributes that stop the reader, not the layout.
* **The start comes from `AcquisitionTimeZero`.** It agrees with the log. `IC_StartTimeUTC` is
  an hour behind it, as if the UTC offset had been taken off twice.

What it means for the two checks and the converter:

* **`is_ionitof` is false** for these files: `FullSpectra` is there, and neither
  `SPECdata/Intensities` nor an IoniTOF `InstrumentType` is.
* **`is_ptr` looks for a group named `PTR-*` under `AddTraces`.** Files A and B and all thirteen
  ptairData files have `AddTraces/PTR-Instrument`. File B has no `PTR-Reaction`, and the
  primary-ion tables change name between layouts, so neither can be the test. Root attributes
  cannot either, since a file can lose them.
* **The converter reads them as TofDaq files.** `TofDaqPtrProcessor`, a subclass of `H5Processor`,
  reads their spectra, times, calibration and polarity as they are, and converts them as any TofDaq
  file (MAS-1603). Only the vendor (MAS-1604) and the PTR metadata (MAS-1963) differ. A file
  without its attributes is refused, as a TOFWERK file without them is, with a message that names
  each one that is missing.

ptairMS also shows two things of IoniTOF's acquisition layout that file A does not. It handles
an empty `CALdata/Spectrum` by solving `(a, b)` from the first two points of `CALdata/Mapping`
(Mascope's reader fits all of them, section 2.5; no file at hand has an empty one), and it looks
for the drift conditions in `PTR-Instrument` too, under names such as
`Udrift[Act]` and `Temp: T-Drift[Act]`.

### 2.7 The m/z axis moves within a file

With auto-calibration on, `(a, b)` changes during the file. Measured as the shift of a fixed
bin's m/z under each cycle's calibration against the file's mean calibration:

| File | Distinct `(a, b)` | m/z 21 | m/z 59 | m/z 137 | m/z 300 |
|---|---|---|---|---|---|
| A (3 periods of 60 s) | 3 of 129 | −241 to +221 ppm | −174 to +159 | −139 to +127 | −118 to +107 |
| B, IoniTOF's own (a step about every 6 s, set to 5 s) | 81 of 481 | −5 to +3 ppm (sd 1.5) | −4 to +5 (sd 2.1) | −6 to +11 (sd 3.2) | −8 to +14 (sd 4.0) |
| B, the `PROCESSED` recalibration (every cycle) | 478 of 481 | ±23 ppm (sd 7.8) | ±8 (sd 2.9) | ±23 (sd 6.9) | ±33 (sd 9.7) |

The reader takes IoniTOF's own (section 2.5), which was measured on 2027-01-01. File B's
recalibration puts a bin, on average over the cycles, +13 ppm from it at m/z 21, −49 at 59, −81 at
137 and −101 at 300.

Mascope sums cycles into one spectrum and integrates peaks per cycle on one axis per file,
which holds for TofDaq files. Here every cycle has to be put on one axis first. The obvious way
is by the calibrations the file stores, and it is the wrong one: **the peaks do not move as the
calibrations say.** A calibration period is a run of cycles with one `(a, b)`. Measured on
2027-01-02 (MAS-1600), on the raw bins:

**File A**, each period against the second one. The peaks are known to 0.2 bins or better.

| Ion | Cycles 1-61: peak moved | `(a, b)` says | Cycles 123-129: peak moved | `(a, b)` says |
|---|---|---|---|---|
| H3¹⁸O+, 21.022 | −0.8 bins | +7.2 | +0.4 | +0.7 |
| 29.997 | −0.7 | +7.6 | +0.4 | +0.7 |
| 69.070 | −0.4 | +9.0 | −0.4 | +0.7 |
| C6H5I+, 203.943 | −0.6 | +11.8 | +0.1 | +0.6 |
| C6H4I2·H+, 330.848 | −0.5 | +13.6 | −0.1 | +0.5 |

The peaks drift slowly, by 1.5 bins at m/z 21 over the 129 cycles, and make no step where the
calibration does. The first period's pair is the one that is off, by 8 bins at m/z 21. It was in
force when the file began, so it was fitted to earlier spectra.

**File B**, each of its 481 cycles against both calibrations it holds. *Miss* is the standard
deviation of the distance between the peak and where the calibration puts it, and *offset* its
mean.

| Ion | Peak scatter (from counting) | IoniTOF's: miss, offset | `PROCESSED`: miss, offset |
|---|---|---|---|
| 21.022 (1 bin = 20 ppm) | 0.16 bins (0.09) | 0.17, +1.6 | 0.42, +2.2 |
| 59.049 (1 bin = 12 ppm) | 0.14 (0.06) | 0.20, +2.0 | 0.26, −2.2 |
| 137.133 (1 bin = 8 ppm) | 0.99 (0.77) | 1.03, +10.0 | 1.34, −0.6 |

Neither calibration comes closer to the peak than a constant does, so neither would sharpen a
sum. The recalibration of every cycle mostly follows noise. IoniTOF's steps are small enough to do
no harm, and there is nothing for them to correct: the peaks stay within a tenth of their width.

**So the cycles are aligned on their peaks** (`libraries/ionicon/src/mascope_ionicon/align.py`),
for both generations:

1. **Reference.** The file's axis is that of one period, with the pair IoniTOF gave it: the
   longest period, and of several as long the middle one. The first period is passed over when
   there is another, for what file A shows. A period is used rather than the median `(a, b)`
   because there have to be spectra to compare with, and because the medians of `a` and of `b`
   need not be a pair that any cycle had.
2. **Movement.** The tallest peak in each of 32 equal parts of the axis is looked for in the
   summed spectrum of every other period (up to ten cycles of each). A line in the bin is fitted
   to how far they moved. Two calibrations of the form `a·√m + b` differ by such a line
   and no more. The stored pairs only say how far to look.
3. **Resampling.** The counts of a period that moved are shared out over the reference's bins by
   overlap, so none is made or lost. Those that land before the first bin the reader keeps
   (m/z 10) or past the last bin are left out, as the reader leaves out the raw ones there.
4. **When nothing is done.** A file with one calibration is not measured. A period that moved by
   less than half a bin stays as it is, since sharing a bin's counts over two would widen its
   peaks more than the movement does. So does one whose ions do not agree on a movement, and the
   log says so when any of them did move.

**The ions have to confirm the movement among themselves**, as one of them can be followed wrongly:
where the larger of two isobars changes between periods, the other one is found. A line takes at
least four ions that agree on it within three errors, and more than half of those followed. The
ions that do not agree take no part in it. With two or three ions the period can only move as a
whole, and all of them have to agree. A single ion moves nothing. So a file of few ions whose peaks
stretch is left as it is. Both real files have 14 ions or more to follow, and each of their periods
is clear. In a simulation where m/z 69.034 and 69.070 change places and nothing moved, one to four
followed ions leave the period where it is. A robust fit to all of them put m/z 300 up to 166 bins
off.

The width of a peak in the sum, as a Gaussian's FWHM in bins with the standard error of the fit:

| File | Ion | Raw bins summed | Aligned on the stored `(a, b)` | Aligned on the peaks |
|---|---|---|---|---|
| A | 29.997 | 13.1 ± 0.7 | 19.1 ± 1.0 | 13.3 ± 0.7 |
| A | 59.049 | 11.8 ± 0.1 | 17.2 ± 0.5 | 11.9 ± 0.1 |
| A | 203.943 | 22.9 ± 0.3 | 28.9 ± 0.3 | 22.9 ± 0.3 |
| A | 330.848 | 28.5 ± 0.3 | 34.7 ± 0.2 | 28.5 ± 0.3 |
| B | 21.022 | 7.9 ± 0.2 | 8.0 ± 0.2 | 7.9 ± 0.2 |
| B | 59.049 | 14.4 ± 0.4 | 14.4 ± 0.4 | 14.4 ± 0.4 |
| B | 137.133 | 21.7 ± 0.8 | 21.7 ± 0.8 | 21.7 ± 0.8 |
| Fixture (5 cycles of B) | 21.022 | 7.7 ± 0.2 | 7.7 ± 0.2 | 7.7 ± 0.2 |
| Fixture | 59.049 | 14.4 ± 0.5 | 14.4 ± 0.5 | 14.4 ± 0.5 |
| Fixture | 137.133 | 22.2 ± 1.8 | 22.2 ± 1.8 | 22.2 ± 1.8 |

Aligned on the stored pairs, file A would lose a third of its resolution at m/z 30 and 59. On
these two files the raw bins alone would do as well as the peaks: two of file A's three periods are
moved and 5 of file B's 81, all by about a bin or less. The alignment is there for a
file whose peaks do step, which so far only the synthetic ones do. It is also what keeps such a
file from being read on trust in its calibrations. Movement inside a period is not followed.

### 2.8 Sizes

File A is 7.5 MB on disk, 80 MB of float32 spectra. File B is 65 MB on disk, 1.1 GB of spectra.
The Zenodo record's largest files are 1.1 GB on disk. Rows are separate gzip chunks, so the
reader streams cycle by cycle. On the agent host, otherwise idle, summing file B takes 1.6 s, and
3.2 s the first time, when its cycles' movement is measured (section 2.7). It takes some 60 MB of
memory. A five-cycle copy of file B compresses to about 530 kB
(gzip 9 with shuffle), which is the fixture (MAS-1598).

## 3. How Mascope reads TOF data today

* **One extension, two readers.** The converter
  (`server/backend/src/mascope_backend/file_converter/service.py`) watches `*.h5` for
  `H5Converter` (`h5_converter.py` beside it) and `*.raw` for `RawProcessor`. `H5Converter` looks
  into each file and converts it with `IoniconProcessor`
  (`libraries/ionicon/src/mascope_ionicon/processor.py`) when `is_ionitof` says so, with
  `TofDaqPtrProcessor` beside it when only `is_ptr` does (MAS-1604), else with
  `H5Processor` (`libraries/tofwerk/src/mascope_tofwerk/processor.py`). What they share is in
  `TofProcessor`, beside the last (MAS-1603).
* **The class is a two-valued string.** `instrument_type` is `tof` or `orbi`, from
  `INSTRUMENT_TYPE_BY_EXTENSION` (`libraries/file/src/mascope_file/name.py`), and code branches
  on it in about 60 places:
  * peak detection (`TofPeakDetector`);
  * instrument functions (`resolution_function_of` reads the class from the number of
    coefficients);
  * calibration handlers;
  * match parameters;
  * isotope lines (the classic match reads stored lines merged for TOF at
    `STORED_TOF_RESOLVING_POWER = 1e4`; the peak assignment predicts them at the file's own
    R(m/z));
  * intensity type (areas in ions for TOF);
  * the assignment engine's class-keyed tolerances;
  * the frontend.
* **Reading dispatches on a sample-file type.** `get_sample_file_type` returns `tof_h5`,
  `tof_zarr`, `orbi_raw` or `orbi_zarr`, and `libraries/signal/src/mascope_signal/compute.py`
  matches on it to call `mascope_tofwerk` or `mascope_thermo` (`get_sum_signal`, `load_signal`,
  `get_tic_per_scan`, `get_scan_timestamps`, `load_peak_timeseries`, `get_polarity_options`,
  `get_metadata`). Two other places match on it:
  * the peak detector's factory in `libraries/signal/src/mascope_signal/peak.py`, which raises
    for a type it does not know;
  * the TOF calibration's acquisition-axis bookkeeping (`acquisition_axis.py`,
    `tof_calibration_transfer.py`), which reads TofDaq's `FullSpectra/MassAxis` for a `tof_h5`
    file to count how many raw bins the stored axis starts after.
* **TOF units.** The TOFWERK reader returns ions per second per time bin.
  `SampleFileProps.sample_interval` is in nanoseconds, and a TOF peak's area is the sum of its
  bins times `sample_interval` (`mascope_signal.fitting.calculate_peak_area`).
* **The vendor is a prop each processor sets** (MAS-1604), and `record_instrument_seen` in
  `server/backend/src/mascope_backend/api/new/instruments/registry.py` writes it to the
  instrument's row, which keeps the first one it is given. It used to follow from the class, so
  an instrument of Ionicon's whose TofDaq files were registered then stays TOFWERK's.
* **The model is `InstSubType`** where an IoniTOF file has it and it names one (MAS-1604). Files
  A and B have none, so what it holds is to be checked on untouched files (MAS-1618).
* **The exports state a PTR ion source** (`MS:1003248`) for an Ionicon file whose
  `acquisition_params` were read and list at most one reagent, H3O+ or one without a name
  (`ionized_by_ptr` in `registry.py`): PSI-MS defines the term as proton transfer from H3O+. Any
  other keeps chemical ionization, which is true of them all. So does a TofDaq-written PTR file,
  whose `acquisition_params` are empty until MAS-1963 reads its reagent.
* **Few PTR concepts.** The H3O+ mode and its reagent profile, `PTR_H3O`, are built
  (MAS-1607, `libraries/tools/src/mascope_tools/composition/ptr.py`; the element grid and its
  works in [chemistry_profiles.md](chemistry_profiles.md), section 6). No SRI mode is. Nothing
  reads drift-tube conditions, transmission or primary-ion normalisation, and TOF
  intensities are "ions".
* **No TOF data in the goldens.** No real TOF file is committed (the TOFWERK tests write
  synthetic TofDaq files with h5py), and the demo bundle and the golden reproducibility check
  are Orbitrap only.

## 4. Decisions, 2026-12-09

### 4.1 A PTR-TOF is class `tof`, with a file format of its own

The class stands for the analyser's physics, and a PTR-TOF's is a TOF's. These all apply:

* √m calibration (section 2.5);
* the TOF peak shape and `R = m/(a·m+b)` resolution model;
* areas in ions;
* the TOF isotope and tolerance settings.

A new `ptr` class would touch every one of the ~60 branches, the `String(8)` columns, the
migrations and the frontend, for no physical difference.

The difference is the file. A `source_format` prop (`tofwerk_h5`, `ionicon_h5`, `thermo_raw`)
is set by the processor that converted the file, and `get_sample_file_type` returns
`ionicon_h5` for it. Reading dispatches on that, so the places that change are the ones that
match on the sample-file type: `compute.py`, the peak detector's factory and the calibration's
raw-axis readers (section 3; MAS-1602, MAS-1603).

`source_format` says which reader converted the file, and nothing more. The vendor is a prop
of its own, set from the file's content (MAS-1604). A PTR file written through TOFWERK's TofDaq
(section 2.6) is read by the TOFWERK reader and still comes from Ionicon.

Settings that turn out to need PTR-specific values (resolution, tolerances) are tuned with
evidence in milestones 3 and 4, not by a new class. The class-keyed tables have no PTR key,
so such a value is keyed on the chemistry profile (`PTR_H3O` and the SRI profiles) or derived
from the file's fitted R(m/z). The fitted R suits instruments from R 1,000 to above 10,000
better than any constant (MAS-1609, MAS-1614).

### 4.2 Concentrations are in scope, behind a decision

Concentrations are what PTR users expect, and Mascope has no such concept. They are milestone
5, gated on MAS-1613, which settles:

* the output: ncps, ppbv or both;
* the k-rates;
* the reaction time and the drift length the file does not carry;
* the transmission;
* the primary ion;
* where the numbers live;
* sensitivities measured with gas standards, which most groups quantify their target
  compounds from, and which wins where both they and the kinetic estimate exist;
* background: which zero-air or instrument-background measurements are subtracted, and when.

### 4.3 Test data

Decided on 2026-12-09, after the first plan: development runs on real data already in hand, and
untouched files from current IoniTOF wait only where nothing else will do. The reader takes the
raw scans, as the TOFWERK path does: spectra, per-cycle calibration, times and root attributes.
Both layouts carry all four.

* **Development corpus:** the Zenodo record's 54 measurement files (current generation,
  CC-BY-4.0, about 13 GB compressed) and file A (older generation; PyTRMS is GPL-2.0, so the
  file stays on the LAN agent host and is never committed). MAS-1606 runs it through the app,
  and milestone 3 and MAS-1614 measure on it.
* **Untouched files from current IoniTOF** (MAS-1596, an owner's action) are kept on the LAN
  agent host and never committed. They are for what the corpus cannot show:
  * whether today's IoniTOF writes a layout the reader knows: MAS-1618 checks it before the
    docs name the IoniTOF versions Mascope reads;
  * a reagent switch: neither file in the corpus has one (MAS-1612);
  * IoniTOF's own concentration traces beside the drift conditions: file A has 129 cycles of
    them and the Zenodo files none (MAS-1615, MAS-1616).
* **Committed fixture:** a five-cycle copy of Zenodo file B (CC-BY-4.0, attributed in a README
  beside it), whitelisted as the Thermo test files are (MAS-1598).
* **Synthetic files:** a writer produces both layouts on demand, with calibration steps and
  reagent switches (MAS-1597).

### 4.4 Clean room

PyTRMS is GPL-2.0, the Zenodo authors' Julia package AGPL-3.0, and ptairMS and ptairData GPL-3.
None may be a dependency (the licence gate in `tooling/check-licenses.py` would refuse them), no
code is copied from any of them, and no ptairData file is committed. The reader is written on
h5py from the format as section 2 records it.

## 5. PTR chemistry in brief

* **H3O+ mode.** Analytes with a proton affinity above water's take a proton: [M+H]+. Common
  side channels:
  * water loss [M+H−H2O]+ (alcohols, aldehydes);
  * water adducts [M+H+H2O]+ (low E/N, humid air);
  * class-specific fragments (monoterpenes to C6H9+, 81.070).
* **The reagent's own ions:** H3O+ 19.018, measured on H3¹⁸O+ 21.022 because 19 saturates;
  (H2O)H3O+ 37.028; (H2O)2H3O+ 55.039; and the impurities O2+ 31.989 and NO+ 29.997.
* **SRI** switches the primary ion:
  * NO+: charge transfer [M]+·, hydride abstraction [M−H]+, adduct [M+NO]+;
  * O2+: charge transfer, often with fragmentation;
  * NH4+: [M+NH4]+, and [M+H]+ for stronger bases.
* **Drift-tube conditions.** E/N (Td), set by drift voltage, pressure and temperature, decides
  how much clustering and fragmentation occurs. That is why the conditions belong on record
  with every file.
* **Concentrations.** In the simple kinetic approach, [R] = [RH+] / ([H3O+] · k · t), with
  transmission-corrected ion signals, a rate constant k (default 2.0 × 10⁻⁹ cm³ s⁻¹) and the
  reaction time t in the drift tube.

## 6. Milestones

The Linear project's milestones, with their issues:

* **0 · Ground truth: the format and test files.**
  * MAS-1595: this note.
  * MAS-1596: untouched IoniTOF files (Needs input).
  * MAS-1597: the `mascope_ionicon` library and a synthetic IoniTOF writer.
  * MAS-1598: the trimmed CC-BY fixture.
  * MAS-1894: the layout of the public ptairData files.
* **1 · Read an IoniTOF file.**
  * MAS-1599: the reader functions across layouts.
  * MAS-1600: every cycle on a common m/z axis.
  * MAS-1601: drift-tube conditions, reagent ion and instrument tables.
* **2 · Ingest end to end.**
  * MAS-1602: the `ionicon_h5` file format through to where data is read.
  * MAS-1603: content dispatch and `IoniconProcessor`.
  * MAS-1604: Ionicon as vendor, model from the file.
  * MAS-1605: upload dialog, File Agent and operator docs.
  * MAS-1606: end-to-end on a test instance with the development corpus.
  * MAS-1618: the reader checked on untouched files from current IoniTOF.
* **3 · Calibration and peaks.**
  * MAS-1608: PTR calibrant sets.
  * MAS-1610: the calibration audit on Ionicon files.
  * MAS-1609: instrument functions and peak detection across PTR-TOF resolutions.
* **4 · PTR chemistry.**
  * MAS-1607: H3O+ mode and reagent profile.
  * MAS-1611: the SRI reagents.
  * MAS-1612: chemistry bound from the file's reagent, cut into chemistry epochs at switches.
  * MAS-1614: assignment measured on PTR files.
* **5 · Concentrations.**
  * MAS-1613: the decision on method and inputs.
  * MAS-1615: ncps.
  * MAS-1616: ppbv.

Order: 0 → 1 → 2 → 3 and 4 → 5.

* Development and measurement run on the development corpus (section 4.3), so MAS-1606,
  milestone 3 and MAS-1614 wait for no new files. MAS-1609 waits only for ingest (MAS-1603).
  MAS-1614 runs `PTR_H3O` chosen explicitly until the file's own binding is in (MAS-1612).
* MAS-1596 blocks only what the corpus cannot show: the check on untouched files (MAS-1618),
  the cut at a reagent switch (MAS-1612) and the concentrations (MAS-1615, MAS-1616).
* MAS-1612, and MAS-1615 after it, are also blocked by MAS-1617 in the project "Automatic
  ingest: routing and splitting". That issue cuts a stream into the chemistry epochs a file
  declares, which nothing does yet.
* The chemistry code (MAS-1607, MAS-1611) can start as soon as this note is in.

Out of scope here, possible follow-ups:

* controlling instruments through Ionicon's web API;
* importing `.ionipt` peak tables as target lists;
* reading IoniTOF's own `TRACEdata` or `PROCESSED/` traces as results rather than as a
  cross-check;
* adding a PTR file to the demo bundle and the golden reproducibility check.

## 7. Open questions and risks

* **More layouts.** Two of IoniTOF's have been seen, and one of them was opened read-write by a
  third-party tool. MAS-1618 checks the reader on untouched files from MAS-1596; a layout it
  does not know is one more accessor (MAS-1599).
* **PTR files written through TofDaq exist.** All thirteen files of the public ptairData package
  have TofDaq's spectra and Ionicon's PTR groups (section 2.6, MAS-1894). The TOFWERK reader reads
  one that has kept its attributes, and `TofDaqPtrProcessor` converts it. It records it as
  Ionicon's (MAS-1604) and leaves its PTR metadata in the file, for MAS-1963. Two things are not
  known. No untouched file has been seen, so the reading of real spectra in ions is unchecked. And
  the file that kept its settings has TofDaq recalibrating every 60 writes, which none of these
  short files reaches: a longer one may carry an axis that moves within the file (section 2.7),
  which the processor does not follow.
* **Counts per cycle or per second.** Section 2.4 takes the intensities as counts per cycle, and
  the reader divides them by the cycle length. Files A and B have 1 s cycles, where the two are
  the same number, so neither shows it, and what file B's `CPS` attribute (1) means is not known.
  A file with another cycle length would show it (MAS-1618).
* **Files open during acquisition.** IoniTOF keeps a file open while acquiring. An upload
  reaches the converter's folder whole, by a rename. A file written there directly is held until
  its size is stable across a poll (3 s by default). In files A and B each cycle is a chunk of its
  own, 40 kB or more, and the chunks lie in the file in the order of the cycles. So the file grew
  about once a cycle, and the check holds it while cycles are shorter than the poll. HDF5 refuses
  to open a file that another process has open for writing, unless it is asked to take no lock. The
  content check asks for that, so such a file is still told as IoniTOF's (MAS-1603). The File
  Agent uploads a file once it can be renamed and has been left alone for `timeout` seconds
  (MAS-1605). Windows refuses the rename while another program holds the file open, unless that
  program shares it for deleting. How IoniTOF opens its files has not been seen; HDF5's own way
  does not share that. For a file that is shared so, the time of its last write holds the upload,
  as long as a cycle is shorter than `timeout` (3 s by default). To check on a real instrument:
  MAS-1618.
* **Size.** A 1.1 GB file must stream. A file that was recalibrated is read once more to measure
  how its cycles moved (section 2.7), up to ten cycles of each period. `TofPeakDetector` has not met 580k-bin spectra (MAS-1609).
* **Resolution.** PTR-TOFs run from about R 1,000 to above 10,000. The peak assignment
  already predicts isotope lines at the file's own R(m/z). The classic match's stored TOF lines
  (`STORED_TOF_RESOLVING_POWER = 1e4`) and the class-keyed tolerances were set on TOFWERK CIMS
  data (MAS-1609, MAS-1614).
* **Reagent index.** The reduced layout has no primary-ion index per cycle; binding falls back
  to detection there (MAS-1612).
* **SRI files before the epoch cut.** In `ingest_routing_and_splitting.md` a reagent switch is
  a chemistry epoch (§6.5), which makes a stream of its own. Nothing cuts one yet (MAS-1617).
  Until something does, an SRI file is converted whole: its reagent segments are recorded, and
  its processing detail says that its spectrum pools more than one reagent (MAS-1603).
* **TOFWERK regressions.** Milestones 3 and 4 may change code every TOF file goes through: the
  instrument-function fit, `TofPeakDetector`, the tolerances and the charge-transfer gate. No
  golden holds TOF data, and the TOFWERK tests write synthetic files. Each such change is
  measured before and after on real TOFWERK files on the LAN agent host (MAS-1609, MAS-1611,
  MAS-1614).
* **Drift length.** It is not in the file, so ppbv needs a per-instrument setting (MAS-1613).

## 8. References

Format and software:

* Ionicon Analytik, PyTRMS: Python bundle for proton-transfer reaction mass-spectrometry,
  version 1.0.1, GPL-2.0. https://github.com/ionicon-analytik/PyTRMS
* Durif, O. et al. (2025). Emissions of Volatile Organic Compounds from Brake Wear and Their
  Role in Ultrafine Particle Nucleation: Data set. Zenodo, CC-BY-4.0.
  https://doi.org/10.5281/zenodo.13869976
* Roquencourt, C. ptairData: PTR-TOF-MS volatolomics raw datasets from exhaled air and cell
  culture headspace, version 1.22.0, GPL-3. Bioconductor.
  https://doi.org/10.18129/B9.bioc.ptairData
* ptairMS: pre-processing of PTR-TOF-MS data, version 1.22.0, GPL-3. Bioconductor.
  https://doi.org/10.18129/B9.bioc.ptairMS
* PSI-MS controlled vocabulary: MS:1003452 Ionicon Analytik instrument model, MS:1003550
  PTR-TOF 8000, MS:1003248 proton transfer reaction.

PTR-MS. These are to be checked against the source before a user page mirrors them:

* Lindinger, W., Hansel, A., Jordan, A. (1998). On-line monitoring of volatile organic
  compounds at pptv levels by means of proton-transfer-reaction mass spectrometry (PTR-MS).
  Int. J. Mass Spectrom. Ion Processes 173, 191–241.
* de Gouw, J., Warneke, C. (2007). Measurements of volatile organic compounds in the earth's
  atmosphere using proton-transfer-reaction mass spectrometry. Mass Spectrom. Rev. 26, 223–257.
* Jordan, A. et al. (2009). A high resolution and high sensitivity proton-transfer-reaction
  time-of-flight mass spectrometer (PTR-TOF-MS). Int. J. Mass Spectrom. 286, 122–128.
* Graus, M., Müller, M., Hansel, A. (2010). High resolution PTR-TOF: quantification and
  formula confirmation of VOC in real time. J. Am. Soc. Mass Spectrom. 21, 1037–1044.
* Cappellin, L. et al. (2012). On quantitative determination of volatile organic compound
  concentrations using proton transfer reaction time-of-flight mass spectrometry. Environ. Sci.
  Technol. 46, 2283–2290.
* Müller, M. et al. (2013). A new software tool for the analysis of high resolution PTR-TOF
  mass spectra. Chemom. Intell. Lab. Syst. 127, 158–165.
* Holzinger, R. (2015). PTRwid: a new widget tool for processing PTR-TOF-MS data. Atmos. Meas.
  Tech. 8, 3903–3922.
* Yuan, B. et al. (2017). Proton-transfer-reaction mass spectrometry: applications in
  atmospheric sciences. Chem. Rev. 117, 13187–13229.
* Holzinger, R. et al. (2019). Validity and limitations of simple reaction kinetics to
  calculate concentrations of organic compounds from ion counts in PTR-MS. Atmos. Meas. Tech.
  12, 6193–6208.
