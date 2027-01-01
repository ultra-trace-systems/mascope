# Instrument functions

An instrument function describes how the instrument draws a peak in a file: the peak shape, and the resolution as a function of mass-to-charge ratio ($m/z$).
Mascope [estimates both from the file's own summed spectrum](https://github.com/ultra-trace-systems/mascope/blob/master/libraries/signal/src/mascope_signal/instrument_func/fit.py) rather than assuming them, the approach proposed by [DeCarlo et al., 2006](https://pubs.acs.org/doi/10.1021/ac061249n).
A raw Orbitrap file whose scans stored centroids only has no profile to fit: its peak shape is a fixed Gaussian, and its resolution function is read from the resolutions the instrument reported with the scans' centroids.

## Peak shape estimation

The peak shape is the median shape of the strongest clean peaks of the summed spectrum.

1. The local maxima of the spectrum that lie at least $\text{dmz}$ apart are found, and the 50 highest are taken. $\text{dmz}$ is $0.5\text{ Th}$ for a TOF file and $0.01\text{ Th}$ for an Orbitrap file.
2. Each is fitted in a window of $\pm\text{dmz}$ around it: a TOF peak with a skewed Gaussian on a smooth baseline, an Orbitrap peak with a symmetric Gaussian.
3. A peak is kept when its fit reaches an R-squared of $95\%$. For each kept peak, the Center of Mass (COM) and the Full Width at Half Maximum (FWHM) are calculated, and the standard deviation of the Gaussian distribution as $\sigma = \frac{\text{FWHM}}{2 \cdot \sqrt{2 \cdot \log{2}}}$.
4. The kept peaks are aligned by COM and normalized by $\sigma$, and the peak shape is their median. The median limits the influence of an outlier or an artifact in any one peak.

A TOF spectrum whose tallest peak stands less than $100$ times above the noise is treated as *ambient*.
Its peaks are kept at an R-squared of $85\%$ instead, because the peaks of such a spectrum are noisier.
This signal-to-noise ratio is the height of the tallest local maximum of the summed spectrum over a noise level: $5 \times 1.4826$ times the scaled median absolute deviation ($1.4826 \times \text{MAD}$) of the heights of all its local maxima.

## Resolution function estimation

The resolution function $R$ characterizes how the resolving power of the mass spectrometer varies with $m/z$.
Resolution and peak width are linked by $m/z$:

$$R = \frac{m/z}{\text{FWHM}}$$

So $R$ is fitted to the $\text{FWHM}$ values of the peaks kept for the peak shape, across the $m/z$ range.

### Orbitrap resolution function
In Orbitrap mass analyzers, the resolution $R$ is modeled as being inversely proportional to the square root of the $m/z$ ([Perry et al, 2008](https://doi.org/10.1002/mas.20186)):

$$R(m/z) = \frac{a}{\sqrt{m/z}}$$

where $a$ is a coefficient determined during the fitting process.

Outliers are removed before the fit.
A second-order polynomial is fitted to the observed $\text{FWHM}$ values against their $m/z$ values, and a peak is an outlier when its residual from that fit is more than one standard deviation of all the residuals.

### TOF resolution function
TOF spectra are typically more noisy and have more interfering peaks, which makes the estimation of $R$ more challenging.

The $R$ for TOF instruments is modeled using a rational polynomial function ([Junninen, 2013](https://helda.helsinki.fi/server/api/core/bitstreams/6b7681ca-5529-4c82-bc86-de670fbaf77f/content)):

$$R(m/z) = \frac{m/z}{a \cdot m/z + b}$$

Peaks whose $\ln(\text{FWHM})$ lies 4 median absolute deviations or more from the median are left out.
In this model the $\text{FWHM}$ is a line in $m/z$, $\text{FWHM} = a \cdot m/z + b$, and that line is fitted first, by weighted least squares with iterative Huber weighting.
This method minimizes the influence of outliers by adjusting weights $w$ based on residuals.
Residuals are scaled by a factor derived from the median absolute deviation:

$$s = 1.4826 \cdot \text{median}(|\text{residuals} - \text{median}(\text{residuals})|)$$

The weight is $w = 1$ for a residual up to $1.345\,s$ and $w = 1.345\,s/|\text{residual}|$ beyond it.
The two coefficients are then refined by a non-linear least-squares fit of $R(m/z)$ to the resolutions of the peaks.

A fit that is nearly flat over the peaks is given more curvature.
The dynamic range of $R$, the difference between its maximum and minimum values over the peaks divided by their mean, is checked against a target of $0.05$.
Below it, the intercept coefficient $b$ is scaled upward, by at most 10 times.

Both coefficients are kept positive ($> 10^{-12}$), and $b$ is kept at least $0.05 \cdot a$ times the median $m/z$ of the peaks, so that the curve still bends at low $m/z$.
With fewer than $5$ peaks no curve is fitted: the plateau is taken from the median resolution of the peaks, $a = 1/\text{median}(R)$, with $b = 0.1 \cdot a \cdot \min(m/z)$.

## A TOF file that borrows its instrument function

A TOF file in an ambient or a zero-air mode rarely holds enough clean, strong peaks for these fits.
Either the fit fails, or, at the ambient R-squared threshold of $85\%$, a one-sample noise spike passes as a peak: the file gets a width narrower than any ion's, and peak detection lists noise.

A TOF's peak width does not change within minutes, and the files of its modes with calibrants carry a good fit.
So a TOF file may take the peak shape and resolution function of a neighbour, its *lender*:

- the nearest file of the same instrument and polarity, measured between the two files' centres in time,
- within 30 minutes of it,
- with a sample in an ionization mode that has a calibration collection,
- and with an instrument function fitted on its own spectrum. A borrowed function is never lent on.

The lender's m/z calibration does not matter. As a file is uploaded, only the files before it can lend.

The file's own function is fitted first. Then:

```mermaid
flowchart TD
  A[TOF file uploaded] --> B{Lender within 30 min?}
  B -- no --> C[Own fit; blank test applies]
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
Measured over the files of five TOF instruments, two neighbouring files of modes with calibrants differ by more than 1.3 times in at most 0.3 % of an instrument's files, so files of those modes keep their own function.

A borrowed function is copied to the file, so deleting the lender leaves the file's peaks and width as they are.

A file gets its lender when it is processed.
An older file that is still stored as a blank, or whose width was fitted to noise, can be detected again with a lender: ask your administrator (*Detecting a TOF instrument's ambient files again* in the [maintenance guide](https://github.com/ultra-trace-systems/mascope/blob/master/docs/maintaining.md#detecting-a-tof-instruments-ambient-files-again)).

## Blank measurements

A file stored as a *blank* has no peak list and no instrument function: every view shows it as a file with no peaks.

- A TOF file with no lender within 30 minutes is a blank when its summed spectrum's tallest peak stands less than 10 times above the noise, by the signal-to-noise ratio of the ambient test above, or when fewer than three clean peaks are found to fit its instrument function.
- An Orbitrap file, which never borrows, is a blank only when fewer than three clean peaks are found to fit its instrument function.
- A TOF file with a lender is a blank only when peak detection finds no peak at all with the function chosen for it. There is no limit on the number of peaks: a zero-air file and a poor ambient file hold about as many strong peaks, so no count tells them apart.

So a zero-air file with a lender lists its few peaks instead of none.
