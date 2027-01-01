# Target isotope matching

--8<-- "_help/matching.md"

This page describes how [a match is computed](https://github.com/ultra-trace-systems/mascope/blob/master/libraries/match/src/mascope_match/compute/isotopes.py).
Matching works on a fixed set of target compounds, their ionization mechanisms and their predicted isotope patterns: it answers whether those compounds appear in the sample.
The other question, which composition each detected peak has, is the subject of [peak assignment](peak-assignment.md), which uses a different score, the fit score ([below](#a-note-on-scoring-the-fit-score)).

## Target lines and sample peaks
What is predicted for a target ion, and what is measured on a peak, both depend on the instrument type.

### Isotope lines by instrument resolution
An ion's isotope lines are predicted for the resolving power of the instrument, because lines that an Orbitrap separates merge into one peak on a TOF.

On an Orbitrap, a target ion has its complete isotopic fine structure.

On a TOF, the fine-structure lines are grouped at a resolving power of 10,000, so that one line is what one TOF peak holds:

- Starting from the most abundant isotope not yet grouped, every isotope within half the peak width (FWHM, m/z / 10,000) either side of it joins one line.
  Starting from the most abundant isotope keeps a cluster whole: the 15N line of a nitrogen-containing ion sits about 6 mDa under its 13C line, so a window started there could leave the 17O and 2H lines just above the 13C line behind as a line of their own.
- Lines under 1 % of the most abundant line that sit less than one FWHM from one another and together reach 1 % are one line.
- A line under 1 % of the most abundant line that sits less than one FWHM from a line over 1 % is added to that line.
  Below about m/z 126 the 15N line is more than half a FWHM from the 13C line, so this is what puts it in the M+1 line.
- A line under 1 % with no such neighbour stays a line of its own.

The abundance of a grouped line is the sum of its isotopes' abundances, and its m/z is their abundance-weighted mean.
If the TOF lines of an older target ion do not follow these rules, ask your administrator to rebuild them; the [maintenance guide](https://github.com/ultra-trace-systems/mascope/blob/master/docs/maintaining.md) has the command.

By default a match uses the lines with a relative abundance of at least $10^{-5}$ on an Orbitrap and $10^{-4}$ on a TOF (**Min. isotope abundance [%]** in **Match parameters**).

[Peak assignment](peak-assignment.md) does not use these TOF lines: it groups each ion's complete fine structure by the same rules at the file's own resolving power.

### Instrument-specific intensity quantification
The intensity of a peak in a match is its **height** on an Orbitrap file and its **area** on a TOF file.
An Orbitrap peak is a centroid, and its height is a reliable measure of ion abundance.
TOF peaks are resolved through multi-peak fitting, and the area of a fitted peak is less sensitive to peak shape variations and baseline uncertainties than its height.

#### What an isotope ratio is read over

An isotope line is judged by its intensity relative to the ion's most abundant line, and the two instrument types measure that ratio differently.

**On an Orbitrap file the ratio is taken over the scans that hold both lines.**
An Orbitrap scan keeps a centroid only where it clears that scan's noise floor, so a dim isotope line is kept in some scans and lost in others, while the ion's most abundant line is in every one.
A peak's stored intensity is its sum over the scans divided by all of them, so a line kept in half the scans is stored at half its mean.
A ratio of the two stored intensities would then come out low by the share of scans the line missed.
Measured on 13C lines at an expected signal-to-noise of 10 to 50, lines missing a fifth to a half of the scans came out at 0.72 of their predicted share, and lines missing more at 0.44: both outside the default isotope ratio tolerance of 20 %.

Mascope therefore sums the line and the most abundant line over the scans where **both** are present and divides the two sums.
The most abundant line has to be present too: where it is absent, the compound is absent, and the isotope line was not lost to the noise.
The number of scans the ratio was taken over is shown in the **scans** column of the **Match** tab's isotope table.
Beside it, the **measured** column puts the ratio in the units of the theoretical **r.a.**: the line's ratio to the most abundant line, times that line's r.a.
A line that never shares a scan with the most abundant line has a ratio of zero over zero scans.
Reading isotope ratios scan by scan over the scans that carry the rare isotopologue is how Orbitrap isotope-ratio work avoids this bias (Eiler et al., 2017).

The scans that keep a line are the ones where the noise lifted it, so this ratio errs high where the mean over every scan errs low.
The overshoot is about a quarter at a per-scan signal-to-noise of 3 when half the scans keep the line, and a few percent when nine in ten do.
Those figures hold for a file with many scans.
The overshoot grows when a file has few scans: there, 13C lines missing a fifth to a half of the scans have read about 1.5 times their predicted share, and lines missing more about 4.5 times.
The isotope ratio tolerance is symmetric, so an overshoot costs a line as much as an undershoot of the same size.

**On a TOF file the ratio is the mean over every scan.**
A TOF file's peaks are detected on the summed spectrum, and no scan drops a peak on its own, so there is nothing to correct.
The **scans** column stays empty for a TOF file, and for an Orbitrap match that was stored without the count.

### Mass window
The peaks considered for a target line are those within 0.5 Da of its theoretical mass-to-charge ($m/z$) value, of the sample's polarity where one is set.
A peak's intensity is the mean of its time series over the sample, and only peaks with a positive mean are kept.
On an Orbitrap file each matched line's ratio to the most abundant line is then taken from the time series themselves, over the scans the two share ([above](#what-an-isotope-ratio-is-read-over)).

## Pairing isotope lines with peaks
Each isotope line of a target ion is paired with at most one peak.

### Candidate order
For each target isotope, the candidates are the peaks within the 0.5 Da window, sorted by absolute mass difference from the target and then by ascending $m/z$.
The isotopes of an ion take their peaks in order of decreasing theoretical relative abundance, the smaller $m/z$ first among equals.

### Rules within an ion

- Two isotopes of the same ion never share a peak. When they compete for one, the isotope with the higher theoretical relative abundance takes it.
- The matched peaks of an ion lie in the same $m/z$ order as its isotopes. A peak is skipped if taking it would invert that order.
- Different target ions may match the same peak.

An isotope with no peak that satisfies these rules is unmatched.

## Match scores

Scores are [computed from the bottom up](https://github.com/ultra-trace-systems/mascope/blob/master/server/backend/src/mascope_backend/api/controllers/match/lib/match_aggregate.py): each isotope is scored first, and the scores of the ion, the compound, the collection and the sample follow from it.
Every score lies between 0 and 1.
A score of at least 0.7 is a *possible* match and one of at least 0.8 a *probable* match by default (**Match score thresholds** in **Match parameters**).

### Target isotope match score
An unmatched isotope scores 0.
A paired isotope is scored by its mass error and its relative abundance error:

$$\text{matchScore}_{\text{isotope}} = (1 - \min(1, \text{|abundanceError|})) \times \max\left(0, 1 - \frac{|\text{mzError}_{\text{ppm}}|}{100}\right)$$

The abundance error compares the isotope's measured intensity with its theoretical abundance, both relative to the most abundant line of the ion:

$$ \text{abundanceError} = \frac{\text{relativeIntensity}_{\text{measured}}}{\text{relativeAbundance}_{\text{theoretical}}} - 1.0 $$

For the most abundant line itself, this error is 0 by definition.

The mass error in parts per million is:

$$\text{mzError}_{\text{ppm}} = \frac{m/z_{\text{measured}} - m/z_{\text{theoretical}}}{m/z_{\text{theoretical}}} \times 10^6$$

A mass error of $\ge 100\text{ ppm}$ makes the mass term 0, and so the score.
Below that, the score rises linearly as the mass error falls, up to the maximum its abundance error allows.

### The tolerances: what a line keeps

Each paired line is then checked against the match parameters of its instrument: the m/z tolerance (5 ppm on an Orbitrap and 15 ppm on a TOF by default), the isotope ratio tolerance (0.2 on an Orbitrap and 0.15 on a TOF) and the minimum peak intensity.
An ion's own parameters, set per instrument on the target, replace the defaults.
The checks do not all take the same thing from a line.

- **Outside the m/z tolerance**, the peak is not taken as the line at all.
  The line's score and its intensity are both set to 0.
- **Outside the isotope ratio tolerance**, the line is on its mass but does not fit the ion's pattern in this file.
  Its score is set to 0, so the ion's score and category drop.
  Its intensity is kept.
- **Off its ratio by 100 % or more**, the line's score and its intensity are both set to 0, as outside the m/z tolerance.
  That takes in two cases: a line whose peak reads at twice its expected share or more, and any minor line of an ion whose most abundant line has no peak.
  A minor line's ratio is read against the most abundant line, so without that line's peak the ratio reads 0, which is off by 100 %.
- **Under the minimum peak intensity**, the line's score is set to 0 and its intensity is kept.

[Peak assignment](peak-assignment.md) uses the same m/z tolerance and minimum peak intensity, but in place of the isotope ratio tolerance it accepts a line whose height is within 40 % of its predicted share.

An ion's intensity is the sum of its lines' intensities, and it is what the batch overview chart plots for the ion in each file.
So a line that misses the ratio by less than 100 % in one file still counts towards the ion's intensity in that file.

This matters most for an ion with two near-equal lines, such as a bromide adduct, whose 79Br and 81Br lines are about 51 % and 49 % of the ion.
The ratio read from one file is noisier than its signal-to-noise suggests: on bromide Orbitrap data the 81Br line has missed the 0.2 tolerance in about one file in five, and in one in eight even at 0.5.
If a miss also took the line's intensity, the ion would read at half its intensity in each of those files, and its time series would jump between 1x and 2x from one file to the next.

The trade-off is deliberate.
A line that really carries an interference adds that interference to the ion's intensity, where dropping the line would take half the ion away.
The category still shows when the pattern did not fit.

The cut at 100 % is where the trade-off turns.
Take a line that should be a share *r* of the ion and whose peak reads (1 + *e*) times that share.
If the extra signal is interference, keeping the line puts *r*·*e* too much into the ion's intensity, and dropping it leaves *r* out.
The two errors are equal at *e* = 1, so above it dropping the line is the smaller error, whatever the line's share.
A bromide ion keeps what the rule above gives it: its 81Br line's misses of 0.2 to 0.5 keep their intensity.
100 % is also where a line's score reaches 0, and a batch match stores no line that scored 0, so the stored intensities and the match tree count the same lines.

If an older batch still shows such an ion at half its intensity in some files, its matches were stored without this rule: ask your administrator to recompute them (*Match intensities of isotope lines that missed their ratio* in the [maintenance guide](https://github.com/ultra-trace-systems/mascope/blob/master/docs/maintaining.md#match-intensities-of-isotope-lines-that-missed-their-ratio)).

### Target ion match score
The match score of a target ion (a compound under one ionization mechanism) is the sum of its isotope scores, weighted by their theoretical abundances:

$$\text{matchScore}_{\text{ion}} = \sum_{\text{isotope}} \left( \text{theoreticalAbundance}_{\text{isotope}} \times \text{matchScore}_{\text{isotope}} \right)$$

So the score depends most on the ion's most abundant lines.

### Target compound match score
A compound can form several ions, such as adducts or a protonated ion, and its score is the highest among them:

$$\text{matchScore}_{\text{compound}} = \max\left(\text{matchScore}_{\text{ion}}\right)$$

### Target collection and sample scoring
The score of a target collection is that of its best-matching compound:

$$\text{matchScore}_{\text{collection}} = \max\left(\text{matchScore}_{\text{compound}}\right)$$

The score of a sample is the highest among the target collections matched to it:

$$\text{matchScore}_{\text{sample}} = \max\left(\text{matchScore}_{\text{collection}}\right)$$

Collections of the type *targets* come first here: a sample that has matches in such a collection takes its score from the best of them, even where a calibrant or a diagnostic compound scores higher.

## A note on scoring: the fit score

The score above multiplies a mass term and an abundance term for each isotope line and sums the lines.
It has three known weaknesses: it ignores predicted isotope lines that should have been visible but were not, it judges intensities without reference to noise, and its mass term uses a fixed window rather than the instrument's measured accuracy.

The **fit score** of [peak assignment](peak-assignment.md) addresses all three: a Gaussian mass likelihood whose width is the fitted mass accuracy of the sample (so it is fair on both Orbitrap and TOF), an intensity likelihood scaled by each peak's signal-to-noise, a penalty for an absent line only when it should have been seen, and an abundance-weighted geometric mean over the lines.
On an Orbitrap file it also corrects a dim line for the scans it is missing from ([scan presence](peak-detection.md#scan-presence-orbitrap)).
Its model, parameters and literature references are on the [peak assignment](peak-assignment.md) page.
Target matching uses the score described on this page.

## References

- Eiler, J., Cesar, J., Chimiak, L., Dallas, B., Grice, K., Griep-Raming, J., Juchelka, D., Kitchen, N., Lloyd, M., Makarov, A., Robins, R., Schwieters, J. (2017). Analysis of molecular isotopic structures at high precision and accuracy by Orbitrap mass spectrometry. *International Journal of Mass Spectrometry* 422, 126-142. [doi:10.1016/j.ijms.2017.10.002](https://doi.org/10.1016/j.ijms.2017.10.002)
