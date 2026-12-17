# Instrument Functions

The methodology for [calculating instrument-specific peak shapes and resolution functions](https://github.com/ultra-trace-systems/mascope/blob/master/libraries/signal/src/mascope_signal/instrument_func/fit.py) is based on the approach proposed by [DeCarlo et al, 2016](https://pubs.acs.org/doi/10.1021/ac061249n), which emphasizes estimating these parameters directly from experimental data.
The implementation utilizes iterative optimization and statistical weighting to characterize the mass spectrometer's performance across the mass-to-charge ($m/z$) range.

## Peak Shape Estimation

The peak shape calculation is a unified process that extracts a representative morphology from the raw spectrum.
The algorithm identifies potential candidates for shape estimation using local maxima detection. Found peaks are filtered based on a distance $\text{dmz}=0.5$ and a quantile-based height threshold of $95\%$ to isolate high-quality signals.
Each selected peak is fitted using a skewed Gaussian profile.
For each modeled peak with R-squared above $95\%$, the algorithm calculates the Center of Mass (COM) and the Full Width at Half Maximum (FWHM).
The standard deviation of the Gaussian distribution is computed for each peak as $\sigma = \frac{\text{FWHM}}{2 \cdot \sqrt{2 \cdot \log{2}}}$. The final peak shape is computed as the median peak shape from a 2D array of individual peaks, alligned by COM and normalized by $\sigma$.
This approach mitigates the influence of outliers or artifacts in individual peak measurements.

For TOF spectra, the algorithm includes a detection step to determine if the spectrum should be treated as "ambient" based on a peaks' signal-to-noise ratio threshold of $100$.
The ambient spectra are processed with a more lenient R-squared threshold of $85\%$ to accommodate the increased noise and variability typically observed in such measurements.

## Resolution Function Estimation

The resolution function $R$ characterizes how the resolving power of the mass spectrometer varies with $m/z$.

In mass spectrometry, $R$ and $\text{FWHM}$ are fundamentally linked by $m/z$:

$$R = \frac{m/z}{\text{FWHM}}$$

Thus, the resolution function can be derived from the observed $\text{FWHM}$ values across the $m/z$ range.

### Orbitrap Resolution Function
In Orbitrap mass analyzers, the resolution $R$ is modeled as being inversely proportional to the square root of the $m/z$ ([Perry et al, 2008](https://doi.org/10.1002/mas.20186)):

$$R(m/z) = \frac{a}{\sqrt{m/z}}$$

where $a$ is a coefficient determined during the fitting process.

The algorithm employs a statistical anomalous data filtering mechanism based on the distribution of residuals to refine $R$.
The algorithm first generates a preliminary fit of the observed $\text{FWHM}$ values against their corresponding $m/z$ values.
For each data point, a residual is calculated as the numerical difference between the observed $\text{FWHM}$ and the value predicted by the initial fit.
The standard deviation (SD) of the entire set of residuals is calculated to establish a measure of the global fit error.
Data points are identified as outliers if their individual residuals deviate from the mean by more than one SD.

### TOF Resolution Function
TOF spectra are typically more noisy and have more interfering peaks, which makes the estimation of $R$ more challenging.

The $R$ for TOF instruments is modeled using a rational polynomial function ([Junninen, 2013](https://helda.helsinki.fi/server/api/core/bitstreams/6b7681ca-5529-4c82-bc86-de670fbaf77f/content)):

$$R(m/z) = \frac{m/z}{a \cdot m/z + b}$$

To relate $\text{FWHM}$ to $m/z$, the algorithm performs a weighted linear fit using iterative Huber weighting.
This method minimizes the influence of outliers by adjusting weights $w$ based on residuals.
Residuals are scaled by a factor derived from the median absolute deviation:

$$s = 1.4826 \cdot \text{median}(|\text{residuals} - \text{median}(\text{residuals})|)$$

Weights are assigned such that $w = 1$ for small residuals and $w = 1/|\text{residuals}|$ for residuals exceeding a defined threshold.

To prevent the model from entering a premature plateau, the dynamic range - calculated as the difference between the maximum and minimum values of the rational polynomial divided by their mean - is checked against a target threshold of $0.05$.
If the range is too low, the intercept coefficient $b$ is scaled upward to increase curvature.

Coefficients $a$ and $b$ are strictly enforced to be positive ($> 10^{-12}$).
Additionally, the intercept $b$ is adjusted to ensure it contributes to the early curvature of the function based on the median $m/z$ of the observed peaks.
In cases where fewer than $5$ peaks are available, the algorithm falls back to an approximation where the plateau $a$ is derived from the median resolution of the available data points.

## A TOF File That Borrows Its Instrument Function

A TOF file in an ambient or a zero-air mode rarely holds enough clean, strong peaks for these fits.
Two things go wrong then.
The fit fails, and the file used to be stored as a blank.
Or, at the ambient R-squared threshold of $85\%$, a one-sample noise spike passes as a peak: the file gets a width narrower than any ion's, and the detector lists noise.

A TOF's peak width does not change within minutes, and the files of its modes with calibrants carry a good fit.
So a TOF file may take the peak shape and resolution function of a neighbour, its *lender*:

- the nearest file of the same instrument and polarity, measured between the two files' centres in time,
- within 30 minutes of it,
- with a sample in an ionization mode that has a calibration collection,
- and with an instrument function fitted on its own spectrum. A borrowed function is never lent on.

The lender's m/z calibration does not matter. As a file is uploaded, only the files before it can lend.

The file's own function is fitted first, as always. Then:

```mermaid
flowchart TD
  A[TOF file uploaded] --> B{Lender within 30 min?}
  B -- no --> C[Own fit, as before; blank test applies]
  B -- yes --> D{Own fit succeeded?}
  D -- no --> E[Lender's function]
  D -- yes --> F{"Width off by more than 1.3 times at 60, 200 or 400 Th?"}
  F -- yes --> E
  F -- no --> G[Own function]
  E --> H[Detect peaks]
  G --> H
  H --> I{Any peak found?}
  I -- no --> J[Stored as a blank]
  I -- yes --> K[Stored with its peaks]
```

The width is compared at 60, 200 and 400 Th, where $\text{FWHM} = m/z \,/\, R(m/z)$, as the larger of the two widths over the smaller.
Between two neighbouring files of modes with calibrants, the widths differ by more than 1.3 times in 0.3 % of one instrument's files and in none of four other TOFs' files, so files of those modes keep their own function.

A borrowed function is stored as the file's own instrument function: a copy, so deleting the lender leaves the file's peaks and width as they are.
Its record says where it came from: the lender's file, the time between the two files, and why the file's own fit was not used (it failed, or how many times its width was off).

Files stored before files could borrow are brought to the same state by an operator, one instrument at a time (*Detecting a TOF instrument's ambient files again* in the [maintenance guide](https://github.com/ultra-trace-systems/mascope/blob/master/docs/maintaining.md#detecting-a-tof-instruments-ambient-files-again)).
For a stored file the lender may lie before or after it.
A stored blank with a lender takes the lender's function, and its peaks are detected.
A stored file whose width is more than 1.3 times off is detected again with the lender's.
Their batches are then rematched.

## Blank Measurements

A file stored as a *blank* has no peak list and no instrument function: every view reads it as a file with no peaks.

- A TOF file with no lender within 30 minutes is a blank when its summed spectrum's tallest peak stands less than 10 times above the noise, or when too few clean peaks are found to fit its instrument function.
- An Orbitrap file, which never borrows, is a blank only when too few clean peaks are found to fit its instrument function.
- A TOF file with a lender is a blank only when the peak detector finds no peak at all with the function chosen for it. There is no limit on the number of peaks: the zero-air files of a TOF hold 8 to 30 strong peaks and the poorest ambient files 7 to 14, so no count tells them apart.

So a zero-air file that used to be stored as a blank now lists a few peaks instead of none.
