# How it works: the processing pipeline

When you [process a sample file](../guides/import-files.md) into a
[sample](../concepts/index.md#sample-files-vs-samples), Mascope runs it through a
fixed sequence of stages that turn raw spectra into matched targets. This page
is an overview of that pipeline; each stage links to a page with the detail.

The stages are the same for every instrument. What a stage computes differs
between Orbitrap and Tofwerk TOF files, and each stage's page says how.

```mermaid
graph LR
    A["Aggregate<br/>sum the scans"] --> B["Instrument<br/>function"]
    B --> C["Detect<br/>peaks"]
    C --> D["Quality<br/>control"]
    D --> E["Calibrate<br/>the mass axis"]
    E --> F["Match<br/>to targets"]
```

## Sum the scans

Mascope reads the spectra of a vendor file (Orbitrap RAW or Tofwerk H5) and sums
them over all scans into one spectrum. Summing raises the signal-to-noise ratio
for the stages that follow.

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
