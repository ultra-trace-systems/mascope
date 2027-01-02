# How it works: the processing pipeline

When you [process a sample file](../guides/import-files.md) into a
[sample](../concepts/index.md#sample-files-vs-samples), Mascope runs it through a
fixed sequence of stages that turn raw spectra into matched targets. This page
is an overview of that pipeline; each stage links to a page with the detail.

The stages are the same for every instrument. What a stage computes differs
between Orbitrap and TOF files, and each stage's page says how. An Ionicon
PTR-TOF file is a TOF file like a Tofwerk one once it is
[read](#reading-an-ionicon-ptr-tof-file).

```mermaid
graph LR
    A["Aggregate<br/>sum the scans"] --> B["Instrument<br/>function"]
    B --> C["Detect<br/>peaks"]
    C --> D["Quality<br/>control"]
    D --> E["Calibrate<br/>the mass axis"]
    E --> F["Match<br/>to targets"]
```

## Sum the scans

Mascope reads the spectra of a vendor file (Orbitrap RAW, Tofwerk H5 or Ionicon
H5) and sums them over all scans into one spectrum. Summing raises the
signal-to-noise ratio for the stages that follow.

### Reading an Ionicon PTR-TOF file

An Ionicon PTR-TOF file is an `.h5` file written by IoniTOF, Ionicon's
acquisition software. Its scans are IoniTOF's cycles. A PTR-TOF file recorded
with Tofwerk's TofDaq is read as a Tofwerk file instead. Mascope tells the two
apart by what is in the file, not by its name.

**Cycles.** Every recorded cycle is read. Cycles an aborted acquisition never
filled are left out. An instrument that switches its reagent ion during a file
has cycles of each reagent, and they are all summed into the one spectrum. The
file's status detail under **Raw files** then names the reagents.

**Units.** IoniTOF stores the ions counted in each time bin over a cycle.
Mascope divides them by the cycle's length, which gives ions per second in each
bin, as for a Tofwerk file. A peak's
[area](peak-detection.md#peak-area-integration) is integrated over the time of
flight in nanoseconds in both, so their areas compare.

**What is taken from the file.** The start time and its offset from UTC, the
width of a time bin, and the mass calibration, which gives the time bin $i$ of
an ion as

$$i = a\sqrt{m/z} + b$$

The polarity is positive, as a PTR instrument measures positive ions. Time bins
below m/z 10 are left out.

**One m/z axis.** IoniTOF can calibrate itself again every few seconds or
minutes, so $a$ and $b$ change during the file, and so does the m/z they give a
time bin. A calibration period is a run of cycles with one $a$ and $b$. Mascope
puts the whole file on the axis of one period, the longest, or the middle one of
several as long. The first period is used only when there is no other, because
its calibration was made before the file began.

The stored calibrations do not say how far the peaks themselves moved, so
Mascope measures that. It follows the tallest peak in each of 32 equal parts of
the axis from the chosen period to every other one, and fits a line to how far
they moved. The counts of a period that moved are shifted back along that line.
A period is left as it is when too few of its peaks agree on a movement.

Two movements are not followed, and each makes a peak of the summed spectrum
slightly wider:

- a slow drift of the peaks within one calibration period;
- a step between two periods of less than half a time bin.

The file's own calibration is where Mascope's begins. The
[calibration](#calibration) stage corrects it on known compounds, as for any
other file.

## Instrument function

From the summed spectrum, Mascope estimates the file's peak shape and its
resolution as a function of m/z. Both are measured on the peaks of the spectrum
itself rather than assumed. See [Instrument functions](instrument-functions.md).

## Peak detection

Peak detection turns the spectrum into a peak list: the m/z, height, area and
signal-to-noise ratio of each ion signal. See [Peak detection](peak-detection.md).

## Quality control

Peaks that do not stand clear of the noise are flagged as weak, and artifacts
beside a strong Orbitrap peak are flagged as satellites. Flagged peaks are left
out of the peak list, of calibration and of matching. See
[Quality control filtering](peak-detection.md#quality-control-filtering).

## Calibration

Calibration corrects the m/z axis of the file, using the peaks of known
compounds such as reagent ions. See [Calibration](calibration.md).

## Matching

Matching looks for the compounds of your target collections in the calibrated
peak list. Each target ion's predicted isotope lines are paired with peaks and
scored by m/z error and isotope abundance error. See [Matching](matching.md).

## Peak assignment

Peak assignment starts from the peaks instead of the targets: every detected
peak is given its most likely composition, from the target library first and
then from an untargeted composition search, each with a fit score, a chemical
plausibility and a confidence tier. It is off by default; see
[Peak assignment](peak-assignment.md).
