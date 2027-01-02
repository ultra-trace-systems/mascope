# Mass calibration

Mass-to-charge ratio ($m/z$) [calibration](https://github.com/ultra-trace-systems/mascope/blob/master/server/backend/src/mascope_backend/api/controllers/calibration/lib/calibration_mz_fit.py) corrects a file's mass axis so that the peaks of known ions, such as reagent ions, lie at their exact $m/z$.
This page describes how the calibrant peaks are chosen, the model fitted to them for a TOF and for an Orbitrap, how a fit is verified, and what the app shows of it.

## Candidate selection and matching

Before a model is fitted, the calibrant peaks are chosen in the steps below. A TOF file differs in some of them, as the end of this section says.

A detected peak of the file is a candidate when its signal-to-noise ratio is at least the **Min. signal-to-noise ratio** of the calibration dialog's settings, by default 50 on an Orbitrap and 10 on a TOF.

The calibrants come from the ionization mode's calibration collection: each compound's ions through the mode's ionization mechanisms, and the exact $m/z$ of each ion's isotope lines.

A chemistry that Mascope ships, when it has a reagent, comes with a calibration collection of its own: the reagent ion and its clusters, such as `[Br]-`, `[Br2]-` and `[Br3]-` for bromide, `[NO3]-` with one and two nitric acids for nitrate, or the fluoranthene ion of an Orbitrap's EASY-IC source for the charge-transfer (EASY-IC) chemistries.
They are in every collection list, named after their chemistry (*Bromide, negative calibrants*), each beside a *reagent ions* collection that is matched in every file of the chemistry to follow the source.
Each compound in them is named for the ion it stands for.
Uronium's calibrants also hold compounds of a uronium source's background, the cyclic siloxanes D3 to D8 and caprolactam, for a scan window that starts above the urea series, as one from $m/z$ 122 does (the dimer is at 121, and the trimer is often at noise).
Each of these is entered as the compound itself and ionized through every mechanism of the mode, so a siloxane is fitted on as its protonated ion and its urea adduct, and caprolactam as its urea adduct, C7H16N3O2+ at $m/z$ 174.1237.
The siloxanes are a background of laboratory air and of mass spectrometer inlets ([Schlosser and Volkmer-Engert, 2003](https://doi.org/10.1002/jms.465)) measured in air worldwide ([Genualdi et al., 2011](https://doi.org/10.1021/es200301j)), and caprolactam, the nylon-6 monomer, is a background ion of open-air ionization, present in the air blanks of an ambient source ([Narcelli Pestana de Aguiar et al., 2026](https://doi.org/10.1007/s00216-026-06692-y)), and a compound of indoor air ([Duncan et al., 2019](https://doi.org/10.1039/c9em00105k)).
They are a site's background rather than every file's: a line no peak matches is left out of the fit, as a missing cluster is, and a file with too few matched lines still ends as *Calibration failed*.
So the collection marks them as *optional anchors*, and a TOF fit's share of the collection's lines counts their lines only where it kept them ([Verification](#verification)).
A cluster series gives an Orbitrap the one point it needs, and a TOF fit its three points at the low end of the range and no more.
The series ends at $m/z$ 188 for nitrate and 381 for iodide, so the rest of a TOF's range is extrapolated, and one bad match fails the fit or keeps the wrong point.
Give the ionization mode a calibration collection of your own when its files reach well above the clusters, when their spectra do not show every cluster, or when the scan range starts above them, as you would any mode.
Mascope brings a shipped collection up to date with each release until you edit it, and leaves an edited one as you left it.

A candidate peak must also lie within the **Refine window** of a calibrant line's exact $m/z$, 50 ppm by default on an Orbitrap. A TOF file has a wider search window in its place, described below.

On Orbitrap data, a local-dominance guard also drops any candidate that has a peak at least 10 times as intense within 100 ppm of it.
Fourier-transform centroiding of short transients produces weak sidelobe ("satellite") peaks around every intense centroid. These can carry a high signal-to-noise ratio while being orders of magnitude weaker than their parent, and one of them would otherwise be fitted as the calibrant, at a slightly shifted mass, whenever the true calibrant falls outside the refine window.

To avoid interference from a neighbouring peak, adjacent candidates are checked for overlap.
Each is given its expected full width at half maximum (FWHM) by the instrument's resolution function, and both peaks of an overlapping pair are dropped.

On a TOF file the numbers are these, and the calibrants are found another way.
A calibrant's isotopes are kept when their relative abundance is at least 0.15.
Peaks of the mode's polarity with a signal-to-noise ratio of at least 10 are candidates within 500 ppm of where the file's own axis puts each line: the search window. The search looks within 250 ppm of it first, as below.
A peak that overlaps a neighbour within one FWHM by the instrument's resolution function is dropped, and so is the neighbour; the local-dominance guard is an Orbitrap rule and is off for TOF.
A TOF peak is 110 to about 430 ppm wide, and over that whole width the overlap test would drop calibrants the fit can use, so on a TOF file it looks for the neighbour no further than 100 ppm.
Each line keeps its eight strongest remaining peaks in the window, by time-averaged peak area, and the search below decides which of them is the calibrant.
A fit needs at least three matched points; fewer leaves the file with the warning *Not enough calibration peaks*.
The three-parameter model below is compared with the fit only where the points kept come from four ions or more. The fit itself is the square-root model's, or holds [the instrument's fixed exponent](#an-instruments-fixed-exponent) where it has one.
The residual rule that keeps or drops a point in the fit below is 15 ppm, and a fit whose mean post-fit residual exceeds 15 ppm, or whose points all come from one ion, warns *Calibration inaccurate*.

### How a TOF file's calibrants are found

A TOF fit is absolute: it fits each calibrant peak's time-of-flight index to the calibrant's exact mass (the model below).
The axis the acquisition software wrote is used for one thing only, finding the calibrants, and on the TOFs Mascope has measured it reads 14 to 245 ppm off.
Looked for within a 100 ppm window of where that axis puts them, the calibrants would go unmatched once the axis is further off than the window, and peaks beside them that happen to agree would be fitted instead.
So a TOF file's calibrants are found by the axis on which most of them agree, wherever the file's own axis puts them.
This is a random sample consensus ([Fischler and Bolles, 1981](https://doi.org/10.1145/358669.358692)), exhaustive rather than random, since a collection offers a handful of lines and a few candidates each:

```mermaid
flowchart TD
  A["Each line: its 8 strongest peaks within 250 ppm"] --> K["Mark a peak whose ion's other lines are missing beside it"]
  K --> B[Every two peaks of two ions: the axis through both]
  B --> C{"Slope within 1 % of the file's own?"}
  C -- no --> X[Dropped]
  C -- yes --> D[Refit it to the lines within 15 ppm]
  D --> E["Score it: ions on unmarked peaks first, then all ions"]
  E --> W{"Three ions or more on it, marked or not?"}
  W -- no --> V["The same within 500 ppm: taken if more ions on unmarked peaks"]
  W -- yes --> G
  V --> G["Each line: its strongest peak within 15 ppm of the axis"]
  G --> H[The fit, as for any file]
```

- Every two candidates of two different ions make a hypothesis: the square-root axis through both. A hypothesis whose slope $p_0$ is more than 1 % from the slope of the file's own axis is dropped: a drift of 300 ppm moves the slope by 0.015 %, and two candidates of nearby lines can make an axis of any slope.
- Each hypothesis is refitted by least squares to the lines it puts a candidate within the 15 ppm residual tolerance of, since the axis through two candidates is only as good as those two.
- The hypotheses are ranked first by how many calibrant ions have a candidate within 15 ppm of them that the ion's other lines do not contradict (the next point), then by how many ions have any candidate within 15 ppm. Among those that hold as many, the one that holds the most ions within 5 ppm, a third of the tolerance, wins: real calibrants sit that close to a good fit, while peaks that line up by chance spread over the whole tolerance. After that, the brighter lines win, then the smaller mean error.
- A candidate is *contradicted* when another line of its ion should show beside it and does not. An ion's lines keep their abundance ratio, and the file's axis is off by the same ppm at two lines a few Th apart. So the candidate's signal-to-noise ratio, times the other line's abundance over its own line's, is how strongly the other line should show, at the same ppm offset from its exact m/z. Where that is 10 or more, the signal-to-noise ratio every candidate needs, and none of the peaks that passed the filters above lies within 15 ppm of that place, the candidate is contradicted. A peak of signal-to-noise 169 taken for Br2-'s 159.835 line, for example, says that its 157.837 line, about half as abundant, shows at 87 at the same offset. An ion the collection offers with one line above the abundance floor is never contradicted, so a collection of such ions, as a nitrate one, is searched as before.
- The rule is there for ions the reagent hardly forms. On one bromide TOF, Br2- and Br3- all but went for weeks, while Br- and BrH2O- stayed thousands of times brighter. Faint peaks by the Br2- and Br3- lines then agreed with Br- on an axis of their own: three ions, against the two on the right axis, and over six days 106 of 553 files were fitted on them. Ranked by the ions their lines do not contradict, 12 are, and none of the 447 right fits changes.
- Each line then takes its strongest candidate within 15 ppm of the winning axis, contradicted or not. A contradicted candidate only counts for less: left out altogether, it took real calibrants away, and moved 23 of 48 fits of a normal day by more than 5 ppm at 400 Th. A line with no candidate is left out, and a collection of one ion finds no axis at all: both end in *Not enough calibration peaks* when too few lines are left. The fit, its residual rule and the verification below then run as for any file.
- The winning axis need not hold the reagent ion. The collection marks no ion as the reagent, and agreement is the evidence: four or five ions within 15 ppm of one axis do not line up by chance. A reagent line further than the tolerance from the axis the others agree on would be dropped by the fit's residual rule anyway.
- The pre-fit error the record keeps, and the acquisition-drift warning over 50 ppm, are still measured against the file's own axis, so an operator still sees the acquisition calibration drift.
- The automatic pipeline fits a TOF file at this tolerance only, where it tries an Orbitrap file again with the tolerance doubled. When too few lines agree on one axis, the file ends with *Not enough calibration peaks* and keeps the axis it has. A wider tolerance would not reach a drifted axis: the search covers that, as below. It would only let lines count that agree less well.
- The search looks within 250 ppm first, the largest drift measured on a TOF, and takes the best axis there when at least three ions agree on it, contradicted or not: two ions always make an axis, so agreement starts at the third. Only when fewer do does it look within the whole search window, 500 ppm, and it takes the axis it finds there only when it holds more ions uncontradicted than the one within 250 ppm. Counted without the contradicted ions, three would not settle the 250 ppm window on a good bromide file whose Br2- shows one line alone, and chance peaks on an axis 400 ppm off could win the wider one.
- The wider the window, the more often peaks that belong to no calibrant agree on an axis by chance. On a dense spectrum with a collection of many ions, a window of 2,000 ppm found five ions agreeing on an axis 1,200 ppm off, where the right axis held three. Searched within 500 ppm at once, a few fits of a drifting TOF took peaks 380 to 475 ppm from where the file's earlier fit put its calibrants, where an axis within 250 ppm held as many ions, or one fewer.
- A file whose axis is further off than 250 ppm is fitted on its calibrants only where fewer than three ions agree on an axis within 250 ppm, and on a dense spectrum three may do so by chance. A file whose axis is further off than 500 ppm has none of its calibrants among the candidates. On a sparse spectrum it then ends in *Not enough calibration peaks*. On a dense one, three or more ions may still agree on an axis by chance, and the file gets a fit on peaks that are not its calibrants. The [verification](#verification)'s 40% share of the collection's lines may flag such a fit, but need not. The acquisition-drift warning flags a drift over 50 ppm long before either.
- For a TOF sample, the calibration dialog's **Calibration Settings** have no **Min. match score** and no **Refine window**: a TOF fit uses neither. In their place the dialog shows two read-only values, **Search window [ppm]** (500 ppm, the whole window above) and **Residual tolerance [ppm]** (15 ppm by default). In a batch, the settings follow the sample picked in the list.

## Quality assessment and scoring

Each calibrant line is matched to the most intense candidate peak within the refine window of its exact $m/z$; on a TOF file the search above chooses the peak.
A peak can be matched by several target ions of the collection: an ion reached through two ionization pathways, or the main line of one calibrant that is also a minor isotope line of another, such as a labelled reagent beside its unlabelled compound.
Such a peak contributes one point, read as the line with the highest relative abundance among its matches, so a calibrant's main line is not discarded for also being another ion's minor line.
Matches of equal abundance are separated by their mass error and isotope formula, never by anything that differs between servers, so the same file and collection give the same calibrants everywhere.

Each match is then scored on its isotope abundance and on its mass error.
For each ion, the main isotope is the line with the highest theoretical relative abundance.
$I_{\text{rel}}$ is a line's observed intensity relative to the main isotope's, and $A_{\text{norm}}$ its theoretical abundance relative to the main isotope's.
The abundance error $E_{\text{abundance}}$ is the relative difference between the two:

$$E_{\text{abundance}} = \frac{I_{\text{rel}}}{A_{\text{norm}}} - 1.0$$

The $m/z$ error $E_{m/z}$ is the peak's distance from the line's exact $m/z$, in ppm:

$$E_{m/z} = 10^6 \times \frac{m/z_{\text{observed}} - m/z_{\text{theoretical}}}{m/z_{\text{theoretical}}}$$

Each error gives a component between 0 and 1.
An abundance error of $1.0$ ($100\%$) or more brings the abundance component to zero:

$$\text{Component}_{\text{abundance}} = 1.0 - \min\left(1.0, |E_{\text{abundance}}|\right)$$

The $m/z$ component loses $10^{-2}$ ($1\%$) per ppm of error, down to zero:

$$\text{Component}_{m/z} = \max\left(0.0, 1.0 - 10^{-2} \times |E_{m/z}|\right)$$

The match score is the product of the two, between 0 and 1, where 1 is a peak at the exact $m/z$ with the theoretical abundance:

$$\text{Match Score} = \text{Component}_{\text{abundance}} \times \text{Component}_{m/z}$$

A match is kept when it passes four filters, each a field of the dialog's **Calibration Settings**: the isotope's relative abundance is at least the **Min. isotope abundance** (0.15 by default), the peak's intensity at least the **Min. peak intensity** (0 by default), its $m/z$ error within the **Refine window**, and its score at least the **Min. match score** (0 by default).

The minimum match score does not apply to a TOF fit.
Its $m/z$ component is measured on the axis the acquisition software wrote, and a TOF calibrant is found [wherever that axis puts it](#how-a-tof-files-calibrants-are-found), up to 500 ppm away: a line read 100 ppm off scores 0.
So a floor would drop the very lines the search found because the axis drifted.
A TOF fit keeps the other three filters, its mass error bound being the search window, and the score is still computed and recorded.

### The brightest calibrants are left out

The brightest lines are the worst calibrants on an Orbitrap.
A line that carries a large share of the ion current reads high against the weaker lines of its own file.
Space charge in the trap is the usual explanation for such a shift ([Kharchenko et al., 2012](https://doi.org/10.1007/s13361-011-0325-3)); Mascope does not model it, it leaves those lines out.
The Orbitrap fit is the median of its lines, so a calibration collection that holds the reagent's own base peak lands between the bright line and the weak ones.

So the fit leaves out a calibrant brighter than a cap, as it leaves out one below the minimum intensity.
The cap has two parts, and a line over either is left out:

- The share cap: the largest share of the total ion current one calibrant line may carry. A file calibrated range by range measures each line against the ion current of its own scan range; any other file, against the ion current of the sample's polarity. A line's intensity is its height averaged over those scans, and the ion current is their mean per scan.
- The intensity cap: the largest intensity, beside the minimum intensity.

On an Orbitrap the share cap is 28 % by default, and there is no intensity cap.
On a TOF neither is set.
The 28 % comes from a measurement on the Orbitrap files of two instruments, each calibrant compared with the trend over m/z of its own file's assigned analytes:

| Share of the ion current | Lines | Error against the analytes' trend |
|---|---|---|
| 16 % or less | 106, on 38 files | -1.0 to +0.7 ppm, 0.3 ppm apart |
| 32 % or more | 5, on four sets | +0.6 to +4.0 ppm |

The cap sits between the two.
The only lines in between are one bromide set's two calibrants, at 13 to 24.6 %, which are all that set's files hold.
The cap sits at 28 %, in the empty gap from 24.6 to 31.8 %, so that no file of that set lands just above or below it.

A cap that would leave fewer lines than the fit needs is set aside, and the fit is made on every line as if there were no cap: one line for an Orbitrap, three for a TOF.
The verification below still judges that fit.

The calibration dialog has no field for the cap, so a fit from the dialog uses the instrument's default.

Peak assignment applies the same cap to the source's own lines when it measures a run's calibration: a reagent line brighter than the cap is left out ([peak assignment](peak-assignment.md)).

The fit's record says what the cap did, in `quality.calibrant_cap`:

| Field | What it says |
|---|---|
| `tic_share_max`, `peak_intensity_max` | The cap in effect |
| `n_excluded` | How many lines the cap left out |
| `fell_back` | Whether the cap was set aside |

A file calibrated range by range has the same fields for each range, and the file's own count the lines left out across them.

## Outlier rejection and model fitting

A false match among the calibrants is removed before the final fit, in one of two ways by the number of matched points.
Both measure a point's residual against the residual tolerance, by default 5 ppm on an Orbitrap and 15 ppm on a TOF.

### Large match pool (more than 5 points)

The model is fitted to all the points.
Points whose residual under that fit exceeds the tolerance are dropped, and the model is fitted again to the rest.

### Small match pool (5 or fewer points)

When a fit to all the points puts every one of them within the tolerance, all are kept.
Otherwise every subset is tried, from one point fewer down to the fewest points the model needs: a random sample consensus (RANSAC) that tries all subsets rather than a random sample of them.
A subset is consistent when a fit to it puts its own points within the tolerance and every other point outside it.
Of the consistent subsets the largest is kept, and among those of one size the one with the smallest mean residual.
If no subset is consistent, the file is not calibrated.

A subset with no more points than the model has parameters is fitted exactly, so it has no residual to be scored by.
This is the case for an Orbitrap file whose calibrants all disagree with one another by more than the tolerance: each one alone is a perfect one-point fit.
Between such subsets the one that asks for the smallest correction is kept, the calibrant closest to its theoretical mass before the fit, because a mass axis is far more likely to be nearly right than far off and a match that needs a large correction is more likely a neighbouring peak than the calibrant.
The verification below still judges the result: a one-point fit is trusted only while its correction is small.
A TOF model is never fitted on so few points: it takes one point more than it has parameters to fit, three for the square-root model and four for the three-parameter one. With the exponent fixed the three-parameter model has two left to fit, and takes three.

## Calibration models

Each instrument type has its own model, fitted to the points kept.

### Time-of-flight (TOF) multi-point calibration

The [TOF fit](https://github.com/ultra-trace-systems/mascope/blob/master/libraries/tofwerk/src/mascope_tofwerk/calibration.py) relates each calibrant's time of flight to its exact mass, on at least 3 calibration points.
A linear least-squares fit of the observed times of flight against the square root of the exact masses gives the starting values.
A non-linear least-squares fit by the Trust Region Reflective algorithm then minimizes the residual

$$\text{Residual} = p_0 \sqrt{m} + p_1 - \text{TOF}$$

where $m$ is the exact mass, $\text{TOF}$ is the measured time-of-flight, and $p_0, p_1$ are the coefficients being optimized.
The fit uses a soft $L_1$ loss, which limits the pull of a point with a large residual.
The mass axis is then recomputed from the fitted coefficients:

$$m = \left( \frac{\text{TOF} - p_1}{p_0} \right)^2$$

A TOF fit is absolute.
Applying it recomputes the m/z axis from the stored time-of-flight index of every point of the spectrum and every detected peak, and nothing depends on the axis the file had before (an Orbitrap fit, by contrast, rescales the stored axis by a cumulative factor).
So recalibrating needs no peak re-detection, an earlier fit is restored exactly from its parameters, in either model, and applying the same fit twice changes nothing.
Applying a fit clears the file's matches and marks its batches for rematching; a batch still waiting on a recalibration stays marked for it.
Editing the compounds of the calibration collection a mode already uses marks every batch holding that mode's files for recalibration, as pointing the mode at another collection does. So does giving one of those compounds another formula, or deleting it. Their status icon then offers to recalibrate the batch. The files stay on their old calibration until someone recalibrates them: recalibrating the batch refits them on the collection as it is now and leaves the batch marked for rematching. Another batch that holds some of those files, and waits on a recalibration of its own, goes to rematching too only when this recalibration fitted every file it holds, each in the ionization mode of that batch's sample of it, and neither the mode nor its collection was edited while it ran. Otherwise it stays marked for recalibration. A recalibration that leaves some file of the batch unfitted keeps the batch marked for recalibration; a file fitted below the quality bar counts as fitted. Renaming the collection, or attaching it to batches, changes no fit and marks nothing for recalibration. A collection no mode calibrates on is matched only, and editing it marks its batches for rematching.
A TOF file that has never been fitted carries the axis the acquisition software wrote, and its badge is grey ([Calibration status badge](#calibration-status-badge)).

#### Modes without calibrants: a calibration transferred from neighbouring files

Some modes of a multi-scheme TOF have no calibration collection: an ambient or a zero mode, run between the reagent modes within minutes.
Their spectra hold too few known ions to fit on, and the axis the acquisition software wrote can be 100 ppm off or more.
Such a file takes its calibration from its neighbours instead:

```mermaid
flowchart TD
  A[TOF file, no mode with a collection] --> B{"Fitted files within 30 min?"}
  B -- none --> U[Stays unfitted, not matched]
  B -- one --> C[Take its parameters]
  B -- "one on each side" --> D[Interpolate the two in time]
  C --> E[Move them to the file's own TOF index]
  D --> E
  E --> F[Apply: status transferred]
```

- **The neighbours** are files of the same instrument and polarity whose own fit is verified and either cleared the quality bar or missed it only by extrapolating: flagged *extrapolated* and nothing else ([Verification](#verification)). A fit below the bar for any other reason, an unverified one, a failed one, and another transferred calibration never lend theirs. Times are each file's centre, its start plus half its length.
- **Within 30 minutes**, centre to centre. The nearest neighbour before the file and the nearest after it are taken. With both, their parameters are interpolated linearly in time; with one, its parameters are taken as they are. With none, the file stays unfitted and is not matched, and its processing status says why.
- **The time-of-flight index.** Each file's stored spectrum starts where the converter cut off the samples below 10 Th, and where that is depends on the file's own acquisition axis. One sample is about 20 ppm at 100 Th. So each neighbour's offset $p_1$ is moved to the raw spectrum's index by its own cut before the interpolation, and to the file's index by the file's cut after it. The cuts are read from each file's Tofwerk `.h5`. Where the file's own `.h5` or a neighbour's is missing or cannot be read, the file gets no transfer and stays unfitted, and its processing status says why.
- **Models.** The square-root model is the three-parameter one at $p_2 = 0.5$, so a square-root and a three-parameter neighbour are interpolated in the three-parameter model. Neighbours that held the instrument's [fixed exponent](#an-instruments-fixed-exponent) lend the file that same exponent.

A transferred calibration is verified: the sample is matched and assigned on it.

**A neighbour that extrapolates.** Most fits of most negative-mode TOF sets are flagged as extrapolating, because their calibrants end far below the strong peaks. Such a fit is held only between the calibrant lines it kept. Above its top calibrant and below its lowest, nothing checks its axis, and the file that takes the transfer inherits that axis as it is. On the TOF instruments measured, such axes were 6 to 19 ppm high past the top calibrant. A transfer adds a spread of its own on top: of 60 transferred files checked on a known ion, 31 had it within 5 ppm.
So where a source extrapolates, the transferred calibration carries one *extrapolated* issue. Its message, in the badge's tooltip and in the calibration dialog, names the source, before or after the file, and the span it was calibrated on, and says that this file's axis outside that span is not checked. The calibration is still transferred, and still verified. The file's own peaks are not compared with the span: the issue says that a source extrapolated, not how far this file's peaks reach past it. A transfer from neighbours that cleared the bar carries no issue.
A transferred calibration has no calibrant points or errors of its own, and does not appear on the calibration trend.
A fit of the file itself replaces it as soon as its mode has calibrants, and a transfer never replaces a fit of the file itself, whether that fit succeeded or failed.
Processing the file again makes the transfer again, from the neighbours it has then.

A file is processed when it arrives, and the neighbour after it has usually not arrived yet, so a new file mostly takes the calibration of the one before it.
Processing it again once its later neighbour is in interpolates between the two.

The record of a transferred calibration:

| Field | What it says |
|---|---|
| `status` | `transferred` |
| `transfer.sources` | Each source file: its `sample_file_id`, its signed time gap in seconds (`gap_s`, negative before the file), its `weight`, the issue codes its fit was stored with (`issues`, empty for a fit that cleared the bar), the m/z `span` of the calibrant lines that fit kept and, where the fit held the instrument's fixed exponent, that value (`fixed_p3`) |
| `transfer.gap_s`, `transfer.window_s` | The gap to the nearest source, and the window, in seconds |
| `transfer.raw_index_offset` | The file's own cut, in samples of the raw spectrum |
| `quality_issues` | One `extrapolated` issue where a source extrapolates; its `sources` lists those files' ids |

#### The three-parameter model

In an ideal time-of-flight analyser the flight time grows with the square root of m/z ([Guilhaus, 1995](https://doi.org/10.1002/jms.1190301102)), which is the model above.
A real instrument departs from it a little, and on a well-spread calibrant set the square-root fit leaves a bow of a few ppm across the calibrants: on one instrument measured, −8 ppm at 41–58 Th and +2 to +4 ppm at 100–150 Th.
Tofwerk's acquisition software offers a three-parameter model, which it numbers mode 2:

$$\text{Residual} = p_0 m^{p_2} + p_1 - \text{TOF}$$

with the mass axis

$$m = \left( \frac{\text{TOF} - p_1}{p_0} \right)^{1/p_2}$$

The square-root model is this one at $p_2 = 0.5$.
The fit starts from the square-root fit's coefficients and $p_2 = 0.5$, and uses the same soft $L_1$ loss.

A file is calibrated with the square-root model, unless its instrument has [a fixed exponent](#an-instruments-fixed-exponent).
The pipeline fits the three-parameter model beside it only to record how well each one predicts the calibrants.

With a parameter more, the three-parameter model always fits the calibrants at least as closely, so its own residuals cannot say whether it reads the axis better.
The pipeline measures each model by leave-one-out cross-validation ([Stone, 1974](https://doi.org/10.1111/j.2517-6161.1974.tb00994.x)):

```mermaid
flowchart TD
  A[Calibrants kept by the fit] --> B{From four ions or more?}
  B -- no --> K0[Keep the fit]
  B -- yes --> C[Fit each model without one ion, in turn]
  C --> D[Read each model's error at the ion left out]
  D --> R[Record both errors]
  R --> K0
```

- The calibrants are those the fit keeps, by the rules above.
- Each model is fitted on the lines of every calibrant ion but one, in turn, and its error is read at the lines of the ion left out. An ion's lines are left out together: the two lines of a bromide ion lie 2 Th apart and read the axis at one place.
- The record keeps the mean held-out error of each model, and of the fit with the fixed exponent where the instrument has one. The fit is kept whatever they are.
- A three-parameter fit whose offset $p_1$ lies at or past the first time-of-flight sample has no error in the record: it would give the samples before the offset no mass.

**Why the model is not chosen file by file.** The held-out errors compare the models where the calibrants are, and on most negative-ion TOFs the calibrants end at 188 to 240 Th.
Above them the two models part, and the calibrants cannot say which one is right.
Choosing between them file by file put files recorded minutes apart 25 to 76 ppm apart at 300 to 500 Th on one instrument.
With one model for every file of an instrument, files recorded together share one axis.
The cost, where that is the square-root model, is that the bow above stays in the axis, and that the axis can read high above the calibrants: against known compounds on that instrument, by a median of about 6 ppm at 250 to 295 Th and of 9 to 38 ppm at 310 to 371 Th.
The three-parameter fits of the same files were no closer overall: they read 3 to 19 ppm low over those masses.

A file calibrated with the three-parameter model before version 4 of the calibration step keeps that calibration until it is calibrated again.

#### An instrument's fixed exponent

How far a TOF departs from the square root belongs to the instrument, not to the file, and it can be measured: over many files, on ions of known formula well above the calibrants.
An administrator can store the exponent $p_2$ measured that way with the instrument.
Every file of the instrument is then calibrated in the three-parameter model with $p_2$ held at that value, and only $p_0$ and $p_1$ are fitted to the file's calibrants.

```mermaid
flowchart TD
  A[TOF file to calibrate] --> B{"Its instrument has a fixed exponent?"}
  B -- no --> C["Fit p0 and p1 with the square root"]
  B -- yes --> D["Fit p0 and p1 with p2 held at the instrument's value"]
  C --> E[Same search, same rules, same quality bar]
  D --> E
```

- **What it changes.** Little where the calibrants are, and more the further above them. With $p_2$ at 0.50003 in place of 0.5, the axis of one instrument reads 14 to 20 ppm lower at 433 Th and 20 to 27 ppm lower at 544 Th, on calibrants that end at 188 to 240 Th.
- **What it does not change.** It bends every file of the instrument alike, so files recorded together still share one axis. Two parameters are fitted, as with the square root, so a fit needs the same three points from three ions.
- **Where the value comes from.** A measurement of that instrument. Two instruments of one kind differ, and some need no value. Mascope has no value of its own, and an instrument without one keeps the square-root model.
- **Which files have it.** The badge of a calibrated sample says so, *on the instrument's fixed mass curve (p3 = 0.50003)*, and `quality.model.fixed_p3` in its record gives the value. Tofwerk counts the parameters from one, so its `p3` is $p_2$ here.

Storing, changing or removing the value changes no file by itself: it holds for the files calibrated from then on. The files calibrated before keep their axis until they are calibrated again, and above the calibrants the two do not agree. Do not compare heavy ions between files on different curves.

#### What a TOF record says

A TOF fit keeps a record of what it was made on. The [verification](#verification), the calibration dialog, the sample's badge and the [calibration trend](#calibration-trend-of-a-tof-instrument) all read it.

The calibration dialog's table lists every calibrant line the fit chose from, a line the fit left out in muted text.
It also lists the missing lines, in muted text: the lines the collection offers that the fit did not get, their **In fit** column reading *not matched* or *left out by the cap*.
A line is not matched when the file does not hold it, when the search found it off the axis the others agree on, when the matching turned it down, or when another line's reading took its peak.
An optional anchor's line the fit did not keep is not missing.
Four columns say what sits beside each point's peak ([below](#what-sits-beside-a-calibrants-peak)): **Nearest peak [FWHM]**, **Nearest peak / line**, **¹³C below [FWHM]**, how far the ¹³C line of the peak below falls from the point's peak, and **¹³C below: shift [ppm]**, which reads *up to* where the shift is an upper bound. The shift is read with the distance beside it. They are readings: no row is coloured or flagged by them.
The badge of a calibrated TOF sample names the span of the lines kept, and the exponent where the fit held the instrument's.
The teal badge's acquisition drift is read from the acquisition axis the record keeps: a TOF fit is flagged when the kept lines' mean offset on that axis is past 50 ppm, on a refit as on a first fit, and the badge gives that offset with its sign.

The record is the sample's `mz_calibration`. Through the SDK, `mascope.samples.get()` returns it whole, and `mascope.samples.list()` returns each sample's without `quality.points` and `quality.missing`, so that a large batch's list stays small. For a TOF fit it holds:

| Field | What it says |
|---|---|
| `quality.n_points`, `quality.n_ions`, `quality.pre_fit_mz_error_ppm`, `quality.post_fit_mz_error_ppm` | How many points the fit kept, of how many ions, and their mean m/z error before and after the fit, in ppm. |
| `quality.points` | Every calibrant line the fit chose from, the ones it left out included: its `ion`, its exact and observed m/z (`target_mz`, `observed_mz`), its residual under the fit in ppm (`residual_ppm`), the signal-to-noise ratio of its peak (`snr`), whether the fit kept it (`retained`), and what sits beside its peak (`neighbour` and `c13_below`, below). The residual is the fit's m/z at the peak's time-of-flight index against the exact m/z. |
| `quality.missing` | Every line counted in `n_lines` that no point lists: its `ion`, its `target_mz`, and `capped`, whether the brightest-calibrant cap left it out rather than no peak being matched. A fit that failed writes no record, so its lines are counted nowhere. |
| `quality.span` | The exact m/z of the lowest and the highest line kept. Peaks outside it are on an extrapolated axis. |
| `quality.strong_peaks` | How far the file's strong peaks reach (`span`): the peaks of the fit's polarity with a signal-to-noise ratio of 20 or more, read at the fifth lowest and the fifth highest, so that a stray peak at the end of the axis does not decide it. `n_peaks` is their count. The verification compares this reach with the span of the lines kept. |
| `quality.n_lines`, `quality.n_optional_lines` | How many distinct lines the collection offered above the abundance floor, matched or not. A line two ions share counts once. A line of an optional anchor counts only where the fit kept it, and `n_optional_lines` counts those it left out. |
| `quality.collection` | The calibration collection's `id`, and `isotopes_sha256`, a hash of the isotopes it offered under the mode's ionization mechanisms: their formulas, exact m/z and abundances. Editing the collection's compounds changes the hash, so files fitted on different versions of one collection can be told apart. The hash is the same on every server. |
| `quality.model` | `mode`, the model kept, by Tofwerk's number: 0 for the square-root model; 2 for the three-parameter one, which a fit with [the instrument's fixed exponent](#an-instruments-fixed-exponent) is in, and which versions 2 and 3 of the calibration step kept for some other files. `fixed_p3`, only where the fit held the instrument's exponent: its value. `equation`, in Tofwerk's names, `i = p1*sqrt(m) + p2` or `i = p1*m^p3 + p2`: `i` is the time-of-flight index, `p1` and `p2` are $p_0$ and $p_1$ above, and `p3` is $p_2$. `compared`, each model's mean held-out error in ppm, and that of the fit with the exponent held, which names its `fixed_p3`: it is `null` when the calibrants came from fewer than four ions, and a model whose fits failed has no error in it. `min_gain_ppm`, only in a record of version 2 or 3: the 0.5 ppm by which the three-parameter model's error had to be lower for the fit to keep it. |
| `quality.search` | How the calibrants were found: `window_ppm`, the window the winning axis was found in, 250, or 500 where the search had to look further, and `n_lines` and `n_ions`, how many lines, of how many ions, the winning axis held within the tolerance. The record's `refine_window` does not limit a TOF search. |
| `quality.node_version` | The version of the calibration step that made the fit. Version 1 fitted the square-root model alone; version 2 also fits the three-parameter one, and keeps it where it predicts the calibrants better; version 3 finds the calibrants by the search above, where versions 1 and 2 matched each within the refine window of where the file's axis put it; version 4 ranks the axes by the ions no other line contradicts first, counts those ions to take an axis from the 500 ppm window, and keeps the square-root model, or the instrument's fixed exponent, for every file. |
| `acquisition_axis` | The axis the acquisition software wrote: its Tofwerk `mode` and `par`, and `raw_index_offset`, how many samples of the raw axis the stored one starts after (the converter leaves out the samples below 10 Th). A fit replaces the axis the file arrived with, so the record keeps it through every refit and [transfer](#modes-without-calibrants-a-calibration-transferred-from-neighbouring-files), and a refitted file can still say how far off it was acquired. |
| `acquisition_offsets` | In place of `acquisition_axis`, on a file first fitted before records kept that axis and whose raw file is not on the server: each line's exact m/z (`target_mz`) and its offset on the acquisition axis in ppm (`offset_ppm`), as the earlier record knew them. |
| `fitted_at` | When the record was written, in UTC. |

#### What sits beside a calibrant's peak

A calibrant's peak can hold more than the calibrant. Another ion within about one peak width of it merges with it, and the peak's centroid, its m/z, lands between the two. On a TOF one peak width at half height (FWHM) is 110 to 430 ppm, and the calibration step drops two peaks as overlapping only when they are within 100 ppm of each other. So a neighbour between 100 ppm and one FWHM stays unseen, and so does an ion's ¹³C line that is no peak of its own. A TOF peak is fitted with its width fixed by the instrument function, so no peak says it is wider than it should be.

So a TOF fit takes two readings beside each point, among every peak of the fit's polarity the file keeps: not weak, not a satellite, and before the S/N, dominance and overlap filters choose the calibrants. Widths are the instrument function's, the line's m/z over the resolving power there. Neither reading assumes a reagent or a sample matrix.

- **Nearest peak**: the nearest other peak, its distance from the calibrant's peak in FWHM, and its intensity over the calibrant peak's. A peak's intensity is its summed area.
- **¹³C below**: the peak nearest $1.003355/z$ Th below the calibrant's, whose ¹³C line falls near the calibrant's peak. The reading is how far that line falls from the calibrant's peak in FWHM, the peak's intensity over the calibrant's, and the shift of the calibrant's centroid the line would cause.

The shift takes the ¹³C line as a share $f$ of its peak's intensity: about 1.07 % of carbon is ¹³C ([Meija et al., 2016](https://doi.org/10.1515/pac-2015-0503)), so for $n_C$ carbon atoms

$$f = \text{ratio} \times 0.0107 \times n_C$$

Two unresolved lines $\Delta m$ apart, one $f$ times the other, have their centroid at their intensity-weighted mean, so the calibrant's moves by

$$\Delta m \, \frac{f}{1 + f}$$

Where the peak below is a line of the calibrant collection, $n_C$ is its ion's carbon count. Where it is not, the pipeline does not know what the peak is, and $n_C$ is the most carbon atoms a $\mathrm{C}_n\mathrm{H}_{2n}$ chain of its mass holds, $\lfloor m/14 \rfloor$: the shift is then an upper bound, which the dialog shows as *up to*. It is loosest for an ion that holds much mass and no carbon, such as a nitrate or bromide adduct.

The shift is the one an **unresolved** ¹³C line would cause: the formula takes the two lines as one peak. A line about one FWHM or more from the calibrant's peak is resolved from it, moves its centroid little or not at all, and the formula overstates it the more the further off the line is: a peak below as intense as the calibrant, its line 3 FWHM off, can read near 100 ppm. So the shift is read together with the line's distance in FWHM, which the dialog shows beside it.

These are readings, not a flag: no threshold is set on them. The [calibration audit](https://github.com/ultra-trace-systems/mascope/blob/master/docs/maintaining.md#auditing-a-tof-instruments-mass-calibration) reports them per calibrant over an instrument's files. A neighbour that merged into the calibrant's peak without becoming a peak of its own is not seen by either; it shows as the line's residual on the [calibration trend](#calibration-trend-of-a-tof-instrument).

In the record, each point of `quality.points` carries the two readings:

| Field | What it says |
|---|---|
| `neighbour` | The nearest other peak: its `mz`, its distance from the calibrant's peak in Th (`offset_mz`, signed) and in FWHM (`distance_fwhm`), and its intensity over the calibrant peak's (`ratio`). |
| `c13_below` | The peak below: its `mz`, how far its ¹³C line falls from the calibrant's peak (`offset_mz`, `distance_fwhm`), its intensity over the calibrant's (`ratio`), the carbon count taken (`n_carbon`), the shift in ppm (`shift_ppm`, signed), and whether the shift is an upper bound (`bound`). |

### Orbitrap one-point scaling calibration

The Orbitrap fit is one scaling factor for the whole axis, fitted on at least 1 calibration point.
It is the median ratio of the exact masses to the observed masses over the matches kept:

$$\text{Scaling Factor} = \text{median}\left(\frac{m_{\text{target}}}{m_{\text{observed}}}\right)$$

The file's new calibration factor is the factor it already carries (1.0 if it has never been calibrated) times the scaling factor:

$$\text{Calibration Factor}_{\text{new}} = \text{Calibration Factor}_{\text{old}} \times \text{Scaling Factor}$$

Every observed mass is multiplied by the scaling factor:

$$m_{\text{calibrated}} = m_{\text{observed}} \times \text{Scaling Factor}$$

#### The offset it reports

A factor moves every line by the same ppm.
An axis can also carry a constant offset in millidaltons, which is more ppm at low m/z: one set of files measured carries -0.11 to -0.14 mDa, and no factor removes that.
So beside its factor, an Orbitrap fit also fits the line

$$\text{error}_{\text{ppm}} = a + b \times \frac{1000}{m/z}$$

over the calibrants it kept, each line's error taken of the m/z the instrument recorded.
$b$ is the offset in mDa and $a$ the factor term in ppm.
With no offset, $a$ is the recorded axis' error, about the fit's axis correction with the sign turned.
A file calibrated range by range is fitted over the calibrants of all its ranges together, since one narrow range can barely tell an offset from a factor.

The offset is reported in the fit's record, not applied: the calibration stays a factor.
The line is fitted only where the calibrants can tell the two terms apart: three lines or more, spread so that $1000 / (m/z)$ differs by at least 3 across them.
Across that spread an offset of 0.1 mDa moves the error by 0.3 ppm, the scatter of the calibrants measured above.

The report is the record's `quality.offset`:

| Field | What it says |
|---|---|
| `offset_mda`, `factor_ppm` | $b$ and $a$ above; both `null` where the line was not fitted |
| `offset_se_mda` | The offset's standard error |
| `n_lines`, `span` | How many lines the line was fitted on, and the exact m/z of the lowest and the highest |
| `reason` | Why the line was not fitted, where it was not |

### The Orbitrap axis fingerprint

An Orbitrap measures how often each ion oscillates in the trap, and converts that frequency $f$ to m/z with the instrument's mass calibration, $m/z = B/f^2 + C/f^4$ ([Makarov, 2000](https://doi.org/10.1021/ac991131p); the [OpenTFRaw format documentation](https://github.com/Sigilweaver/OpenTFRaw/blob/main/docs/docs/format/10-frequency-to-mz.md)).
On some Orbitrap models, the Q Exactive Plus among them, the data system divides the frequency axis into bands about 16 kHz wide.
Each mass calibration of the instrument stores one small m/z offset per band, on top of a smooth trend.
After a good calibration the offsets are a fraction of a ppm to a few ppm; after a poor one they can reach tens of ppm.
The instrument does not report them, and a lock mass cannot remove them: it scales a whole scan by one factor, while the offset steps from band to band.

The raw file keeps these offsets: it stores one m/z correction with each stretch of a scan's profile ([OpenTFRaw changelog](https://github.com/Sigilweaver/OpenTFRaw/blob/main/CHANGELOG.md), 1.4.1).
When Mascope converts a raw Orbitrap file, it reads the offset of each frequency band back from the spacing of the stored profile points, for each acquisition mode of the file, and records which lock mass each scan was corrected with.
This per-file description is the file's **axis fingerprint**.
It is stored with the file and served through the API and the SDK ([The axis fingerprint of an Orbitrap file](../sdk/index.md#the-axis-fingerprint-of-an-orbitrap-file)), for clients that correct the mass axis band by band themselves, such as [Peaky](https://github.com/ultra-trace-systems/peaky).

Mascope itself changes no m/z with the fingerprint.
Its own Orbitrap calibration is the one-point scaling above: one factor per file, or per scan range, multiplied into every m/z.
On a model whose data system uses no such bands, as on the Exploris models measured, the fingerprint shows no steps between bands.
On a model whose FFT step is not a power of two in kHz, such as the Exploris MX, the fingerprint flags each mode: every absolute level of such a mode is off the correction the file stores by one constant per file, 2.4 to 4 ppm on the files measured.
The steps between its bands are not affected.
A file converted before Mascope recorded fingerprints has none until one is computed for it; ask your administrator.

The measurement, its quality flags and the code are described in the [reader pipeline notes](https://github.com/ultra-trace-systems/mascope/blob/master/libraries/thermo/docs/reader_pipeline.md#71-the-axis-fingerprint).

## Verification

A fit that runs to completion is not necessarily a good one: two calibrants that disagree are split down the middle, and a single calibrant fits itself perfectly.
Matching and peak assignment trust a calibrated file's mass axis, so after a fit is applied it is checked against a quality bar:

| Criterion | Orbitrap | TOF |
|---|---|---|
| Mean post-calibration $\lvert m/z \rvert$ error | at most 1 ppm | at most 7 ppm |
| Correction made by a fit nothing corroborates (one point, or two isotopes of one ion) | at most 10 ppm | not trusted: see the points below |
| Calibration points | any, within the correction above | at least 3 for the square-root model or a fixed exponent, 4 for the three-parameter model |
| Distinct calibrant ions | at least 2, for a fit on 3 or more points | at least 3 for the square-root model or a fixed exponent, 4 for the three-parameter model |
| Share of the collection's lines the fit kept | not checked | at least 40% |
| How far the strong peaks reach past the lines kept | not checked | at most 1.25 widths of the span, on the square-root scale |

One or two calibration points are common for narrow mass ranges and EasyIC.
Two points from different ions check each other, so such a fit is judged on its error alone.
A single point (or two isotopes of one ion) cannot, so it is trusted only while the correction it makes is small: a single calibrant that moves the axis tens of ppm has most likely been matched to the wrong peak.
The correction is measured from the axis the instrument wrote, so recalibrating a file an earlier fit moved does not hide it.

A TOF fit is held to its model instead.
A model passes through as many points as it has parameters, whatever peaks they sit on, so only a point beyond those can disagree with the rest.
On a TOF a calibrant's place on the axis is its ion: the two lines of a bromide ion, 2 Th apart, read the axis at one place.
So a TOF fit must keep a point more than it has parameters to fit, from as many ions: three for the square-root model and for a fit that holds the instrument's exponent, four for the three-parameter model.
A fit on the two lines of $\mathrm{Br^-}$ and the lines of $\mathrm{Br_3^-}$ is five points at two places on the axis, and is flagged.
The calibration step itself never fits a TOF on fewer points than its model needs.

The TOF limit on the mean error comes from the fits of the TOF instruments measured.
Per instrument and mode, the typical fit leaves 0.5 to 3.8 ppm, and three fits in four stay within 4.5 ppm.
The two noisiest modes spread enough that the upper fence of their own fits lies at 6.6 and 6.9 ppm: the upper quartile plus 1.5 times the interquartile range (Tukey, *Exploratory Data Analysis*, Addison-Wesley, 1977).
A TOF fit past 7 ppm is worse than even those modes' fits.

A TOF fit must also keep at least 40% of the lines its calibration collection offers.
Among dense peaks, three peaks that are not the calibrants can agree on an axis and fit the model with a small error ([How a TOF file's calibrants are found](#how-a-tof-files-calibrants-are-found)).
Kept on a few of many lines, such a fit can sit hundreds of ppm from the right axis.
Most right fits keep most of their collection's lines: on the TOF instruments measured, three in four keep 60% or more.
So a right fit on few of a long collection's lines can also be flagged.
A collection of 7 lines or fewer is never caught by this check, since a TOF fit needs 3 points.

A compound of a calibration collection can be marked an *optional anchor*: one a site's background carries on some instruments and not on others, such as the siloxanes and caprolactam behind Uronium's urea series.
Its lines count toward the share only where the fit kept them, so a file that does not hold them is held to the rest of the collection.
A file whose only lines are a uronium source's urea series is held to that series.
A line that an optional anchor and another compound both offer counts as the other compound's.
The mark is the **Optional anchor** checkbox of each compound in the collection editor, shown for a **CALIBRANTS** collection ([the guide](../guides/target-collections.md#mark-optional-calibration-anchors)), and the SDK can set it too; the shipped Uronium calibrants carry it on their background compounds.
Changing it flags the batches calibrated on the collection *recalibrate*, as a change of its compounds does.

A TOF fit holds between the lines it kept; past them its axis is extrapolated.
A record can look healthy and still leave most of the file's peaks there: on one instrument, a set calibrated on 41–148 Th, in files with strong peaks to about 450 Th, read 10 to 21 ppm low above 160 Th with a mean error of 3–5 ppm after the fit.
So a TOF fit is flagged *extrapolated* when the file's strong peaks reach far past its span at either end, and the message names both: "Calibrated on 41–148 Th; peaks to 450 Th are extrapolated."

The distance is measured on the scale the model is a straight line on, $\sqrt{m/z}$, and in widths of the span on that scale.
The error of a straight line fitted on points grows with the distance past them, in units of how far apart the points lie ([Draper and Smith, 1998](https://doi.org/10.1002/9781118625590), the variance of a predicted value).
The fit is flagged when the strong peaks reach more than 1.25 widths past either end.
That limit lies between the cases measured:

| Set | Strong peaks to | Widths past the top | Flagged |
|---|---|--:|---|
| 41–148 Th, the set that read 10–21 ppm low | 450 Th | 1.57 | yes |
| 41–228 Th, its corrected set | 450 Th | 0.70 | no |
| 41–228 Th | 611 Th | 1.10 | no |
| 62–188 Th, nitrate | 500–700 Th | 1.5–2.2 | yes |

A set on 41–148 Th clears the check while the strong peaks reach no further than about 375 Th, the corrected set up to 674 Th, and a nitrate set on 62–188 Th up to 441 Th.
A fit flagged *extrapolated* is no worse inside its span: its error there is still the one it reports.
Where *extrapolated* is its only issue, it still lends its calibration to a neighbouring file in a mode without calibrants, and that file carries the issue ([Modes without calibrants](#modes-without-calibrants-a-calibration-transferred-from-neighbouring-files)).
The lasting fix is a calibrant higher up the axis, an ion in every file of the mode ([Choosing calibrants for a TOF](#choosing-calibrants-for-a-tof)).

A file fitted before Mascope recorded the count of its collection's lines, or the reach of its strong peaks, is not judged on that check; recalibrating the file records both.

A file stitched from several scan ranges is calibrated range by range, and each range fitted on calibrants of its own is checked against the bar on them, as well as the file as a whole.
A range fitted on a single calibrant (or on two isotopes of one ion) is corroborated by another range of the same file when that range is fitted on calibrants of two or more ions, clears the bar itself, and makes a correction within 2 ppm of the first range's.
The two ranges then read the same offset of the instrument's axis, where a single calibrant matched to the wrong peak would move its range tens of ppm away from the others.

A fit that misses the bar is still applied, since it is usually closer than the axis the instrument wrote, and the sample gets an amber badge whose tooltip gives the reasons.
What happens next is a server setting your administrator chooses, the [calibration quality gate](https://github.com/ultra-trace-systems/mascope/blob/master/docs/maintaining.md#calibration-quality-gate):

- *warn* (the default): the sample is matched and assigned as usual. Treat its mass errors with care until the calibration is fixed.
- *enforce*: the sample is left out of matching and peak assignment until it is recalibrated, or until someone with the admin role in the instrument's workspace accepts the fit in the calibration dialog (**Accept and Apply**). An accepted fit is used downstream, and the sample keeps a warning badge saying so.

Usually the lasting fix is in the calibration collection: two calibrants that disagree by a couple of ppm need a third, so that three or more points from at least two ions are found across the mass range, and on a TOF from at least three ions.

TOF files arrive carrying the axis the acquisition software wrote.
Until a fit replaces it, that axis is unverified and the sample is not matched.
A file in a mode without a calibration collection takes its neighbours' calibration where it can ([Modes without calibrants](#modes-without-calibrants-a-calibration-transferred-from-neighbouring-files)).
If the ionization mode had no calibration collection when the files were uploaded, calibrate them from the batch menu once a collection is set.

## Choosing calibrants for a TOF

You choose a TOF mode's calibrants yourself, in its calibration collection.
These rules hold for any reagent chemistry and matrix.

### The rules

1. **Cover the m/z range you analyse.**
   The fit holds between its lowest and highest calibrant; past them the axis is extrapolated, and the error grows with the distance.
2. **Use ions present in every file of the mode.**
   For a reagent chemistry, that is usually the reagent ion and its clusters. A line that forms in some files only gives the fit a different span from file to file.
3. **Use ions that stand alone.**
   No other peak should sit within about one peak width, $m/R$ at resolving power $R$ ([Murray et al., 2013](https://doi.org/10.1351/PAC-REC-06-04-06)): two ions closer than that make one peak, and its centroid lies between them.
   That includes the ¹³C peak of a stronger ion about 1 Th below, which is about 1.1 % of that ion's height per carbon ([Meija et al., 2016](https://doi.org/10.1515/pac-2015-0503)).
4. **A compound brings one ion for each ionization mechanism of the mode.**
   Each of them is a calibrant line ([Candidate selection and matching](#candidate-selection-and-matching)). To add only one ion of a cluster, enter the cluster by its whole formula: C13H25NO2 for C10H16O2·C3H9N, or (C3H9N)2 for a propylamine dimer.
5. **Brightness is no reason to pick a line.**
   A line earns its place by reading the axis right in every file, not by its height.

### Confirm the set in the app

- Calibrate a few representative files of the mode and open the calibration dialog (click a sample's calibration badge, or **Recalibrate**). Most lines should be kept, and their residuals within a few ppm. No line should be off in the same direction file after file.
- The [verification](#verification) raises no issue on those files, *extrapolated* in particular.
- Once the set is in use, the instrument's **Calibration trend** ([Calibration trend of a TOF instrument](#calibration-trend-of-a-tof-instrument)) shows each line kept in every file, with a steady residual.

### Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| *Extrapolated* | The set stops below your peaks. | Add an ion higher up that is in every file. Until then, the axis past the top calibrant is not checked. |
| A line kept in some files and missing from others | It does not form in every file. | Remove it, or mark it an optional anchor ([Mark optional calibration anchors](../guides/target-collections.md#mark-optional-calibration-anchors)). |
| A line a few ppm off in the same direction in every file, while the others agree | Its peak is a blend with a neighbour or a ¹³C peak. | Replace it. |
| A line no file matches | The ion does not form in this mode. | Remove the compound, or enter the cluster by its whole formula. |
| **Not enough calibration peaks** | The files carry too few of the set's ions. | Add ions that are present in every file. |

## Calibration trend of a TOF instrument

One record says how one file was fitted. Read across an instrument's files, the records show what no single one does: a calibrant that starts to read off, an axis that drifts before the fit corrects it, and the times the calibrant collection changed.

To see it, open the **Raw files** tab, select a TOF instrument in the instrument selector, and click **Calibration trend** beside it. The dialog reads one polarity over a window of acquisition times, the last 90 days unless you choose 30 or 365, and draws one panel per measure on one time axis:

- **Acquisition axis offset**: how far off the acquisition software wrote the axis, in ppm: the signed mean, over the calibrant lines the fit kept, of each line's offset on that axis. A line's offset is the acquisition axis's m/z at the time-of-flight index where the fit puts the line's exact m/z, against that exact m/z. The record keeps the acquisition axis through every refit ([What a TOF record says](#what-a-tof-record-says)), so a refitted file reads the same offset as its first fit did, not the near-zero error of the axis the previous fit set. A record from before it kept the axis reads its lines' observed m/z, which is the acquisition axis's reading on a first fit only.
- **Mean residual after the fit**: the mean size of the kept lines' error under the fit, in ppm, as the quality bar reads it.
- **Lines kept of the lines matched**: how many calibrant lines the fit kept (filled), and how many it chose from (open). A cross at zero is a file whose calibration failed.
- **One panel per calibrant line**, by m/z: its residual under the fit in each file that lists it. A filled point is a line the fit kept, an open point one it left out as disagreeing with the others. The panel's title says in what share of the files the line was matched, and how many files that rests on: those whose record lists the lines its fit did not get (the missing lines of [What a TOF record says](#what-a-tof-record-says)). A line no file matched still has a panel, with its share and no points. A file fitted before records listed the missing lines is counted in neither, and a title shows no share where the window holds only such files.

A point's colour says which calibrant collection fitted the file, the first three collections each in a colour of their own and any further ones in grey. A dashed line through every panel marks a change of collection, numbered at the top and listed above the chart:

- **edited**: a new version of a collection was first fitted with: what it offers the fit changed, its compounds or the ions the mode's mechanisms make of them (the record's collection hash, [What a TOF record says](#what-a-tof-record-says));
- **first used**: a collection was first fitted with while files had been fitted with another before.

A change is placed at the time the first file was fitted with the new version, so refitting older files with a new version marks the day of the refit, not the day the oldest of them was acquired. A file fitted before records kept that time is placed at its acquisition time instead, which no fit of it precedes. A version some file acquired before the window was fitted with is not new, and the first collection on record is no change.

The time axis spans the window you chose, up to the time you asked for the trend, also where the files fill only part of it. A change dated outside the window, which only a clock difference can cause, is listed with its number and time and says **outside the window, not drawn**: the chart has no dashed line for it.

A file fitted before records listed their lines shows on the mean residual and the counts only, and the dialog says how many such files the window holds. A file still on the acquisition's axis, never fitted, is not shown and not counted.

### Busy instruments: medians per hour or day

A busy TOF instrument acquires 130 to 160 files a day, and points that many overlap until a panel is one solid band. So the trend sums files up in bins: per hour in a window of 30 days or fewer, per day in a longer one, and per collection, so that the day a collection changed has a bin in each colour. For each bin it takes the median and the first and third quartiles, each read linearly between the two values nearest it ([Hyndman and Fan, 1996](https://doi.org/10.1080/00031305.1996.10473566), their definition 7). The median is drawn as a line over a shaded band from the first quartile to the third, the middle half of the bin's files. Line and band break where three bins in a row or more have no file.

- **Up to 5,000 fitted or failed files** in the window, the dialog draws every file. A panel with more than 300 points draws the lines kept as small, faint points under the median line and its band. The lines left out stay open and opaque, as do the crosses of failed calibrations: they are the few.
- **More than 5,000 files**, the window is summed up on the server and the dialog draws the medians and bands alone, with a dot on each median. It says how many files they sum up. For a calibrant line, the median and quartiles are taken over every file that lists the line, kept or left out, and its hover says how many files list it and how many of those kept it. Its presence in the title is added up over the bins. The lines matched are a dashed median beside the lines kept, and a day or hour with failed calibrations has a cross at zero. Choose a shorter window to see each file.

A binned window reads at most 100,000 files, the latest; one that holds more says so. That is 20 months of the busiest instrument.

**Export CSV** downloads the window's files as a table, one row per calibrant line of each file, also where the chart shows bins: its acquisition time, name, status and collection version, the fit's counts and errors, and the line's ion, exact and observed m/z, offset on the acquisition axis, residual, signal-to-noise ratio and whether the fit kept it. A line the file's fit did not get has a row too, after the file's points, with its ion and exact m/z only. The last columns say whether the row's line is missing (`missing`) and whether the brightness cap left it out (`capped`), and give a point's two readings of [What sits beside a calibrant's peak](#what-sits-beside-a-calibrants-peak): the nearest peak's distance in FWHM and intensity ratio, and the ¹³C line below's distance in FWHM, intensity ratio, centroid shift in ppm and whether that shift is an upper bound. So a line's presence can be counted from `missing`, as the trend counts it. A record fitted before Mascope listed the lines a fit did not get leaves `missing` empty on all its rows, and one fitted before the readings leaves those empty. A file whose record lists no lines has one row. The table lists at most the latest 20,000 files of the window, and the dialog says so when the window holds more. If the download fails part way, the file ends, after its last whole file's rows, with a line that begins `# Mascope: this export stopped part way`. The rows above it are not the whole window; export it again. The SDK's `read_export_csv` refuses such a file.

The trend and its export are open to a guest of the instrument's acquisition workspace. A collection in a workspace you are not a member of is shown without its name, as is one deleted since: both read **Hidden or deleted collection**.

## Calibration status badge

The sample browser shows each sample's calibration outcome in the calibration column:

| Badge | Meaning |
|---|---|
| Green | Calibrated and verified. |
| Faint green | Calibration transferred from neighbouring fitted files of the instrument, for a mode without calibrants. Verified and matched; the tooltip says from how many files and how far away, and, where a neighbour's fit extrapolates, the span it was calibrated on and that the axis outside it is not checked. |
| Teal | Calibrated and verified, but the file's own axis was far off before calibration (acquisition drift). The data is fine; the instrument needs retuning. |
| Amber | Calibrated below the quality bar. Matched anyway (on a server that only warns), accepted by a workspace admin and used, or left out of matching - the tooltip says which, and why the fit missed the bar. |
| Amber | Calibrated on an older version of the calibration collection: its compounds changed since the file was fitted, or the mode now calibrates on another collection or with other ionization mechanisms. Recalibrate the batch to fit the file on the current calibrants. A fit already amber for its quality says this in its tooltip too. TOF fits only: their record names the collection version (the collection hash of [What a TOF record says](#what-a-tof-record-says)). |
| Red | Calibration failed; the sample is uncalibrated and not matched. |
| Grey | Not calibrated (a TOF file still on its acquisition axis), or not verified. |
| Faint grey | Calibration does not apply: no calibration collection, or a blank file. |

Click a badge to open the calibration dialog for that sample.
The sample table stays usable while the dialog is open. Click another sample's badge, or pick **Recalibrate** on another row, and the dialog moves to that sample: it drops the fit it showed and fits the new sample.
If **Apply Calibration** finds that the fit shown was made for another sample, it applies nothing: the dialog says so and fits the sample it is open on again.
For a transferred calibration the dialog says where it came from, what a neighbour that extrapolates leaves unchecked, and that a fit saved there replaces it.
