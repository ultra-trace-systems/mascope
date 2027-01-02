# TOF mass calibration

- **Status:** building
- **As of:** 2027-01-02
- **Tracked in:** [TOF mass calibration](https://linear.app/ultra-trace/project/tof-mass-calibration-8271ef05d142) (Linear, MAS-171 to MAS-197)
- **What:** TOF mass calibration across the analysed range: measure, fix calibrants, model, re-calibrate.

*The plan to give every TOF file a calibration that holds across the mass range it is analysed
over: measure each instrument, fix its calibrant sets, add a three-parameter model and coverage
checks to the calibration node, and re-calibrate the TOF data already stored. The work is tracked
in the Linear project
[TOF mass calibration](https://linear.app/ultra-trace/project/tof-mass-calibration-8271ef05d142);
this note is its record.*

**Status.** Milestone 0 (measure) is done: the assessment that started the project, the audit tool
and the fleet baseline (section 2). Of the calibrant sets (milestone 1), TOF H's has been corrected,
and TOF M's and site B's were measured and kept, TOF M's nitrate set under both models.
TOF H's nitrate files keep their stored fits: no refit on the site's node holds both ends of their
axis (MAS-948).
Site B's sets were screened at their low end too, and all five are kept (MAS-1676). Of the node's changes (milestone 2), the record that says what a fit was made on (MAS-182), the
three-parameter model (MAS-183) and the search that finds the calibrants however far the acquisition
axis drifts (MAS-951) are in; the rest are still to come. The node fits mode 2 but keeps mode 0 for
every file since MAS-1805, unless the instrument has a fixed exponent, which its fits then hold
(MAS-2006; section 3, "The fit"). How the existing data is re-calibrated is
decided (MAS-192, section 6), which stored files a refit can read is counted (MAS-193, section 6),
and the runner that refits them is built (MAS-195, section 6). Sites are named by letter and
instruments by neutral labels (TOF H, TOF M, B1–B3) throughout, as everywhere in this repository.

## 1. The problem

On 2026-10-19 an assessment of one customer TOF (site A, TOF H: positive-ion propylamine CIMS,
R ≈ 2,300–2,900 FWHM) followed up the customer's report that the instrument read low at higher
masses. 278 acquisitions from one week were refit offline from their own peak TOF indices with the
node's rules, and the same files were ingested on a test instance whose node reproduced the
offline fits to 0.01 ppm. A composition-free check measured the axis without trusting any single
identity: the offset of strong peaks from their nearest CcHhOo·C3H10N+ formula, whose members are
36.4 mDa apart.

- **The axis was 10–21 ppm low at 160–250 Th** while 40–150 Th held within ±5 ppm, and the error
  drifted over the week. The calibrant set (the bare reagent, C3H4, C3H9N, C3H8N2O, (C3H9N)2)
  stopped at 148 Th, so everything above was extrapolated.
- **The top calibrant was compromised.** C6H18N3O+ (148.144) sits 8 mDa from the ¹³C peak of
  C7H19N2O+ and read 4–5 ppm high. The listed (C3H9N)3H+ at 178 Th never forms, so the set only
  looked as if it reached 178 Th.
- **228 Th fixes it.** The customer's C10H16O2, seen as its C3H7NH3+ adduct (C13H26NO2+,
  228.1958), has S/N ≈ 90 in every file and is the only peak at its nominal mass. Anchoring on it
  centres the 200–250 Th family within about 3 ppm on every day (old set: 228 Th at −11.9 ppm
  median, the family at −11 ppm; corrected set: −2.4 and −3 ppm).
- **246 Th is not a calibrant.** The customer's C10H18O3 adduct (C13H28NO3+, 246.2064) merges with
  C9H14O4·C3H7NH3+ (246.170), 36 mDa away and unresolved at this resolution. It reads about 13 ppm
  low against the 228 Th axis and −4 to −19 ppm from day to day; 248 Th drifts by 35 ppm for the
  same reason.
- **A compound brings every ion of the mode.** Plain C10H16O2 in the collection also made its
  [M+H]+ (169.122) a calibrant, and a different peak sits 45 ppm from it in 95% of files. Entering
  the whole cluster as a formula (C13H25NO2) avoids the side ion.
- **The two-parameter model leaves a bow** even on a well-spread set: −8 ppm at 41–58 Th and +2 to
  +4 ppm at 100–150 Th. A three-parameter fit takes 41–58 Th to −4 ppm and the held-out RMS at
  86–147 Th from 2.5 to 2.1 ppm.

The old record looked healthy throughout: 6 points, a post-fit residual of 3–5 ppm, status `ok`.
Nothing in the record or the UI could show that the fit covered 41–148 Th of a file whose strong
peaks reached ~450 Th.

The same shape is on every TOF in the fleet (next section): calibrant sets end at 125–241 Th on
axes that reach 628–1,381 Th.

**Goal.** Every TOF file carries a calibration that holds across the mass range it is analysed
over; its record says what it was fitted on and how good it is; and existing data is re-calibrated
once the pipeline is updated.

## 2. The fleet on 2026-10-19

| Site | Instrument | Files (last 30 d) | Fitted by the node | Calibrant span vs axis |
| -- | -- | -- | -- | -- |
| A | TOF H, propylamine CIMS (+) | 957 (955) | all; corrected set from 10-17 on | 41–228 Th of 10–628 |
| A | TOF M, MION (−): nitrate, bromide/nitrate | 2,720 (1,070) | 2,693 | 46–188 / 62–241 Th of 10–998 |
| B | B1, APi (−): nitrate, bromide, ambient | 19,335 (3,974) | 5,630, since 2026-08-18 | 17–188 / 17–241 Th of ~950; ambient none |
| B | B2, MION (−): nitrate, bromide, ambient, zero | 19,482 (3,982) | 4,082, since 2026-08-18 | 62–188 (3 ions) / 62–241 Th of ~1,100; ambient, zero none |
| B | B3 (−): nitrate | 6,394 (722) | 1,488, since 2026-08-18 | 62–188 Th (3 ions) of ~1,385 |
| internal | five test TOFs | 2,167 (0) | none | legacy records |

- Before 2026-08-18, TOF files carry only the acquisition software's calibration (a record without
  a quality block): about 30,600 files on site B.
- Site B's ambient and zero modes have no calibrant collection: 3,400 files recorded `unfitted`
  since 2026-09-18, plus the older ones. Those raw axes are typically 90–130 ppm off (the median
  pre-fit error of the fitted files on the same instruments).
- The raw axes are far off before the node's fit everywhere: median pre-fit error 75 ppm on TOF M,
  93 on B1, 128 on B2, 21 on B3.
- The three-ion nitrate sets of B2 and B3 ((HNO3)n·NO3−, n = 0–2) leave no spare point: one bad
  match and the fit either fails or keeps the wrong one.
- The other sites run no TOF.
- **TOF H changed reagent** after this table (MAS-948). It ran propylamine (+) until 2026-10-28,
  then nothing, and has run nitrate (−) since 2026-11-10: 798 files to 11-17. Those files bind by
  their name's token to the site's nitrate mode, which names no instrument. Its collection (the
  bare reagent, HNO3, (HNO3)2, HNO2 and TFA) was set up for TOF M, and the mode is shared with TOF
  M's nitrate files through the same token. Everything this note says of TOF H before 2026-11-10
  is its propylamine mode.
- **TOF H's nitrate axis drifts.** Its median pre-fit error rose from 14 to 137 ppm a day over
  11-10 to 11-17, past the refine window the node matched in up to then (100 ppm). On v1.16.0, 314
  of those files were stored `poor` with a median post-fit of 18–23 ppm. The `ok` ones kept 3–4
  lines, unscreened by the few-lines bar that 1.17.0 brings
  ([#2776](https://github.com/ultra-trace-systems/mascope/issues/2776)). The data hold a good
  fit: the search that finds calibrants by the axis they agree on (MAS-951, section 3) fitted all
  814 nitrate files its read-only run found over the same days, median 5 lines. But every such
  refit keeps one end of the axis only, under any set and either model, so those files stay stored
  as they are and out of milestone 4's pass (milestone 1, MAS-1688).

A census of the stored records by kind (the input to re-calibration, section 6):

| Site | TOF files | Node-fitted (`ok`/`poor`, since 2026-08-18) | Legacy (no quality block) | Unfitted (no calibrants) |
| -- | -- | -- | -- | -- |
| B | 45,211 | 11,197 | 30,589 (from 2025-09) | 3,422 (since 2026-09-18) |
| A | 3,677 | 3,649 | 27 | 1 |
| internal | 2,167 | 0 | 2,167 | 0 |

The re-calibration readiness inventory of 2026-11-18 (milestone 4) is in section 6.

### The baseline on 2026-10-21

The audit tool on every TOF instrument and ionization mode of sites A and B (MAS-175). It ran
read-only on the sites, through the database's read-only role, with the audit code of develop at
`5bd66b2d1`. Per mode it read two runs: one file a day over the 60 days 2026-08-22 to 2026-10-20
(*sampled*), and every file of one recent day (*day*). That is 901 files.

- Errors are in ppm of the exact m/z, positive where the axis reads high. A cell gives the
  sampled run's median, then the day run's in parentheses.
- The fit read is the stored one: the axis the files carry.
- Modes are named by their reagent. The run names no modes, so B2's two ambient/zero modes are
  told apart only by order, and TOF M has a second nitrate mode of five files on one day.
- *Strong peaks* have S/N ≥ 20 and the mode's polarity. A band has them when the median file has
  five or more there.

**Each instrument and mode.** *Calibrant span*: the lowest and highest calibrant the node's refit
under the mode's collection kept (median file). *Raw axis*: the converter's axis before any fit,
read on the collection's and the cluster series' lines from 40 to 200 Th, as a range over the bands
and both runs. *Node fit error*: the stored record's mean absolute post-fit error, sampled / day.
*Refit = node fit*: the files whose refit lands within 0.01 ppm of the stored fit.

| Site | Instrument, mode | Files | Audited | Calibrant span | Axis to | Strong peaks to | Raw axis, 40–200 Th | Node fit error | Refit = node fit |
| -- | -- | --: | --: | -- | --: | -- | --: | --: | --: |
| A | TOF H, propylamine (+) | 1,186 | 10 / 142 | 41–228 | 628 | 200–300 | +5 to +20 | 3.8 / 3.4 | 3/10 / 138/140 |
| A | TOF M, bromide/nitrate | 1,469 | 23 / 48 | 62–241 | 998 | 700–1,000 | −81 to −77 | 0.6 / 0.5 | 23/23 / 48/48 |
| A | TOF M, nitrate | 1,022 | 9 / 111 | 46–188 | 998 | 700–1,000 | −71 to −63 | 2.3 / 2.9 | 9/9 / 110/111 |
| A | TOF M, nitrate, second mode | 5 | 1 / 5 | 62–176 | 998 | 200–300 | −78 to −73 | 0.6 / 1.0 | 1/1 / 5/5 |
| B | B1, nitrate | 2,702 | 58 / 48 | 62–125 | 950 | 300–500 | +60 to +91 | 3.5 / 3.4 | 56/58 / 48/48 |
| B | B1, bromide | 2,682 | 59 / 24 | 79–241 | 950 | 300–500 | +58 to +89 | 3.2 / 3.7 | 6/59 / 23/24 |
| B | B1, ambient | 2,679 | 1 / 0 | none | 950 | – | – | – / – | – / – |
| B | B2, nitrate | 1,984 | 60 / 34 | 62–188 | 1,099 | 500–700 | +99 to +134 | 0.7 / 0.8 | 59/59 / 34/34 |
| B | B2, bromide | 1,976 | 60 / 33 | 62–241 | 1,099 | 500–700 | +101 to +128 | 1.6 / 1.6 | 43/60 / 21/33 |
| B | B2, ambient/zero, first | 1,985 | 57 / 33 | none | 1,099 | 700–1,000 | +77 to +93 | – / – | – / – |
| B | B2, ambient/zero, second | 1,985 | 1 / 0 | none | 1,099 | 700–1,000 | – | – / – | – / – |
| B | B3, nitrate | 1,437 | 60 / 24 | 62–188 | 1,381 | 300–500 | −62 to −8 | 1.7 / 1.9 | 60/60 / 24/24 |

- B1's ambient mode and B2's second ambient/zero mode could not be read: the audit failed on every
  file but one with `ValueError` ([#2463](https://github.com/ultra-trace-systems/mascope/issues/2463)).
- The three ambient/zero modes have no fit. The audit of this baseline read their converter record
  as one, so it has no per-band error for them. It now counts such files as `unfitted` instead
  ([#2462](https://github.com/ultra-trace-systems/mascope/issues/2462)). Their raw axis is the axis
  they carry.
- Where the refit misses the node's fit, it mostly kept other points. Most misses are in the
  bromide modes of B1 and B2, 0.7–3.0 ppm apart over the calibrants (median per run). The rest
  are further apart: TOF H's sampled run by 17 ppm, as its set changed on 2026-10-17, inside the
  sampled window; two B1 nitrate files by 8 ppm; one TOF H file of the day by 9; one TOF M
  nitrate file by 35. Four misses are not another choice of points: the refit found other peaks
  in two B1 bromide files and one TOF H file, and did not fit one TOF H file of the day.

**Error per band on the calibrant and cluster lines.** The stored fit on every line the audit
matched: the mode's calibrants and the cluster series HSO4−·(H2SO4)n, NO3−·(HNO3)n and
Br−·(H2O)n, n = 0–4. Bands run up to the highest with strong peaks. ‡ marks lines above the top
calibrant that are a neighbour, not the ion (below).

| Instrument, mode | 40–100 | 100–150 | 150–200 | 200–300 | 300–500 | 500–700 | 700–1,000 |
| -- | --: | --: | --: | --: | --: | --: | --: |
| A TOF H, propylamine (+) | +0.6 (−6.0) | −2.7 (+3.6) | – (−2.0) | −15.1 (−2.4) |  |  |  |
| A TOF M, bromide/nitrate | −0.5 (−0.5) | −0.8 (−0.6) | −0.7 (−0.4) | +0.2 (+0.2) | +66.4‡ (–) | – | – |
| A TOF M, nitrate | −1.4 (−2.1) | +1.9 (+3.9) | −0.4 (−0.4) | – | – | – | – |
| A TOF M, nitrate, second mode | −0.1 (−0.5) | −0.3 (+0.4) | +0.6 (−1.2) | – |  |  |  |
| B B1, nitrate | +1.6 (−0.2) | +1.3 (+1.3) | +3.6 (–) | – | – |  |  |
| B B1, bromide | +2.0 (+3.4) | −6.9 (−6.8) | −3.0 (−4.3) | +3.9 (+2.3) | +95.2‡ (+95.7‡) |  |  |
| B B1, ambient | no fit |  |  |  |  |  |  |
| B B2, nitrate | +0.7 (+0.7) | −1.0 (−1.2) | +0.5 (+0.6) | – (+0.7) | – (+1.7) | – |  |
| B B2, bromide | +0.2 (+0.2) | −0.2 (−0.2) | +0.6 (+0.8) | +0.6 (+0.5) | +93.3‡ (+91.7‡) | – |  |
| B B2, ambient/zero, first | no fit |  |  |  |  |  |  |
| B B2, ambient/zero, second | no fit |  |  |  |  |  |  |
| B B3, nitrate | −1.5 (−1.7) | +2.5 (+2.8) | −1.2 (−1.3) | – | – |  |  |

**The family check.** The offset of strong peaks from the nearest CcHhOo member under the
reagent's mechanism, median [IQR], within ±30 ppm of a member. A flat distribution over that
window has an IQR of 30 ppm and says nothing.

| Instrument, mode | Family | 40–100 | 100–150 | 150–200 | 200–300 | 300–500 | 500–700 | 700–1,000 |
| -- | -- | --: | --: | --: | --: | --: | --: | --: |
| A TOF H, propylamine (+) | [M+C3H7NH3]+ | −3.1 [6] (+1.2 [9]) | −4.5 [16] (+2.1 [14]) | −2.7 [19] (−0.2 [20]) | −6.8 [25] (−2.3 [23]) |  |  |  |
| A TOF M, bromide/nitrate | [M+Br]- | – | +23.8 [23] (+17.9 [27]) | +11.8 [14] (+12.7 [33]) | +18.6 [25] (−1.8 [45]) | −3.5 [27] (−1.1 [28]) | −0.8 [17] (−1.2 [16]) | −0.2 [11] (+1.0 [13]) |
| A TOF M, nitrate | [M+NO3]- | – | −2.2 [2] (−1.9 [2]) | −3.5 [2] (−2.8 [2]) | −2.8 [2] (−1.7 [4]) | +0.5 [13] (+1.7 [20]) | +10.7 [28] (+5.8 [29]) | +19.4 [8] (+15.5 [27]) |
| A TOF M, nitrate, second mode | [M+NO3]- | – | – | – | −8.5 [21] (−9.0 [23]) |  |  |  |
| B B1, nitrate | [M+NO3]- | – | +2.0 [9] (+2.1 [11]) | +10.4 [8] (+9.9 [8]) | +16.2 [19] (+14.4 [35]) | −3.3 [19] (−5.4 [9]) |  |  |
| B B1, bromide | [M+Br]- | – | +17.1 [13] (+13.3 [23]) | +8.4 [13] (+9.0 [10]) | +15.7 [31] (+18.3 [27]) | −1.4 [26] (−1.5 [30]) |  |  |
| B B2, nitrate | [M+NO3]- | +7.0 [6] (+2.0 [9]) | +4.1 [8] (+3.0 [7]) | +1.2 [4] (+1.9 [7]) | +1.8 [5] (+0.8 [11]) | −2.1 [25] (−1.0 [29]) | −4.1 [14] (−4.4 [17]) |  |
| B B2, bromide | [M+Br]- | – | −10.4 [11] (−0.3 [12]) | +0.4 [7] (+0.1 [10]) | +1.4 [15] (−1.3 [23]) | −5.1 [17] (−2.1 [23]) | −4.9 [11] (−1.8 [15]) |  |
| B B3, nitrate | [M+NO3]- | – | +7.9 [7] (–) | +1.3 [12] (−2.4 [6]) | +7.9 [13] (+8.5 [18]) | +0.3 [30] (+2.3 [23]) |  |  |

**Each calibrant.** *Present*: the share of files whose refit matched it. *Kept*: the share of
fitted files whose fit kept it. *Residual*: its median error under the refit, or held out (\*)
where the fit never kept it. Sampled run, day run in parentheses.

<details><summary>Calibrants per instrument and mode</summary>

| Instrument, mode | Calibrant | Present | Kept | Residual |
| -- | -- | --: | --: | --: |
| A TOF H, propylamine (+) | C3H5+ 41.0 | 100% (99%) | 100% (88%) | −7.6 (−7.0) |
|  | C3H10N+ 60.1 | 100% (99%) | 100% (100%) | +1.3 (+0.5) |
|  | C6H14N+ 100.1 | 100% (99%) | 100% (100%) | +3.0 (+3.6) |
|  | C6H19N2+ 119.2 | 90% (99%) | 90% (96%) | +4.4 (+3.6) |
|  | C9H28N3+ 178.2 | – (4%) | – (2%) | – (−2.8) |
|  | C13H26NO2+ 228.2 | 100% (99%) | 100% (92%) | −2.5 (−2.4) |
|  | C16H35N2O2+ 287.3 | 10% (17%) | 10% (4%) | −4.7 (−10.0) |
|  | C16H35N2O2+ 288.3 | – (15%) | – (5%) | – (−1.4) |
| A TOF M, bromide/nitrate | NO3- 62.0 | 100% (100%) | 100% (100%) | +1.5 (+1.4) |
|  | Br- 78.9 | 100% (100%) | 100% (100%) | −0.6 (−0.5) |
|  | Br- 80.9 | 100% (100%) | 100% (100%) | −0.6 (−0.6) |
|  | BrNO3- 140.9 | 9% (–) | 0% (–) | +89.8* (–) |
|  | BrNO3- 142.9 | 17% (46%) | 0% (0%) | +85.5* (+53.5*) |
|  | Br2- 157.8 | 70% (100%) | 70% (100%) | +0.0 (−0.1) |
|  | Br2- 159.8 | 87% (98%) | 87% (98%) | −0.3 (−0.1) |
|  | Br2- 161.8 | 70% (48%) | 70% (48%) | −0.3 (−0.2) |
|  | Br3- 238.8 | 100% (100%) | 100% (100%) | +0.1 (+0.1) |
|  | Br3- 240.8 | 100% (100%) | 100% (100%) | +0.2 (+0.1) |
| A TOF M, nitrate | NO2- 46.0 | 100% (94%) | 100% (94%) | −0.6 (−0.8) |
|  | NO3- 62.0 | 100% (93%) | 100% (93%) | −1.9 (−2.8) |
|  | HN2O5- 109.0 | 44% (16%) | 0% (1%) | +36.2* (+9.2) |
|  | C2F3O2- 113.0 | 100% (98%) | 100% (98%) | +6.8 (+8.1) |
|  | HN2O6- 125.0 | 100% (100%) | 100% (99%) | −2.6 (−2.3) |
|  | C2HF3NO5- 176.0 | 100% (100%) | 100% (100%) | +0.2 (+0.5) |
|  | H2N3O9- 188.0 | 100% (95%) | 100% (95%) | −1.7 (−2.0) |
| A TOF M, nitrate, second mode | NO3- 62.0 | 100% (100%) | 100% (100%) | −1.0 (−1.5) |
|  | O3^N- 63.0 | 100% (100%) | 100% (100%) | +0.9 (+0.3) |
|  | C2F3O2- 113.0 | 100% (100%) | 100% (100%) | −0.3 (+1.5) |
|  | HNO6^N- 126.0 | 100% (100%) | 100% (100%) | +0.7 (+0.8) |
|  | C2HF3NO5- 176.0 | 100% (100%) | 100% (100%) | −0.2 (−1.1) |
| B B1, nitrate | NO3- 62.0 | 100% (100%) | 100% (100%) | +4.0 (+3.8) |
|  | H2NO4- 80.0 | 100% (100%) | 100% (100%) | −5.2 (−5.1) |
|  | HN2O6- 125.0 | 100% (100%) | 100% (100%) | +1.3 (+1.3) |
|  | H2N3O9- 188.0 | 9% (–) | 9% (–) | +3.6 (–) |
| B B1, bromide | Br- 78.9 | 100% (100%) | 100% (100%) | +4.9 (+4.2) |
|  | Br- 80.9 | 100% (100%) | 100% (100%) | +3.8 (+4.0) |
|  | BrH2O- 96.9 | 100% (100%) | 100% (100%) | −3.4 (−3.1) |
|  | BrH2O- 98.9 | 100% (100%) | 100% (100%) | −3.8 (−3.3) |
|  | Br2- 157.8 | 88% (79%) | 88% (79%) | −1.6 (−1.0) |
|  | Br2- 159.8 | 83% (75%) | 83% (75%) | −1.7 (−2.9) |
|  | Br2- 161.8 | 81% (96%) | 78% (96%) | −1.7 (−1.9) |
|  | Br3- 238.8 | 66% (83%) | 66% (83%) | +1.9 (+0.9) |
|  | Br3- 240.8 | 66% (88%) | 66% (88%) | +2.0 (+1.9) |
| B B2, nitrate | NO3- 62.0 | 98% (100%) | 100% (100%) | +0.6 (+0.7) |
|  | HN2O6- 125.0 | 98% (100%) | 100% (100%) | −1.0 (−1.2) |
|  | H2N3O9- 188.0 | 98% (100%) | 100% (100%) | +0.5 (+0.6) |
| B B2, bromide | NO3- 62.0 | 100% (100%) | 100% (100%) | +5.1 (+5.0) |
|  | Br- 78.9 | 100% (100%) | 100% (100%) | −1.8 (−2.0) |
|  | Br- 80.9 | 100% (100%) | 100% (100%) | −1.9 (−1.9) |
|  | BrHNO3- 141.9 | 100% (100%) | 100% (100%) | −0.9 (−0.7) |
|  | BrHNO3- 143.9 | 98% (100%) | 98% (100%) | −0.5 (−0.4) |
|  | Br2- 157.8 | 10% (12%) | 10% (12%) | −0.9 (−2.2) |
|  | Br2- 159.8 | 28% (33%) | 28% (33%) | −0.9 (−1.1) |
|  | Br2- 161.8 | 57% (45%) | 57% (45%) | −0.4 (−1.6) |
|  | Br3- 238.8 | 97% (100%) | 97% (100%) | +0.5 (+0.5) |
|  | Br3- 240.8 | 98% (100%) | 98% (100%) | +0.6 (+0.5) |
| B B3, nitrate | NO3- 62.0 | 100% (100%) | 100% (100%) | −1.5 (−1.7) |
|  | HN2O6- 125.0 | 100% (100%) | 100% (100%) | +2.5 (+2.8) |
|  | H2N3O9- 188.0 | 100% (100%) | 100% (100%) | −1.2 (−1.3) |

</details>

**What it shows.**

- **Inside its calibrant span every axis holds.** TOF M, B2 and B3 read within ±3 ppm on their
  calibrant and cluster lines, but for two calibrants listed below. B1 holds within ±8 ppm. Its
  bromide fit keeps Br− at +4 to +5 ppm and leaves Br−·(H2O)2–4 at −6 to −8 ppm: a bow like
  TOF H's. TOF H keeps the bow of section 1: 41 Th at −7 ppm, 100–119 Th at +3 to +4.
- **Every set stops at 125–241 Th; the strong peaks do not.** The axes reach 628–1,381 Th. Strong
  peaks reach the 200–300 Th band on TOF H, 300–500 on B1 and B3, 500–700 on B2 and 700–1,000 on
  TOF M. B1's nitrate set stops at 125 Th in practice: its 188 Th trimer is matched in 9% of the
  sampled files and in none of the day's.
- **Above the top calibrant, no matched line measures the axis.** In the bromide modes the cluster
  lines matched there read +67 to +95 ppm. They are neighbours.
  (HNO3)3·NO3− at 251 Th reads +67, +71 and +71 ppm in the bromide modes of TOF M, B1 and B2,
  whose raw axes and calibrants differ. Its IQR is 2–4 ppm on TOF M and B2, 15–18 on B1. It reads +0.7 ppm in B2's nitrate mode, where it is the
  ion (six files). HSO4−·H2SO4 at 195 Th reads −90 ppm on TOF M, between calibrants (Br2−, Br3−)
  that sit within 0.3 ppm.
- **The family check reads the axis to about 300 Th in the nitrate modes.** TOF M's nitrate axis
  holds at −1.7 to −3.5 ppm over 100–300 Th (IQR 2–4). B2's holds at +0.8 to +1.9 ppm over
  150–300 Th (IQR 4–11). B1's nitrate axis drifts above its 125 Th top calibrant: +10 ppm at
  150–200 Th (IQR 8) on both runs, +14 to +16 at 200–300 (IQR 19–35). B3 reads +8 ppm at
  200–300 Th on both runs (IQR 13–18). In the bromide modes the check disagrees with the
  calibrants below 300 Th: TOF M's [M+Br]− family reads +12 to +24 ppm where its calibrants read
  within 1 ppm. There it measures peaks that are not CHO·Br−.
- **Above 300 Th the family check is a hint at most.** Members of one nominal mass are 36.4 mDa
  apart, 36–120 ppm over 300–1,000 Th. An offset of a whole spacing reads as none, and the offsets
  spread widely (IQR 8–30 ppm). With that caveat: at 500–1,000 Th TOF M reads −1 to +1 ppm in its
  bromide/nitrate mode, whose set reaches 241 Th (IQR 11–17), and +6 to +19 ppm in its nitrate
  mode, whose set stops at 188 Th. Elsewhere above 300 Th the medians sit within ±6 ppm, with
  IQRs of 9–30 ppm.
- **The raw axes are far off and move.** Before the fit: TOF M −63 to −81 ppm, TOF H +5 to +20,
  B1 +58 to +91, B2 +99 to +134, B3 −8 to −62 (the table below).
  - Within a run, TOF M's axis is flat to within 6 ppm over 40–200 Th. TOF H, B1 and B2 vary by
    4–14 ppm across the three bands, with no shape in common.
  - B3's axis slopes: it rises by 28–32 ppm from 40–100 to 150–200 Th, in both runs. Its range
    above is that slope plus a day shift, not one offset.
  - B1, B2 and B3 read 22–30 ppm lower on the day than over the 60 days, in every band but one:
    B2's bromide mode at 150–200 Th reads 11 ppm lower.
  - B2's first ambient/zero mode has no fit, so its files carry the raw axis: +77 to +93 ppm.

  The raw axis per band, sampled run, day run in parentheses, in ppm. *Range within the run*: the
  highest band minus the lowest. A band needs five matched lines.

  | Instrument, mode | 40–100 | 100–150 | 150–200 | Range within the run |
  | -- | --: | --: | --: | --: |
  | A TOF H, propylamine (+) | +5 (+15) | +15 (+20) | – (+6) | 10 (14) |
  | A TOF M, bromide/nitrate | −79 (−77) | −80 (−79) | −81 (−80) | 2 (2) |
  | A TOF M, nitrate | −69 (−67) | −67 (−63) | −71 (−69) | 4 (6) |
  | A TOF M, nitrate, second mode | – (−73) | – (−76) | – (−78) | – (5) |
  | B B1, nitrate | +91 (+67) | +82 (+60) | +81 (–) | 10 (6) |
  | B B1, bromide | +89 (+62) | +83 (+58) | +85 (+61) | 6 (4) |
  | B B2, nitrate | +134 (+105) | +127 (+99) | +125 (+100) | 9 (6) |
  | B B2, bromide | +128 (+101) | +124 (+101) | +121 (+110) | 7 (10) |
  | B B2, ambient/zero, first | +87 (+77) | +93 (+83) | – (+81) | 6 (5) |
  | B B3, nitrate | −37 (−62) | −13 (−36) | −8 (−30) | 28 (32) |
- **Calibrants that do not work** (milestone 1):
  - BrNO3− in TOF M's bromide/nitrate set: matched in 9–46% of files, never kept, +54 to +90 ppm
    where matched.
  - HN2O5− (109 Th) in TOF M's nitrate set: matched in 16–44%, held out at +36 ppm.
  - TFA (C2F3O2−, 113 Th) in the same set: kept at +7 to +8 ppm while its neighbours sit within
    ±3 ppm. In TOF M's second nitrate mode it reads within ±1.5.
  - NO3− in B2's bromide set: kept at +5 ppm. Br2− there is matched in 10–57% of files.
  - (C3H9N)3H+ (178 Th) and C16H35N2O2+ (287 Th) in TOF H's set: matched in 4–17% of files.

**Against the brief's check.**

- *A reading in every band from 40 Th to the top band with strong peaks*: 9 of the 12 rows. The
  exceptions are the three ambient/zero modes. Above the top calibrant the reading is the family
  offset, which is ambiguous above 300 Th.
- *The day run within 1 ppm of the sampled run, per band*: on the calibrant and cluster lines, 20
  of 29 band cells. Every cell of TOF M's bromide/nitrate mode, B2 and B3 agrees. The misses:
  - TOF H in all three bands, by 6–13 ppm: the sampled run straddles the set change of
    2026-10-17.
  - B1 in four cells, by 1.3–1.9 ppm.
  - TOF M's nitrate modes in two cells, by 1.8–2.0 ppm.

  The family offsets agree in 14 of 39. With an IQR of 10–45 ppm their median moves by a few ppm
  between runs. Where it moves by 10–20 ppm (TOF M bromide/nitrate at 200–300 Th, B2 bromide at
  100–150), what changed is which peaks are there.

**Not measured.** An unambiguous reading of the axis above 300 Th on any instrument, where TOF M
and B2 have most of their strong peaks
([#2464](https://github.com/ultra-trace-systems/mascope/issues/2464)). The axes of B1's ambient
mode and of B2's second ambient/zero mode (#2463).

### Site B's calibrant sets on 2026-10-29

A screen of site B's five nitrate and bromide modes for calibrants above the top of their sets
(MAS-180). It ran read-only on the site, release v1.13.0, through the database's read-only role,
with the audit code of develop at `46e303c5e`. Per mode it read two files a day over the 60 days
2026-08-30 to 10-28 (*sampled*), every file of one recent day (*day*), and the files parked at
`calibration_failed`. That is 711 files.

- Each file was refit under its mode's collection, and under the collection with the passing
  candidates added, on the axis the file carries. On the day runs every refit reproduced the
  stored fit but one. Over the 60 days, 90 of B1 bromide's 102 and 28 of B2 bromide's 112 stored
  fits had kept other points; the numbers below are the refit's.
- Cells give the sampled run, then the day run in parentheses, in ppm.

**The rules.** A candidate passes when it passes all six, in each run:

- *presence*: all its lines on peaks of S/N ≥ 10 in at least 90% of the files;
- *stable*: the IQR of its offset over the files at most 3 ppm;
- *neighbour*: a peak of a tenth of its intensity within one FWHM in at most 10% of the files;
- *¹³C*: the ¹³C line of the peak 1 Da below moves its centroid by more than 1 ppm in at most 10%
  of the files;
- *side ion*: in at most 10% of the files does another ion of its compound read more than 3 ppm
  off while the 15 ppm rule would keep it;
- *agrees*: its median offset within 2 ppm, or its IQR, of the other passing candidates within a
  factor 1.5 in m/z; within 5 ppm of the axis where there are fewer than two of those.

The candidates were the CcHhOo members under each mechanism of the mode in at least half the
sampled files, from 150 Th up, and named ions: HSO4−·(H2SO4)n, n = 0–3; HSO4−·HNO3 and
(HNO3)3·NO3− (251 Th) in the nitrate modes; Br3−, Br−·(H2O)n, n = 1–4, Br−·HNO3 and Br−·H2SO4 in
the bromide modes.

**No ion above a set's top calibrant passes, in any mode.** All five sets stay as they are, on the
plan owner's word (MAS-584).

- HSO4−·(H2SO4)n are absent on all three instruments. HSO4− itself is in 0–9% of the files, and
  in 67% of B2 nitrate's, where it reads +7 ppm with an IQR of 12.
- (HNO3)3·NO3− (251 Th) and Br−·H2SO4 (179 Th) are absent, or in at most 3% of the sampled files.
  On the day the 251 Th line is in 15% of B2 nitrate's files, at +4.6 ppm with an IQR of 16, and
  in 4% of B3's. Where a line is matched at 251 Th in the bromide modes it reads +70 ppm: a
  neighbour, as in the baseline.
- Br3− (241 Th) already tops both bromide sets, and Br−·HNO3 is already in B2's.
- Above the top only CHO members are left. None passes on B1 or B3. On B2 nitrate four pass, at
  164–234 Th, and they fail on new files (below).

| Instrument, mode | Calibrant span, Th (points) | Strong peaks to | Its calibrants | Passes above the top |
| -- | -- | --: | -- | -- |
| B1, bromide | 79–241 (8) | 500 | −3.4 to +4.2; Br−·(H2O)2–4 −6 to −7, held out | none |
| B1, nitrate | 62–125 (3) | 500 | −5.1 to +3.9 | none |
| B2, bromide | 62–241 (8–10) | 700 | within ±2 from 79 Th; NO3− +5.2 | none; Br−·H2O, inside the span |
| B2, nitrate | 62–188 (3) | 700 | −1.1 to +0.6 | four CHO adducts, 164–234 Th |
| B3, nitrate | 62–188 (3) | 500 | −1.5 to +2.5 | none |

- **B1 bromide.** An ion reads the mean of its isotope lines. Br− reads +4.2 (+4.1), Br−·H2O
  −3.4 (−3.2), Br2− −1.6 (−1.9), Br3− +2.2 (+1.4). Br−·(H2O)2–4 at 115–151 Th, held out, read −6
  to −7. That bow is the two-parameter model's (MAS-183), not the set's. Br−·(H2O)2–4 are in
  94–100% of the files but lie below the top. Seven CHO members are in 51–86% of the files. The
  bromide adducts among them, at 205–259 Th, read +19 to +24 ppm: they are other ions.
- **B1 nitrate.** NO3− reads +3.9, H2NO4− −5.1, HN2O6− +1.3. The 188 Th trimer is kept in 12% of
  the sampled files and in none of the day's 48. The mode's 23 CHO members read −21 to +21, with
  IQRs of 5–16. Most NO3− adducts read high and most [M−H]− ions low, so they are no yardstick.
- **B2 bromide.** Everything from 79 to 241 Th reads within ±2; NO3− reads +5.2 at 62 Th. Br−·H2O
  (97 Th) passes every rule (below). No CHO member passes.
- **B2 nitrate.** The three ions read +0.6, −1.1 and +0.5. Held out, NO3− adducts at 164–234 Th
  read +0.8 to +1.9 (+1.1 to +2.1). Ions at 248–294 Th that miss a rule read +0.9 to +4.2 (−4.4
  to +5.5, IQR up to 14), so they are no yardstick. Today's set holds the axis within ±2.1 ppm to
  234 Th, and nothing reads it above.
- **B3 nitrate.** −1.5, +2.5 and −1.2. Nothing passes. The strongest NO3− adducts at 224–260 Th
  read +5 to +11 on the day, while their [M−H]− ions at 161–197 Th read −8 to −1: the pairs
  disagree.

**How a new file is calibrated.** Each file was also calibrated as the pipeline then calibrated a
new one: from the converter's axis, in up to seven attempts that double the tolerance and widen the
refine window (15/100 ppm first, 240/241 on the fifth), judged by the quality bar. Node version 3
(MAS-951) finds the calibrants of an axis that far off at the first attempt, and since MAS-1765 the
pipeline makes no other on a TOF file (section 6, *The dry run*). *Converter's
axis*: its median offset before any fit. *Attempt*: the attempt that fits, under today's set, as
counts of files.

| Instrument, mode | Converter's axis, ppm | Attempt that fits | Clears the bar | Kept another peak |
| -- | --: | -- | -- | -- |
| B1, bromide | +88 (+60) | 1 in 83, 4 in 19 of 102 (1) | all | 10 of 102 (1 of 24) |
| B1, nitrate | +87 (+61) | 1 in 52, 4–5 in 50 of 102 (1) | all | none |
| B2, bromide | +127 (+172) | 4–5 in 101 of 112 (5) | all | none |
| B2, nitrate | +128 (+170) | 4–5 in 105 of 110 (5) | all; 2 of 112 have too few calibrant peaks | none |
| B3, nitrate | −15 (−10) | 1 (1) | all | none |

- B2's axis is further off than the first attempt's 100 ppm window in 101–103 of the 112 sampled
  files, and in every file of the day. So a new B2 file is calibrated at a tolerance of 120 to
  240 ppm. The site's records agree: 67% of B2 bromide's and 82% of B2 nitrate's fits in the
  window were made at 240 ppm.
- Today's sets still land exactly on B2, because their ions have no neighbour inside those
  windows.

**B2 nitrate, the rules' proposal.** Four compounds: C3H4O4, C4H6O3, C7H10O4 and C8H12O4. Their
NO3− adducts at 164–234 Th are in 91–100% of the files, with an IQR of 2.5 ppm at most. Refit on
the axis the files carry, the set keeps 8–11 points to 234 Th and moves the 200–300 Th band from
+1.8 (+2.2) to +0.4 (+0.3) ppm.

- **It fails on new files.** On the day, all 33 files were fitted on the first attempt, on wrong
  peaks between 157 and 234 Th, 233 ppm off, and every one cleared the quality bar. Over the 60
  days, 20 of 111 files kept a wrong peak, and the bar flagged 13
  ([#2776](https://github.com/ultra-trace-systems/mascope/issues/2776)).
- On the day, the compounds' [M−H]− ions at 101–171 Th are kept off the axis in 18–70% of the
  files: a compound brings an ion for every mechanism of the mode (MAS-186).
- **The lean pair**, C3H4O4 and C7H10O4 (6–7 points to 220 Th), lands where it should. It gains up
  to 1.3 ppm at 200–300 Th but costs 0.8–1.3 ppm at NO3−, and 6 of the day's 33 files and 4 of
  111 sampled miss the bar (`residual`).
- B2's and B3's nitrate collections hold the same three compounds, and each is used by two modes:
  most likely they are one collection. An edit for B2 would reach B3, where these ions fail the
  rules.

**B2 bromide, H2O.** It adds Br−·H2O at 97 and 99 Th, inside the span. It is in every file at +0.1
to +0.2 ppm (IQR at most 1.0) and passes every rule in both runs, taking the fit from 8 to 10
points (10 to 12 on the day). New files fit on the same attempts, all clear the bar and none keeps
another peak. No line moves by more than 0.1 ppm, so it was not added.

**The parked files.** 954 B2 files are at `calibration_failed`, from 2026-09-24 to 10-24, B2's
last file (804 at the baseline's count).

- 950 are in one ambient/zero mode and 4 in the other. Each has the same reason: the mode has no
  calibration collection. The file keeps the converter's record, and the pipeline matches no file
  on that.
- B2's nitrate and bromide modes have no parked file, so no set changes the count. All 954 stay
  parked until calibration transfer (MAS-187) gives them a neighbouring fit, as MAS-178 chose for
  multi-scheme instruments.
- B1 has two: one in its ambient mode, for the same reason, and one nitrate file with too few
  calibrant peaks under every set.

**Against the brief's check.**

- *Each band up to the highest with strong peaks within ±5 ppm*: no set can meet it. No mode has a
  reading above its top calibrant but B2 nitrate, which holds within ±2.1 ppm to 234 Th on
  held-out ions. Inside its span B1 bromide misses ±5 ppm by the model's bow (MAS-183). Elsewhere
  only two calibrants sit just outside: H2NO4− on B1 nitrate at −5.1 and NO3− on B2 bromide at
  +5.2.
- *The `calibration_failed` count on B2's new files drops to its explained remainder*: all 954 are
  explained, and none is in a mode a set calibrates (MAS-187).

**Not measured.** A reading of the axis above the top calibrant on B1, B3 and B2 bromide, and
above 234 Th on B2 nitrate. Why most files of B2's other ambient/zero mode, and of B1's, end
`done`: the screen reads no file of a mode without a collection.

### The quality bar on site files on 2026-11-23

The stored record of every TOF file of both sites from 2026-10-24 to 11-22, judged by two bars:
develop's at `03cf94af2`, and the one MAS-189 sets (section 4, "3 · Keep it right"). It ran
read-only on the sites, releases v1.16.0 and v1.16.1, through the database's read-only role, with
the app's own bar code carried in the job (MAS-189). It refit nothing. Each file's record was
judged as it is stored, with the reach of its strong peaks read from its peak store as the app
reads it.

- *Judged*: files whose record is a fit with a quality block. Every one is a mode-0 fit: no site
  release fits mode 2 yet.
- No record of these releases keeps the collection's line count, so the kept-line share is not
  judged. Records from before MAS-182 keep no span and are not judged on coverage: all of TOF H's
  propylamine files, 508 of TOF M's, 130 of B3's and 15 of B2's.
- *Two ions*: fits on three points or more from two ions, flagged by this bar's ion floor. No fit
  kept fewer than three points, so the point floors flag nothing.
- *Past 1.25 widths*: files flagged `extrapolated`, of those judged on coverage.
- *Develop's bar*, *this bar*: files flagged by each bar as a whole.

| Site | Instrument, mode | Files | Days | Judged | Post-fit error, ppm, median (q90) | > 10 ppm | > 7 ppm | Two ions | Past 1.25 widths | Develop's bar | This bar | Only this bar |
| -- | -- | --: | --: | --: | --: | --: | --: | --: | --: | --: | --: | --: |
| A | TOF H, propylamine (+) | 641 | 5 | 631 | 3.5 (7.0) | 13 | 64 | 2 | – | 13 | 65 | 52 |
| A | TOF H, nitrate (−) | 814 | 8 | 814 | 9.3 (19.7) | 356 | 502 | 0 | 479 of 814 | 612 | 675 | 63 |
| A | TOF M, nitrate (−) | 1,393 | 14 | 1,393 | 1.5 (2.7) | 0 | 0 | 0 | 884 of 885 | 884 | 884 | 0 |
| B | B1, nitrate (−) | 1,466 | 24 | 1,466 | 5.3 (6.4) | 3 | 60 | 0 | 910 of 1,466 | 913 | 960 | 47 |
| B | B1, bromide (−) | 1,446 | 24 | 1,446 | 2.1 (3.6) | 20 | 48 | 492 | 1,446 of 1,446 | 1,446 | 1,446 | 0 |
| B | B1, ambient | 1,459 | 24 | 0 | unfitted |  |  |  |  |  |  |  |
| B | B2, bromide (−) | 10 | 2 | 9 | 2.8 (3.7) | 0 | 0 | 0 | 0 of 1 | 0 | 0 | 0 |
| B | B2, nitrate (−) | 8 | 2 | 8 | 0.8 (1.0) | 0 | 0 | 0 | 0 of 1 | 0 | 0 | 0 |
| B | B2, ambient/zero, both | 16 | 1 | 0 | unfitted |  |  |  |  |  |  |  |
| B | B3, nitrate (−) | 668 | 29 | 667 | 1.8 (2.2) | 0 | 0 | 0 | 515 of 537 | 515 | 515 | 0 |

The job numbers instruments and modes by file count; they are named here by polarity, span and
ion count. TOF M's bromide/nitrate mode had no files in the window, and B2 only 34 on two days.
Of the 6,434 judged files, develop's bar flags 4,383 (68%) and this one 4,545 (71%).

Each threshold at other values, files above each:

| Instrument, mode | Judged | > 4 ppm | > 5 | > 6 | > 7 | > 8 | > 10 |
| -- | --: | --: | --: | --: | --: | --: | --: |
| A TOF H, propylamine (+) | 631 | 260 | 185 | 116 | 64 | 28 | 13 |
| A TOF H, nitrate (−) | 814 | 632 | 562 | 524 | 502 | 471 | 356 |
| A TOF M, nitrate (−) | 1,393 | 16 | 3 | 1 | 0 | 0 | 0 |
| B B1, nitrate (−) | 1,466 | 1,367 | 945 | 256 | 60 | 19 | 3 |
| B B1, bromide (−) | 1,446 | 118 | 87 | 63 | 48 | 36 | 20 |

| Instrument, mode | Judged on coverage | Strong peaks to, median | > 1.0 widths | > 1.25 | > 1.5 | > 2.0 |
| -- | --: | --: | --: | --: | --: | --: |
| A TOF H, nitrate (−) | 814 | 462 Th | 721 | 479 | 180 | 77 |
| A TOF M, nitrate (−) | 885 | 664 Th | 884 | 884 | 874 | 211 |
| B B1, nitrate (−) | 1,466 | 450 Th | 923 | 910 | 593 | 158 |
| B B1, bromide (−) | 1,446 | 707 Th | 1,446 | 1,446 | 1,437 | 1,365 |
| B B3, nitrate (−) | 537 | 764 Th | 534 | 515 | 454 | 339 |

B3 reads nothing over 4 ppm. B2 reads nothing over 4 ppm and has one file past 1 width.

**TOF H's two sets.** Every propylamine file of the 90 days from 2026-08-25, judged by this bar
with each set's span in place of the record's: 2,241 judged files on 18 days, 09-24 to 10-28.
The rest of each record is its own, so the residual and ion issues are the stored fit's.

| Span | Past the top, median (max) | `extrapolated` | Flagged |
| -- | --: | --: | --: |
| Corrected, 41–228 Th | 0.21 (1.14) | 0 | 173: residual 171, ions 3 |
| Old, 41–148 Th | 0.82 (2.23) | 1,080 | 1,093 |

- The corrected set raises no coverage issue: on no file do the strong peaks reach past 1.14
  widths.
- The old set raises it on 1,080 files (48%), those whose strong peaks reach past 375 Th: up to
  625 Th, 2.23 widths past. On the rest the peaks end lower: their median file is the 26th
  percentile of all files, just past the quartile at 0.77 widths, 276 Th. The table's 0.82 widths,
  286 Th, is the median of all 2,241.

**What it shows.**

- **No threshold moves.** None flags most files of a mode whose fits the baseline shows to be
  right.
- **7 ppm** adds 52 of TOF H's propylamine files (8%), 47 of B1's nitrate files (3%) and 63 of
  TOF H's nitrate files to what develop's bar flags. Nothing else.
  - TOF H's nitrate mode is not in the baseline. Its fits read 9.3 ppm at the median and 18 ppm
    at the upper quartile, where every other nitrate mode reads 0.8–5.3 ppm. Develop's 10 ppm
    already flags 44% of them: these fits are off, whatever the bar.
  - TOF H's propylamine fits spread wider than in the baseline: an upper quartile of 5.3 ppm
    against about 4.2. They are mode-0 fits, and MAS-183's check keeps mode 2 on most of TOF H's
    files once a release fits it.
  - B1's nitrate fits read higher than in the baseline: a median of 5.3 ppm against 3.5. 4% of
    them are over 7 ppm, 1% over 8.
- **The ion floor** flags 492 of B1's bromide fits (34%), which keep two ions, and two of TOF H's.
  Every one of those B1 fits is flagged `extrapolated` already, so the mode's verdict does not
  change.
- **The coverage check** flags most files of five modes: 59% of TOF H's nitrate files, 62% of
  B1's, 96% of B3's, all but one of TOF M's, and all of B1's bromide files.
  The baseline reads these axes off past their top calibrant: B1 nitrate +10 to +16 ppm at
  150–300 Th, B3 +8 at 200–300 Th, TOF M nitrate +6 to +19 at 500–1,000 Th. So it flags the short
  sets of milestone 1, not a strict threshold. At 2 widths it would still flag 94% of B1's bromide
  files and 63% of B3's. And TOF H's corrected set raises nothing only under a threshold above
  1.14 widths: 1.25 is the tightest value counted that clears it.
- **Enforcing the TOF bar now would leave most files out.** Under `enforce`, 63–100% of the files
  of five modes would leave matching, mostly for coverage, until their sets reach higher
  (milestone 1).
- **A calibration transfer (MAS-187) took only fits that clear the bar as its sources.** So B1's
  ambient files could draw on 35% of its nitrate fits under this bar, 38% under develop's, and on
  none of its bromide fits
  ([#3512](https://github.com/ultra-trace-systems/mascope/issues/3512)). Since MAS-1196 a fit
  flagged `extrapolated` and nothing else lends too, and the transferred record carries the issue
  (section 5): 1,406 of B1's 1,466 nitrate fits, and between 906 and 954 of its 1,446 bromide fits.

**Not measured.** The kept-line share, and the floors of mode 2, on site files: no site release
records either. Coverage on TOF H's propylamine records of the 30 days, which keep no span. How
many of TOF H's residual flags a mode-2 refit would clear.

## 3. How TOF calibration works today

The node is `TofCalibrationHandler` in
[`calibration_mz_fit.py`](../../server/backend/src/mascope_backend/api/controllers/calibration/lib/calibration_mz_fit.py);
the model is [`mascope_tofwerk.calibration`](../../libraries/tofwerk/src/mascope_tofwerk/calibration.py);
the record, the quality verdict and apply are in
[`calibration_controller.py`](../../server/backend/src/mascope_backend/api/controllers/calibration/calibration_controller.py);
the constants are in
[`config.py`](../../server/backend/src/mascope_backend/api/models/calibration/config.py)
(`calibration_config`). The user-facing description is
[`docs/user/how-it-works/calibration.md`](../user/how-it-works/calibration.md).

### Matching

The matching steps and their constants - the 0.15 abundance floor, S/N >= 10, the 500 ppm
search window searched within 250 ppm first, the FWHM overlap drop within 100 ppm, eight candidates
a line, the consensus in TOF space, one reading per peak, three points at least - are in
[calibration.md](../user/how-it-works/calibration.md#how-a-tof-files-calibrants-are-found).
In the code: `DEFAULT_ISOTOPE_ABUNDANCE_MIN`; `load_peak_data` and `drop_bad_peaks` (weak and
satellite peaks out); `TOF_SNR_THRESHOLD`; `TOF_SEARCH_WINDOW_PPM`, `TOF_SEARCH_NEAR_WINDOW_PPM`,
`TOF_SEARCH_NEAR_MIN_IONS` and `TOF_SEARCH_CANDIDATES`;
`_remove_overlapping_mzs` and `TOF_OVERLAP_REACH_PPM` (the Orbitrap's local-dominance guard is
off for TOF);
`TofCalibrationHandler._match_isotopes` and `tof_calibrant_search`; `_one_reading_per_peak`.

Up to node version 2, each line took the most intense peak within the 100 ppm refine window of
where the file's axis put it (`_match_max_in_range`, still the Orbitrap's). The acquisition axis
drifts further than that: TOF H on nitrate ran 14 to 137 ppm off over a week (MAS-948), and a raw
axis past the window lost its lines and fitted neighbours that agreed (#2776, which the 40 % line
share of the quality bar catches but cannot recover). Since version 3 (MAS-951) the node does not
trust the acquisition axis to find the calibrants:

- **Candidates.** The eight most intense peaks within 500 ppm of where the file's axis puts each
  line at the abundance floor or above, after the S/N and overlap filters. 500 ppm is twice the
  largest drift seen on the fleet (about 245 ppm on one TOF, MAS-640). A wider window reaches more
  axes that weak peaks agree on by chance, and a collection of many ions offers more of them: on the
  corpus's densest TOF file (2,558 peaks of S/N 10 or more; 13 lines of six ions, bromide and
  nitrate) the right axis holds three ions, NO3- and both lines of Br- and one of Br3- within 3 ppm.
  At 2,000 ppm, the window MAS-951's feasibility check used, an axis 1,200 ppm off held five ions
  within 15 ppm, one weak line each; at 1,000 ppm one held four. At 500 ppm the right axis wins,
  and with its peaks taken away the best other holds two. Each fitted corpus file, its axis read 150
  ppm either way or 300 ppm high, still fits as it did. On those files every line the node keeps is
  the most intense peak within 2,000 ppm, and that window holds 1 to 5 peaks of S/N 10 or more, so
  eight is room, not a cut. A file whose axis is further off than 500 ppm has none of its
  calibrants among the candidates. On a sparse spectrum it finds too few lines and ends in "Not
  enough calibration peaks". On a dense one, three or more ions can still agree on an axis by
  chance, as the 380 to 475 ppm fits below did, and the file is fitted on peaks that are not its
  calibrants: #2776's failure, further out, which the 40 % line share may flag but need not. The
  drift warning of the files before it will have flagged either.
- **Within 250 ppm first.** The search runs on the candidates within 250 ppm
  (`TOF_SEARCH_NEAR_WINDOW_PPM`, the fleet's largest drift) and takes the axis it finds there when
  at least three ions agree on it (`TOF_SEARCH_NEAR_MIN_IONS`: two ions always make an axis). Only
  when fewer do does it run on the candidates within 500 ppm, and it takes that axis only when it
  holds more ions. Searched within 500 ppm at once, TOF H's 814 November nitrate files (MAS-951's
  prod job, version 3) gave 14 fits more than 200 ppm from the stored fit. Five of them, on days 1,
  2 and 6, took peaks 380 to 475 ppm off, where the best axis within 250 ppm held as many ions
  (four files) or one fewer (one); on days 1 and 2 its lines were 5 to 50 times brighter. Within
  250 ppm those five fit 2 to 44 ppm from the stored fit, as most files of their day did, and the
  bar of 4 lines at 7 ppm is met in 753 files against 755: the two it loses are two of the five.
  806 files take the same peaks either way. Two files on day 5, whose stored fits are `poor`,
  change axis: within 500 ppm they took NO2-, NO3-, TFA and HNO3.NO3- 490 ppm from the stored fit,
  within 250 ppm TFA, HNO3.NO3- and the two upper lines 180 ppm from it; which is right, the job
  cannot say. Seven others, one on day 1 and six on day 6, sit 204 to 226 ppm from the stored fit
  either way. The limit: a file whose axis is further off than 250 ppm is found on its calibrants
  only where fewer than three ions agree within 250 ppm, and on a spectrum as dense as TOF H's three
  may by chance. The five corpus files whose candidates were captured, their axis read up to 450
  ppm either way, still fit as they do: with their axis past 250 ppm, no three ions agree within it.
- **Hypotheses.** Every two candidates of two ions give a mode-0 axis; one whose p1 is more than
  1 % from the file's own (`TOF_SEARCH_P1_PRIOR`, fitted through the candidates' stored m/z) is
  dropped. Each is refitted once by least squares to the lines it holds within the residual
  tolerance.
- **Score.** Since version 4 (MAS-1810), ions with a candidate within the tolerance that no
  other line of the ion contradicts (below); then ions with any candidate within the tolerance;
  then ions within a third of it (`TOF_SEARCH_TIGHT_SHARE`, 5 ppm), then the summed intensity of
  the lines held, then the smaller mean residual. Version 3 began at the second key.
- **Contradicted candidates.** A candidate is contradicted when another line of its ion, at the
  abundance floor or above, should be visible and is not: its S/N times the other line's
  abundance over its own line's is at least the S/N gate (`TOF_SNR_THRESHOLD`, the fit's
  `snr_threshold`), and no peak the search was given lies within the residual tolerance of the
  same ppm offset from the other line, on the file's axis (`tof_calibrant_search.contradicted`).
  An ion offered with one line is never contradicted, so a set of single-line ions, the nitrate
  ones, is searched as by version 3. The two limits are the fit's own; the rule adds none. It was
  made for B1 bromide: from 31 October to 7 December, with Br2- and Br3- all but gone and Br- and
  BrH2O- thousands of times brighter, faint peaks in the Br2- and Br3- windows agreed with Br- on
  an axis of their own, three ions in the 500 ppm window, where the right axis held Br- and
  BrH2O-, two. B1's `recalibrate_tof` dry run on v1.18.2 gave 140 of 9,008 bromide fits that moved
  the axis by more than 200 ppm at 300 to 500 Th, and 65 that moved it by 50 to 200 ppm. Run on the
  same files, read-only: of 553 files over six days from 17 November, 106 took a wrong axis (one
  that leaves out Br- or BrH2O-) under version 3 and 12 under this rule, and none of the 447 right
  fits changed; on two normal days in July, 95 files, none changed. The 12 keep their version-3 fit:
  their Br3- or Br2- candidates' lines agree by chance. Dropping contradicted candidates outright
  left 2 wrong files of the 106, but on a normal day it moved 23 of 48 fits by more than 5 ppm at
  400 Th, and the fits below the quality bar rose from 13 to 37: it takes real calibrants away. So
  a contradicted candidate only counts for less, and is still taken on the axis that wins.
- **The windows count differently.** The 250 ppm window is settled when its winner holds
  `TOF_SEARCH_NEAR_MIN_IONS` ions counted as version 3 counted them, contradicted ones included;
  the 500 ppm winner replaces it only when it holds more uncontradicted ions. Counting only the
  uncontradicted ions in the first rule broke a right fit: an axis holding Br-, BrH2O- and a
  contradicted Br2- no longer settled the 250 ppm window, and a wrong axis 406 ppm away won the
  wider one. With no candidate contradicted, both rules are version 3's.
- **Matches.** Each line takes its most intense candidate within the tolerance of the winner,
  contradicted or not; the selection, the model choice and the quality bar are unchanged. One
  ion, or no hypothesis, ends in "Not enough calibration peaks". A fit on Br- and BrH2O- alone
  rests on two ions and is `poor` with an `ions` issue, as it should be.
- **No reagent rule.** A hypothesis need not hold the reagent ion: the collection marks none, and a
  reagent line further than the tolerance from the axis the other ions agree on would be dropped by
  the residual rule anyway. In the feasibility check behind MAS-951, one TOF H file's winning axis
  held five lines of the upper set and left NO2- and NO3- out; that is the axis the most lines agree
  on, which a reagent rule would have traded for one holding fewer. Version 4's contradiction rule
  is no reagent rule either: it weighs every ion's candidates by the ion's own lines, and counts Br-
  as it counts Br3-.
- **The overlap drop looks 100 ppm.** It drops two peaks closer than one FWHM, which on a TOF is
  110 to about 430 ppm. Up to version 2 it only saw the peaks inside the 100 ppm refine window, so a
  neighbour further off never cost a calibrant. Over the 500 ppm search window it would have: on the
  corpus the propylamine TOF H file lost its 287 Th line to a neighbour 273 ppm off, and on TOF H's
  first November nitrate day the search kept TFA in 22 fits of 67 where the window had kept it in
  33. So on a TOF it looks for the neighbour no further than 100 ppm (`TOF_OVERLAP_REACH_PPM`),
  as far as it ever did; the audit's version-2 reproduction looks a whole FWHM, as that node did.

The pre-fit error (`pre_fit_mz_error_ppm`) and the acquisition-drift warning are still measured
against the file's own axis. The calibration audit subclasses the handler and searches the same
way; it matches within the refine window where it reproduces a record of node version 2 or older,
and for the cluster series, whose error under each fit is what it reads them for, and it searches
without marking contradicted candidates where it reproduces a record of version 3.

A peak that sits beside an unresolved neighbour, or a ¹³C line closer than the overlap test
catches, is matched like any other: nothing at this stage tells a clean calibrant from a
compromised one.

### The fit

`mz_calibrate` fits Tofwerk's mode 0, `i = p1·√m + p2`, where `i` is the TOF sample index: a
`scipy.optimize.least_squares` fit (trust-region, soft-L1 loss) started from the linear
least-squares solution of `i` against `√m`. The record is `{"mode": 0, "par": [p1, p2]}`.
`tof_to_mass` evaluates modes 0–5, so a record in any of them applies.

Since MAS-183 it also fits mode 2, `i = p1·m^p3 + p2`, started from the mode-0 solution and
p3 = 0.5 under the same loss, with its steps scaled per parameter (`MODE2_P3_SCALE`). The node
selects the calibrants under mode 0, then fits mode 2 to the ones it kept, and reads each model's
mean error at each calibrant ion left out of the fit, in turn, on four ions or more
(`TOF_MODE2_MIN_IONS`). An ion is left out with all its lines, since a bromide ion's two lines 2 Th
apart read the axis at one place. A mode-2 fit whose offset p2 is at or past index 0 has no error:
mode 2 gives the samples before it no mass.

Node versions 2 and 3 kept mode 2 when its held-out error was more than 0.5 ppm below mode 0's
(MAS-181). Since MAS-1805 (node version 4) the node keeps mode 0 for every file and records both
errors (`quality.model.compared`). The choice was made
file by file, on calibrants that end at 188 Th (nitrate) and about 240 Th (bromide) on B1, and it
decided the axis to 700 Th. The `recalibrate_tof` dry runs at sites A and B on v1.18.2 kept mode 2
on 805 of 9,034 B1 nitrate fits and 1,282 of 9,008 B1 bromide fits, moving 300–500 Th by a median
−46 and −27 ppm. On one B1 nitrate day 27 of 48 files took mode 2; at 300–500 Th those sat 25 to 76
ppm from their neighbours in time, against 2 to 12 ppm on their stored axes. 93 % of the fits were
`ok`, so neither the bar nor the `extrapolated` check flagged them. Against known NO3− adducts on 102
of the B1 nitrate files, mode 0 reads high above 240 Th (+6 ppm at 248 Th to +38 ppm at 371 Th) and
mode 2 overcorrects (−10 to −19 ppm at 248–355 Th): the curvature is real, and an exponent fitted
per file on the calibrants alone overshoots it. Asking mode 2 to win at the highest calibrant left out still split the
same files (55 of 102 nitrate, 63 of 89 bromide). Given up: TOF H at 41–58 Th goes back from about
−4 to −8 ppm (MAS-181's measurement), and B1 nitrate at 108–125 Th from about +1 to −6 ppm. Version
4 puts every version-3 record off the re-calibration's target, so the stored mode-2 fits are refit;
until then they apply and lend to a transfer like any other. The audit reproduces a record of
versions 2 and 3 by their rule (`gain_rule`, `GAIN_RULE_MIN_GAIN_PPM` in `tof_calibration_audit`).

**An instrument's fixed exponent** (MAS-2006). The curvature is the instrument's, so it is measured
once, on ions of known formula above the calibrants over many files, and held in every fit. The
measured values are 0.49998 on TOF H, 0.50001 on TOF M, 0.50003 on B1 and 0.5000125 on B2. One value
serves an instrument's modes, though not equally well: B1's bromide files alone ask for about 0.50002
and its nitrate files for about 0.50004. None fits B3, where ions at nearly the same m/z disagree by
about 20 ppm, so it keeps the square root.

The value is a nullable column, `instrument.tof_fixed_p3`, set per server with the script
`set_tof_mass_curve`; no value is in the code. Where it is set, the node searches for the
calibrants, selects them and fits them in mode 2 with p3 held (`mz_calibrate(..., p3=)`), which is a
linear model in `m^p3` with mode 0's two free terms. So it needs mode 0's three points from three
ions, and its residuals compare with mode 0's as they are. The record has `mode: 2` and
`par: [p1, p2, p3]`, so `tof_to_mass` and every reader of an axis take it unchanged, and
`quality.model.fixed_p3` says that p3 was held and not fitted. The held-out errors gain a third entry,
with `fixed_p3`. Without a value, a file's record is what it was, so the node is still version 4.

- *The re-calibration* compares the exponent a record held with the instrument's now, in
  `on_target` and in the ledger's target, where the key is absent without a value. So setting,
  changing or clearing it makes the instrument's files due, and no other instrument's.
- *A transfer* takes the exponent from its sources, exactly where they agree; `transfer.sources`
  names each one's.
- *The audit* reproduces a record with the exponent the record names, and fits a mode's files with
  the instrument's under the model `node`.

On 154 files of B1 and B2, the fit that holds the value leaves less on its own calibrants than mode
0 in every mode (median RMS 3.9 to 2.7 ppm and 4.5 to 3.4 ppm on B1, 2.2 to 1.6 and 0.9 to 0.1 on
B2), and moves the axis by −14 and −20 ppm at 433 Th on B1 and by −6 and −9 on B2 (bromide and
nitrate). One file of the 154 reads worse on its calibrants by more than 0.5 ppm: by 4, having kept a
line more.

A fit needs at least three matched points; fewer leaves the file with the warning "Not enough
calibration peaks". A fit in one model alone, as the audit makes, takes one point more than the
model has parameters (`TOF_MINIMUM_CALIBRATION_POINTS`: three for mode 0, four for mode 2). A fit
with a zero coefficient fails.

### Selection

The fit decides which matches to keep by the 15 ppm residual rule (`TOF_MZ_ERROR_TOLERANCE`):

- **More than five matches** (`_select_from_many_matches`): fit all of them, keep those whose
  post-fit residual is within 15 ppm, and refit on those. One pass; if none is within 15 ppm all are
  kept.
- **Five or fewer** (`_select_from_few_matches`): if the fit on all of them leaves every point
  within 15 ppm, keep all. Otherwise search every subset exactly, from the largest down to three
  points, for one whose retained points are all within 15 ppm and whose excluded points are all
  outside it. Among such subsets of one size, the lowest mean retained residual wins, then the
  smallest mean pre-fit correction. The largest size with a valid subset ends the search; none
  found skips the calibration.

Two consequences matter for this plan. With three ions there is no spare point to outvote a bad
match. And a model with as many parameters as retained points fits them exactly, with zero
residual by construction, so the subset ranking would always prefer it. That is why the node
selects under mode 0 and judges mode 2 on held-out ions, and why a fit in mode 2 alone searches no
subset smaller than four points (MAS-183).

A fit whose mean post-fit residual exceeds 15 ppm, or whose points all come from one ion, warns
"Calibration inaccurate".

### The record's quality block

`calibration_mz_fit` attaches a `quality` block (`fit_quality`) to the fit, and apply stores it in
`sample_file.mz_calibration`:

- `n_points`, `n_ions`;
- `pre_fit_mz_error_ppm`, `post_fit_mz_error_ppm`: mean absolute error of the retained points
  before and after the fit;
- `calibrant_to_tic`;
- `mz_error_tolerance`, `refine_window`.

The fit is sealed (`seal_fit`) and judged against the quality bar (`calibration_quality_issues`):
for TOF a post-fit residual of at most 7 ppm (`TOF_MAX_POST_FIT_MZ_ERROR_PPM`; 10 ppm until MAS-189),
one point more than the model has parameters, from as many ions (three for mode 0 and four for
mode 2, `TOF_MIN_VERIFIED_CALIBRATION_POINTS` and `_IONS`, and mode 0's three for a mode-2 fit
whose p3 was held; until MAS-189 three points from two ions), 40% of the collection's lines
(`TOF_MIN_KEPT_LINE_SHARE`), the coverage check of MAS-184, and no calibrant-to-TIC floor. The deployment's
`calibration_quality_gate` (`warn` by default, or `enforce`) decides whether a fit below the bar is
stored `verified`; the record's `status` is `ok` or `poor`. A pre-fit error above 50 ppm
(`TOF_ACQUISITION_DRIFT_WARNING_PPM`) is reported as acquisition drift, at most once a day per
instrument.

Since MAS-182 the block of a TOF fit also says what the fit was made on: every line it chose from,
kept or left out, with its ion, residual and S/N (`points`); the m/z span of the lines kept
(`span`); the collection's id and a hash of its isotopes (`collection`); the `model`; and the
`node_version` ([calibration.md](../user/how-it-works/calibration.md#what-a-tof-record-says)).
Since MAS-183 the `model` also lists each model's held-out error (`compared`, null on fewer than
four ions) and the gain mode 2 needs (`min_gain_ppm`), and the node is version 2. Since MAS-951 the
block also has `search`: the window the winning axis was found in (`window_ppm`, 250 or 500) and
how many lines and ions it held (`n_lines`, `n_ions`), and the node is version 3. `refine_window`
is still recorded, and no longer limits a TOF search. Since MAS-1805 the node keeps mode 0 for
every file and the `model` block has no `min_gain_ppm`; with MAS-1810's search, the node is version 4.
A record fitted before then keeps only the counts and means. Two other kinds of record
exist: the converter's `{"mode": 0, "par": [...]}` with the acquisition software's coefficients,
stamped `status: "unfitted"` since 2026-09-18 and recognised without the stamp before that
(`is_unfitted_record`), and the legacy records of the same shape, with or without
`"verified": true`.

Since MAS-937 every record a fit or a transfer writes also keeps the acquisition axis
(`acquisition_axis`, [calibration.md](../user/how-it-works/calibration.md#what-a-tof-record-says)):
the mode and parameters the converter read from the TofDaq file's calibration attributes
(`read_mz_calibration`), and how many samples of the raw axis the stored one starts after. The
calibration trend reads each line's acquisition offset on it.

### The acquisition axis against `MassAxis` on 2026-12-14

A TofDaq `.h5` file records its m/z axis twice: as the `FullSpectra/MassAxis` dataset, and as the
calibration attributes `MassCalibMode` and `MassCalibration p1..pN`. The stored axis comes from
`MassAxis`; the record's acquisition axis, and the converter's first record, from the attributes.
Where the two disagree, the acquisition offset the trend reports is not the one the file's peaks
showed on the stored axis at the first fit. No fit and no calibrated m/z move: the node fits the
peaks' stored TOF index and never reads the attributes (section 3, "Apply").

On the fleet regression corpus one TOF file of 17 disagrees: the attributes put m/z 2.6 to 7.9 ppm
below `MassAxis` above 30 Th, median -3.5 ppm. Its `MassAxis` is itself a mode-0 axis to 0.06 ppm,
only with other parameters. On that file the trend's acquisition offset is -9.0 ppm where the
peaks showed -4.5 at the first fit. The other 16 agree within 0.06 ppm, float32 rounding (#3494).

A read-only production job (MAS-1180) counted how many site files are like it. It sampled four
files per TOF instrument and UTC day over each instrument's whole history, up to 2026-12-13, on
both TOF sites. For every sampled file it computed the m/z the attributes give each sample
(`tof_to_mass` in the attributes' mode) and compared it with `MassAxis` above 30 Th. Instruments
are numbered by their first file; the job does not say which of TOF H, TOF M and B1–B3 each is.

| Site, instrument | TOF files | Months | Days | Sampled | Compared | Within rounding | Disagreeing | Node-fitted |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| site A, TOF 1 | 3,072 | 2026-04 to 2026-11 | 27 | 104 | 104 | 104 | 0 | 103 |
| site A, TOF 2 | 4,681 | 2026-08 to 2026-11 | 56 | 224 | 224 | 224 | 0 | 222 |
| site B, TOF 3 | 7,355 | 2025-09 to 2026-11 | 351 | 1,398 | 1,398 | 1,398 | 0 | 415 |
| site B, TOF 4 | 21,217 | 2026-05 to 2026-12 | 169 | 675 | 675 | 675 | 0 | 162 |
| site B, TOF 5 | 26,610 | 2026-05 to 2026-12 | 192 | 764 | 764 | 764 | 0 | 285 |
| **All** | 62,935 | | 795 | 3,165 | 3,165 | 3,165 | **0** | 1,187 |

- **No sampled site file disagrees.** Every one of the 3,165 agrees within float32 rounding: one
  step of a float32 near the value, 0.12 ppm, the job's lowest band. The bands above it (up to
  1 ppm, 1 to 5 ppm, above 5 ppm) are empty in every month, so there is no spread to report and no
  runs of days.
- **Every sampled file was compared.** None had lost its raw `.h5`, none was unreadable, and all
  were mode 0 with a float32 `MassAxis`.
- **What it bounds.** With none of 3,165 disagreeing, the share among the sampled files is below
  about 0.1 % (95 %, the rule of three). The sample is per day, not per file: a day with many files
  weighs as much as a day with few, and a recalibration that touched a few files of one day can
  hide between the four taken.
- **Not counted:** the internal server's TOFs, which the job did not run on. The corpus file that
  disagrees is from one of the corpus's nine TOF instruments; the job cannot say whether its day
  was sampled.
- **The run** took 11 s on site B and 2 s on site A (prod-job, read-only role, release v1.17.0;
  the job's `job.py` sha256 `c9e11f42…dd27c`, carrying `read_mz_calibration` and `tof_to_mass` from
  develop at `3b261413`).

Which axis a TOF record reports as its acquisition axis, on a file where the two disagree, is the
plan owner's call (MAS-1660, section 5).

### Apply

That a TOF fit is absolute - the axis recomputed from the stored TOF index, so a refit needs no
re-detection, an old fit is restored from its parameters and a fit applied twice changes nothing -
and what applying one does to the file's matches and batches are in
[calibration.md](../user/how-it-works/calibration.md#time-of-flight-tof-multi-point-calibration)
since 2026-10-22. In the code: `TofCalibrationHandler._apply_sync` writes the axis to the `signal`
and every `sum_signal*` store and recomputes the peaks' m/z from their stored `tof` coordinate in
`peak_timeseries`; `calibration_mz_apply` then clears the file's matches and sets its
non-acquisition batches to `rematch`. Editing the calibration collection a mode already uses only
sets its batches to `rematch` (MAS-188).

## 4. The plan

The project runs in five milestones. Every change is judged against the baseline with the audit
tool, and accuracy is quoted in ppm per mass band, not as one RMS.

### 0 · Measure every TOF

- **The assessment** of TOF H (section 1). Done (MAS-171).
- **An audit tool** that refits stored peaks exactly as the node does, read-only: it reads each
  file's peaks from `peak_timeseries.zarr` and its stored record, matches and selects with the
  node's rules (reusing them, factored out of the handler if needed), refits under named calibrant
  sets and models, and reports per ion and per mass band the median and IQR error, held-out
  accuracy, each calibrant's presence rate, the composition-free family offset for the mode's
  reagent (CHO·C3H10N+, CHO·NO3−, CHO·Br−, bare CHO) and known cluster series. Its mode-0 refit
  must equal the node's stored fit to 0.01 ppm (MAS-174). It is the maintenance script
  `audit_tof_calibration` (how to run it and its `TOF_AUDIT_*` variables:
  [maintaining.md](../maintaining.md#auditing-a-tof-instruments-mass-calibration)): a subclass of `TofCalibrationHandler` that
  swaps only what the handler reads for reads that write nothing, so the matching, selection and
  fit are the node's own. The family offset reads strong peaks (S/N ≥ 20) against CcHhOo neutrals
  of up to three double bonds and rings under each mechanism of the mode, where members of one
  nominal mass are 36.4 mDa apart; with four or more, two members can sit 15.3 mDa apart.
  A peak counts within ±30 ppm of its member, or half the member's distance to its nearest
  neighbour where that is narrower (above about 600 Th, and wherever the two bromine lines'
  lattices interleave, 17.7 mDa apart). A band's offset is given only where its IQR is at most
  half that window; offsets spread evenly over ±w have an IQR of w, and the report says "no
  reading" there (#2464, MAS-274).
- **This note** (MAS-173).
- **The fleet baseline**: the audit tool on every instrument × mode, a sample per day over 60 days
  plus one complete day, in bands 40–100, 100–150, 150–200, 200–300, 300–500 Th and above where
  strong peaks exist. Done: section 2 (MAS-175). It has no unambiguous reading above 300 Th
  ([#2464](https://github.com/ultra-trace-systems/mascope/issues/2464)).

### 1 · Calibrant sets per instrument

Configuration on the sites, applied on the plan owner's word and measured before and after.

- **TOF H**: the corrected set (bare reagent, C3H4, C3H9N, (C3H9N)2 and the 228 Th adduct entered
  as the cluster C13H25NO2), 5 points at 41, 60, 100, 119 and 228 Th, post-fit 3–4 ppm. New files
  calibrate on it from 2026-10-19 (MAS-172, done). The batches of 2026-10-12 to 10-16 (about 600
  files) and two earlier files are still on the old set (MAS-176). That is its propylamine (+)
  mode. Since 2026-11-10 TOF H runs nitrate (−) on the mode and collection it shares with TOF M
  (section 2). Those files keep that shared set and their stored fits: the mode-2 screen found no
  refit that holds both ends of their axis (decided below).
  - *The nitrate screen* (MAS-948, 2026-11-23). MAS-179's read-only screen, with MAS-951's
    search carried onto the site's v1.16.1 and mode 0 only: 4 files a day from 11-10 to 11-17
    (32) and every file of 11-17 (85). TOF H acquired nothing from 11-18 to 11-22.
  - *The stored fits fail the brief's gate.* They leave a reagent line more than 5 ppm off in
    28 of 32 sampled files and in all 85 of the day. Of the fits stored `ok`, 12 of 16 and 29 of
    29 do.
  - *The search's refit on the shared collection fits every file*, on 5 lines median, but still
    leaves a line more than 5 ppm off in 18 of 32 and 64 of 85. The worst line reads 5.6 and
    8.5 ppm off at the median. The fits are of two kinds. One keeps 46–125 Th (NO2−, NO3−,
    TFA−, HNO3·NO3−) and reads TFA·NO3− and (HNO3)2·NO3− 45–70 ppm low. The other keeps
    109–188 Th and reads NO2− and NO3− 100–190 ppm low. The first won 23 of the 32 sampled
    files, the second 70 of the day's 85, with HNO2·NO3− at +9 and TFA− at −6 ppm inside it.
  - *No smaller set does better.* Less HNO2 and (HNO3)2 (`trim`): 22 of 32 and 78 of 85 off.
    Less HNO2: 21 and 69. Less TFA: 28 and 83. Less (HNO3)2: 22 and 79. HNO2 is the neutral of
    both NO2− and HNO2·NO3−, so dropping it loses the lowest anchor too.
  - *No ion above 188 Th passes the rules*: 0 of 24 candidates, 21 CHO members and
    HSO4−·(H2SO4)1–3, which are in at most 22% of the files.
  - *The shape is the model's.* Mode 0 cannot hold 46–188 Th on this axis, under any subset of
    these lines, as on B1 bromide (section 2). Whether mode 2 (MAS-183) holds it is the open
    reading.
  - *Decided: the shared collection stays* (the plan owner, 2026-11-23, MAS-1174). Every smaller
    set fails the gate in more files under mode 0, and no ion above 188 Th passes the calibrant
    rules (0 of 24), so no set would do better today. The set choice waits for the mode-2 screen
    (MAS-948): the same read-only job, with the shared collection and the candidate sets, run on
    the site's own node once a release that carries mode 2 and the search runs there (MAS-1183).
    It reports, as on 2026-11-23, in how many files a fit leaves a reagent line more than 5 ppm
    off, the worst line's median, which model the node kept, and the error per band. If TOF H
    then needs a set of its own, it goes on a copy of the nitrate mode scoped to TOF H, with the
    same `_NO3` token: on the site's release already, an instrument's own mode overrides an
    unscoped one of the same token, so TOF M's files stay on the shared mode. Set aside: a set of
    TOF H's own now, and a screen on v1.16.1 with develop's mode-2 fit carried into it.
  - *The mode-2 screen* (MAS-948, 2026-12-16), read-only on the site's own node: v1.17.0, node
    version 3, whose `calibration_mz_fit.py` is develop's. Version 2 (MAS-1687) refit the 117
    files of 2026-11-23 under the collection and the candidate sets, each as the node chooses, in
    mode 0 and in mode 2 forced. Version 3 (MAS-1692) added the collection without the 108.99 line
    (HNO3·NO2−), read the reference lines in every file, matched or not, and ran over all 814
    files. Version 3 reproduced version 2's records exactly, and version 2's mode-0 counts equal
    those of 2026-11-23.
  - *The node keeps mode 0.* It compared both models in all 117 files and kept mode 2 in 2. Mode
    2's held-out error is the larger: 15 against 5 ppm at the median (sampled), 12.5 against 8.0
    (11-17). Forcing mode 2 lowers the files with a line more than 5 ppm off by 5 of 32 and 3 of
    85.
  - *Every refit keeps one end of the axis.* Each keeps 4–5 lines, spanning 46–125 Th or
    109–188 Th, under either set and with mode 2 forced, which refits only the lines the search
    kept. The collection fits the low end in 503 of 814 files, the set without the 108.99 line in
    674. The end left out reads about −60 ppm (176 and 188 Th) or −181 ppm (NO2−; NO3− −114,
    Br− about −65). The node would store every refit `poor` (`extrapolated`, 806–807 of 814);
    458 of the stored fits are `ok` today.
  - *The 108.99 line is a 13C blend.* The peak 0.997 Th below it is 8–13 times its height and
    reads +2.0 ppm from HCOOH·NO3− (107.994 Th), checked by mass only. Held out, the line reads
    +13 ppm (+21 on 11-17), as a 13C isotopologue 0.20 FWHM away would shift it.
  - *Per band, every line read* (median ppm [interquartile range], all 814 files, the node's
    choice):

    | Band, Th | Stored | Collection | Without 108.99 |
    | -- | -- | -- | -- |
    | 40–100 | +3 [−10, +21] | −2 [−51, +1] | −0.2 [−5, +2] |
    | 100–150 | +31 [+17, +44] | +1 [−4, +5] | +3 [−3, +9] |
    | 150–200 | −7 [−18, +7] | −2 [−64, +5] | −45 [−64, 0] |
    | 200–300 | +9 [−27, +44] | −8 [−52, +37] | −24 [−76, 0] |
    | 300–500 | −17 [−47, +8] | −29 [−75, +28] | −58 [−95, −12] |

    Above 150 Th the stored fit reads better than either refit in every band. These bands hold
    the sulfuric-acid clusters (195, 293 and 391 Th), the nitric-acid clusters (251 and 314 Th)
    and the HOMs a nitrate user reads, about 1–2 such lines per file, with wide ranges. The
    stored fit reads both ends near zero and 100–150 Th at +31 ppm: the shape of a bent axis fitted
    without curvature. That is an inference, and the 108.99 blend adds to that band.
  - *Decided: TOF H's nitrate files stay stored as they are* (the plan owner, 2026-12-16,
    MAS-1688). All 814 are left out of the holiday pass (milestone 4, MAS-196) and re-calibrated
    alone later, once a fit keeps both ends. Neither refit beats the stored fit over the whole
    axis: each fixes one end and breaks the other by about 60 ppm. Set aside: refitting all 814; a
    node rule that drops a calibrant line blended by a 13C isotopologue 1 Th below, which takes the
    150–200 Th band from −7 to −45 ppm; a set of TOF H's own, since no candidate keeps both ends;
    a node that keeps mode 2 more readily, since mode 2 sees the same one-ended spans; and
    refitting only the files whose refit uses NO2− and NO3−, which trades the bands a user reads
    for the reagent ions. Next is a screen of mode 2 on fixed lines across 46–188 Th without the
    108.99 line (MAS-1695), which needs audit or node code. As the node stands, a new TOF H
    nitrate file gets a one-ended fit at ingest, so that screen decides new files too.
- **TOF M**: both sets kept as they are (MAS-179, done). A read-only screen with the audit's code,
  on 253 files over the 60 days to 2026-10-28, found no ion above either top calibrant that passes
  the rules. Each axis stays extrapolated above its top calibrant: 241 Th in the bromide/nitrate
  mode, 188 Th in the nitrate mode.
  - *Bromide/nitrate.* Br3− at 241 Th is the highest reagent ion: in every file, within ±0.2 ppm.
    HSO4−·(H2SO4)n are absent: the lines at 195, 293 and 489 Th read −90 to +68 ppm, other peaks.
    Above 241 Th the only candidates are CHO members in at most 80% of the files. Their M+1 lines
    show fewer carbons than their formulas, or they read 21–28 ppm off. The one new ion that passes
    every rule, NO3−·C7H10O4 at 220 Th, lies inside the span and moves no band by more than 0.3 ppm.
  - *Nitrate.* No reagent ion lies above (HNO3)2·NO3− at 188 Th, which is kept in 84% of the files
    and in 28% of the latest day's. NO3− adducts of C7–C10 organics at 236–312 Th are strong, with
    no neighbour within a peak width, but are in only 69–90% of the files. On today's axis they
    read −1.5 to +0.9 ppm over the 60 days and −0.2 to +2.3 on the latest day. Two of them,
    NO3−·C10H16O5 (278 Th) and NO3−·C10H18O7 (312 Th), were refitted into the set as a test (the
    table). Each, held out, reads within 1.4 ppm. The axis steadies: over the 60 days the seven
    candidate ions at 236–296 Th outside the set vary from file to file by an IQR of 0.6–1.6 ppm
    instead of 2.4–3.9. But the fit tilts. Take the organic ions at 150–250 Th that pass the
    neighbour and ¹³C rules, are in every file of the latest day and read within 5 ppm: ten ions.
    On that day each reads 0.6–1.3 ppm lower, further from zero (−1.1 to +0.2 over the 60 days),
    and the calibrant lines at 150–200 Th read −1.0 ppm instead of −0.1. A lower band reads worse,
    so the set is kept. A wider variant, with NO3−·C7H10O5 (236 Th) and NO3−·C10H18O6 (296 Th) too,
    tilts the same way.
  - *Nitrate, under the three-parameter model* (MAS-603,
    [#2785](https://github.com/ultra-trace-systems/mascope/issues/2785)). Under mode 0, with the two
    ions in, the band medians of the lines the fit keeps read like a bow on the latest day: +0.5 ppm
    at 40–100 Th, −0.7 at 100–150, −1.0 at 150–200, 0.0 at 278 Th and +0.8 at 312 Th. Mode 2
    (MAS-183) is meant to remove such a shape. The test ran again on the same window and files, with
    each set fitted in mode 0, in mode 2 and as the node chooses (MAS-181's rule, section 3). Its
    mode-0 readings equal the mode-0 table's to 0.1 ppm. The node keeps mode 0 in nearly every file:
    in 65 of 68 files with today's set and 64 of 68 with the two ions over the 60 days, in 66 and 67
    on the latest day. Mode 2 predicts the held-out calibrant ions worse on today's set, by a median
    1.1–1.4 ppm, and no better with the two ions (−0.1 to +0.1 ppm, short of the 0.5 it needs). So
    the node's fit with the two ions is mode 0's: on the latest day its lines read as mode 0's
    within 0.1 ppm.
  - *Nitrate, read per line.* Each band below 200 Th holds two calibrant lines (the per-line table).
    At 40–100 and 100–150 Th the two read on opposite sides of zero in every set and model. A band
    median there falls between them and moves by half a ppm when a few files change, so it does not
    read the band, and the bow above is partly that. On the latest day, the lines at 150–200 Th,
    176 and 188 Th, both read lower with the two ions in every model: −0.1 and −0.3 ppm become −1.0
    and −1.4 to −1.5 under mode 0 and the node, 0.0 and −0.3 become −0.5 and −0.9 under mode 2.
    Over the 60 days the line that reads worse moves: 46 Th under mode 0 and the node (+0.5 and +0.3
    become +1.5 and +1.0), 113 and 188 Th under mode 2, while 188 Th reads closer to zero under
    mode 0 and the node. Mode 2 forced does better at the low end: with the two ions in, the lines
    at 46, 62 and 125 Th read closer to zero, 113 Th further, by 0.5 ppm on the latest day and 0.8
    over the 60 days. But on today's set it extrapolates worse than mode 0: the two ions, held out,
    read +2.0 and +3.3 ppm on the latest day instead of +1.4 and +2.3. In every model a lower line
    reads worse with the two ions, on the latest day and over the 60 days, so the set is kept under
    both, and site A's history is re-calibrated on today's set (MAS-196). The two compounds also bring their [M−H]− ions, at 215
    and 249 Th. They are matched in only 19% and 6% of the 60 days' files, the 249 Th one on another
    peak 71 ppm off, which the fit drops: applied as compounds, they would want ion-level entries
    (MAS-186).
  - *Second nitrate mode.* Five files on one day. Nothing passes, and its collection serves seven
    modes. Unchanged.
  - Reaching the top would take an ion in every file above those masses, such as a calibrant dosed
    into the inlet: a choice for the lab, not a set change. Until then the coverage check (MAS-184)
    is what flags the extrapolation.

  The nitrate test under mode 0, ppm, 60 days (latest day). *Calibrant lines*: the lines the fit
  kept. *Family*: the audit's CHO·NO3− family offset, median [IQR] (section 2).

  | Band or line (Th) | Read on | Today's set | With the two |
  | -- | -- | --: | --: |
  | 40–100 | calibrant lines | −1.3 (−0.9) | −1.1 (+0.5) |
  | 100–150 | calibrant lines | −0.3 (+0.1) | −0.4 (−0.7) |
  | 100–150 | family | −1.8 [2] (no reading) | −1.4 [2] (no reading) |
  | 150–200 | calibrant lines | −0.2 (−0.1) | −0.4 (−1.0) |
  | 150–200 | family | −2.4 [4] (−1.1 [4]) | −2.4 [2] (−2.1 [4]) |
  | 200–300 | family | −1.0 [4] (−0.2 [4]) | −1.4 [3] (−1.5 [4]) |
  | 278 | NO3−·C10H16O5, not in the fit | 0.0 (+1.4) | −0.5 (0.0) |
  | 312 | NO3−·C10H18O7, not in the fit | +0.9 (+2.3) | +0.9 (+1.4) |
  | 300–500 | family | no reading | +1.5 [13] (no reading) |

  The 40–100 and 100–150 Th rows are medians over two lines on opposite sides of zero: read those
  bands per line, in the per-line table below.

  The nitrate test under mode 2 and the node's choice, ppm, as the mode-0 table. The calibrant
  lines are in the per-line table.

  | Band or line (Th) | Read on | Node, today's set | Node, with the two | Mode 2, today's set | Mode 2, with the two |
  | -- | -- | --: | --: | --: | --: |
  | 100–150 | family | −1.8 [2] (no reading) | −1.4 [2] (no reading) | −3.5 [2] (no reading) | −2.3 [2] (no reading) |
  | 150–200 | family | −2.4 [4] (−1.1 [4]) | −2.4 [3] (−2.1 [4]) | −2.1 [3] (−0.9 [5]) | −2.6 [3] (−1.6 [4]) |
  | 200–300 | family | −1.0 [4] (−0.2 [4]) | −1.4 [3] (−1.4 [4]) | +0.6 [5] (+0.1 [5]) | −1.3 [3] (−1.4 [3]) |
  | 278 | NO3−·C10H16O5, not in the fit | 0.0 (+1.4) | −0.5 (−0.1) | +3.4 (+2.0) | −0.5 (−0.3) |
  | 312 | NO3−·C10H18O7, not in the fit | +0.9 (+2.3) | +0.9 (+1.4) | +5.5 (+3.3) | +1.7 (+1.0) |
  | 300–500 | family | no reading | +1.5 [13] (no reading) | no reading | +1.7 [13] (+1.0 [14]) |

  The calibrant lines, per line, in-fit residual, ppm, median over the 60 days (latest day). The
  188 Th line is kept in 57 of the 68 sampled files and 19 of the latest day's 68.

  | Line (Th) | Ion | Mode 0, today's set | Mode 0, with the two | Node, today's set | Node, with the two | Mode 2, today's set | Mode 2, with the two |
  | -- | -- | --: | --: | --: | --: | --: | --: |
  | 46 | NO2− | +0.5 (+0.9) | +1.5 (+2.2) | +0.3 (+0.9) | +1.0 (+2.2) | +1.3 (+1.1) | +0.5 (+0.6) |
  | 62 | NO3− | −2.0 (−1.7) | −1.5 (−1.1) | −2.0 (−1.7) | −1.5 (−1.1) | −2.2 (−1.8) | −1.7 (−1.5) |
  | 113 | C2F3O2− | +3.5 (+2.8) | +3.3 (+2.4) | +3.5 (+2.8) | +3.3 (+2.4) | +3.0 (+2.5) | +3.8 (+3.0) |
  | 125 | HN2O6− | −2.0 (−1.7) | −2.1 (−2.3) | −2.0 (−1.7) | −2.1 (−2.3) | −2.1 (−1.8) | −1.9 (−1.5) |
  | 176 | C2HF3NO5− | +0.2 (−0.1) | 0.0 (−1.0) | +0.2 (−0.1) | +0.4 (−1.0) | +0.6 (0.0) | +0.1 (−0.5) |
  | 188 | H2N3O9− | −1.5 (−0.3) | −1.1 (−1.5) | −1.5 (−0.3) | −1.1 (−1.4) | −0.5 (−0.3) | −1.5 (−0.9) |
- **Site B**: the nitrate and bromide sets of B1–B3 stay as they are (MAS-180, done; the plan
  owner's word in MAS-584). No ion above any set's top calibrant passes the rules: section 2,
  "Site B's calibrant sets on 2026-10-29". B2's nitrate set already holds within ±2.1 ppm to
  234 Th; the only ions that reach further fit new files on wrong peaks (#2776). B1 bromide's bow
  needs the three-parameter model (MAS-183), not a set. Reaching the top of these axes would take
  a calibrant dosed into the inlet, a choice for the lab.
  - *The low end* (MAS-1673, 2026-12-15). Ions below 62 Th read +11 to +28 ppm off on site B
    (MAS-1669), and the plan owner chose to leave the detector (MAS-1661). So the sets were
    screened at their bottom end before MAS-196 re-calibrates the history. A read-only job ran
    the site's own audit code (v1.17.0) on 258 files over 2026-08-17 to 12-14, 43 to 60 per TOF
    and mode. Each file was refit in mode 0, mode 2 and as the node chooses, under today's set;
    today's set plus one ion below 62 Th (O2−, Cl−, CNO−, CHO2−, NO2−, O3−, C2H3O2−, CO3−,
    HCO3−); B1 and B3 nitrate without NO3−; and B1 bromide without Br2− and Br3−. A set is
    judged by the *held-out known ions*: ions not in it, matched in at least 90% of the files.
  - *The audit's check.* Under today's sets the refit landed on the stored fit within 0.01 ppm
    on all 42 files of B2 nitrate and all 59 of B3, on 36 of 42 of B2 bromide and 48 of 55 of B1
    nitrate. On B1 bromide it landed on 8 of 55: 45 refits keep another number of points than
    the stored record. Over all 55 checked files the refit sits a median 1.5 ppm from the stored
    fit, quartiles 0.8 and 21 ppm, worst 219 ppm. On 2026-10-29 it was 90 of 102. B1's split
    low-mass and Br2−/Br3− peaks (MAS-1662) are the likeliest cause. The numbers below are the
    refit's.
  - *Which ions pass the rules.* An ion passes when it is in at least 90% of the files, its
    nearest other peak is more than 1.5 FWHM away, and no ¹³C line within one FWHM moves its
    centroid by 1 ppm or more.
    - B1 nitrate: CO3− and HCO3−. NO2− is in 59% of the files, with a neighbour at 1.5 FWHM:
      B1's split peaks.
    - B1 bromide: C2H3O2−, in 98% of the files, its nearest peak 101 FWHM away. NO2− and CHO2−
      are in 77%, with a neighbour at 1.1 FWHM; CO3− has one at 1.4 FWHM.
    - B2, both modes: CHO2−, NO2−, C2H3O2−, CO3− and HCO3−, each in 95–100% of the files, the
      nearest peak 90 FWHM or more away.
    - B3: O2−, NO2− and CO3−. HCO3− is in 55% of the files, CHO2− in 2%.
    - HCO3− carries CO3−'s ¹³C line within 0.5 FWHM on every TOF; the line moves it by under
      1 ppm. The ions at 59–61 Th sit 1–3 Th under NO3− and extend a set little.
  - *B1 nitrate: no set does clearly better.* CO3− or HCO3− move the 40–62 Th band from +2.2 to
    +1.0 or +1.3 ppm, and H2NO4− (80 Th) from −5.8 to −7.4 or −7.3; 45 of 56 fits miss the bar
    instead of 49. NO2−, added though it is rare, is kept in 31 of 56 fits and then drops HN2O6−
    (125 Th) in 18 of them, which reads +30 ppm held out. Without NO3− the fit fails in 34 of 56
    files. With CO3− or HCO3− in its place, NO3− reads +9.3 or +6.6 held out. Under today's set
    NO3− reads +4.5 in the fit, 2 ppm above CO3− (+2.6) and HCO3− (+2.1), not the 7 MAS-1669
    saw. Held out, NO2−, O3− and CNO− read +22 to +51 under today's set and with CO3− or HCO3−.
    With NO2− in, O3− reads +20 and CNO− +16.
  - *B1 bromide keeps Br2− and Br3−.* Without them every fit misses the quality bar (56 of 56),
    and the held-out lines read +18 to +20 ppm (Br2−) and +31 to +41 (Br3−). Br−·HNO3 at
    142 Th, never a calibrant, moves from −2.2 to +12.1. With them, the fit keeps the Br2− lines
    in 70–79% of the files and Br3− in 38–41%, at −1.1 to +1.4 ppm. Whether a kept line is a
    split part cannot be told from the fit alone, but the independent Br−·HNO3 reads right only
    with them in.
  - *B1 bromide gains a little with C2H3O2−.* The fit keeps it in 52 of 56 files. Held out, NO3−
    moves from +3.9 to −1.6 ppm, CO3− from +5.1 to −0.3, and Br−·HNO3 from −2.2 to −0.7. The
    40–62 Th band moves from +10.1 to +2.3, but its spread stays wide: NO2− at 46 Th, on B1's
    split peaks, still reads +25. 100–150 Th moves from −6.3 to −5.7, and 150–200 Th from −4.5
    to −3.6. 30 of 56 fits miss the bar instead of 31.
  - *B2 gains with NO2− or CHO2−, alike.* On B2 nitrate NO2− moves the 40–62 Th band from +5.9
    to +0.5 ppm (CO3− +4.5 to +0.2), lets mode 2 fit (three ions cannot), and cuts the fits
    below the bar from 34 to 19 of 43. In the fit NO3− goes from +0.7 to −3.5. CHO2− does the
    same: 40–62 Th +0.3, 62–100 Th −2.6 against −3.2, and 19 of 43 below the bar. Held out, each
    reads 3.5 to 4.7 ppm above the other's fit. On B2 bromide the 40–62 Th band moves from +9.0
    to +3.5 with NO2− and to +3.1 with CHO2−, and 62–100 Th from +0.1 to −1.6 or −1.7, with Br−
    from −1.9 to −4.2 in the fit under NO2−. C2H3O2−, CO3− and HCO3− move the 40–62 Th band
    less: to +5.0 to +6.1 on nitrate, +7.3 to +8.2 on bromide.
  - *B3's low lines disagree among themselves.* O2− (32 Th) and NO3− read together; NO2−, CO3−
    and HCO3− read 5–8 ppm below them, held out, under every set. With NO2− in, the node takes
    mode 2 on 54 of 60 files: the four lines land within 0.1 ppm, CO3− reads −5.7 instead of
    −8.1, and O2− +20.0 instead of −1.1. Mode 0 with NO2− reads O2− at +5.9 and CO3− at −4.6.
    With O2− in, NO2− and CO3− still read −7.6 and −7.9. With CO3− in, NO2− reads −2.6 and O2−
    +6.7. CHO2− is kept in 1 of 60 fits and changes nothing. Without NO3−, the fit fails on all
    60 files; with NO2− in its place, NO3− reads +2.8 held out.
  - *How an ion would enter.* The screen added each ion alone. Entered as a compound, it also
    brings the mode's adducts, which the screen did not read: HNO2·NO3− (109 Th) and Br−·HNO2
    (126 and 128 Th) for HNO2, HCOOH·NO3− (108 Th) and Br−·HCOOH (125 Th) for formic acid, and
    CH3COOH·NO3− (122 Th) and Br−·CH3COOH (139 Th) for acetic acid. On TOF H, HNO2·NO3− read
    +9 ppm inside its fit (above). An entry for one ion alone is MAS-186, parked. B2's and B3's
    nitrate modes most likely share one collection (2026-10-29), so an edit for B2 reaches B3:
    CHO2− would change nothing there, NO2− would.
  - *Decided* (2026-12-15, on the plan owner's word in MAS-1676): all five sets are kept.
    Nothing changes on the site: no `rebuild_tof_target_isotopes`, and no compound re-screen
    runs. MAS-196 re-calibrates site B on today's sets. The reasons, in short:
    - B2's drop in fits below the bar, 34 to 19 of 43, comes mostly from the `extrapolated`
      flag's yardstick. A line at 45–46 Th widens the span in √(m/z), so with the top at
      188 Th the flag's limit moves from about 441 to 505 Th. The top is calibrated no better.
    - Under the square-root model, which the node keeps on 27 to 33 of B2's 43 files, the added
      line splits the bow instead of removing it: NO2− +4.5 and NO3− −3.5 in the nitrate fit.
      The 62–100 Th band gets worse in both modes.
    - The shift moves the top of the axis, which the screen does not read: about +1 to +4 ppm
      at 300–600 Th, where a few ppm can decide a formula. The gain lands at 40–62 Th, where it
      rarely does.
    - B1 bromide's gain from C2H3O2− is modest: 0.6–0.9 ppm at 100–200 Th, and 31 to 30 of 56
      below the bar.
    - On B3, CHO2− changes nothing and NO2− makes it worse (O2− at +20 ppm).

    The follow-up, a re-screen of B2 and B1 bromide that reads the top of the axis, and which
    model the node keeps when a set reaches below 62 Th, is MAS-1678.

  The low-end screen, the node's fit, held-out known ions, median [IQR], ppm. An ion added to a
  set leaves its yardstick, so read a row against its own set's ions as well. An empty cell has
  no known ion outside the set. Nearly every fit below the bar is `extrapolated`: the strong
  peaks reach far above the top calibrant.

  | TOF, mode | Set | Below the bar | Node: mode 0 / 2 | 0–40 | 40–62 | 62–100 | 100–150 | 150–200 |
  | -- | -- | --: | --: | --: | --: | --: | --: | --: |
  | B1, nitrate | today's | 49 of 56 | 55 / 1 | | +2.2 [4.2] | | | |
  | B1, nitrate | with CO3− | 45 of 56 | 50 / 6 | | +1.0 [4.1] | | | |
  | B1, bromide | today's | 31 of 56 | 48 / 8 | | +10.1 [17.2] | | −6.3 [4.0] | −4.5 [4.9] |
  | B1, bromide | with C2H3O2− | 30 of 56 | 34 / 22 | | +2.3 [20.9] | | −5.7 [4.9] | −3.6 [3.9] |
  | B1, bromide | without Br2−, Br3− | 56 of 56 | 56 / 0 | | −4.6 [12.4] | | +2.4 [3.1] | +10.4 [3.5] |
  | B2, nitrate | today's | 34 of 43 | 43 / 0 | | +5.9 [6.9] | −2.2 [6.2] | | |
  | B2, nitrate | with NO2− | 19 of 43 | 30 / 13 | | +0.5 [3.7] | −3.2 [7.4] | | |
  | B2, nitrate | with CHO2− | 19 of 43 | 27 / 16 | | +0.3 [4.5] | −2.6 [7.0] | | |
  | B2, bromide | today's | 0 of 43 | 41 / 2 | | +9.0 [8.2] | +0.1 [0.5] | +0.5 [0.6] | +1.2 [1.4] |
  | B2, bromide | with NO2− | 0 of 43 | 33 / 10 | | +3.5 [5.3] | −1.6 [2.2] | −0.3 [1.5] | +1.5 [1.6] |
  | B2, bromide | with CHO2− | 0 of 43 | 31 / 12 | | +3.1 [5.2] | −1.7 [2.8] | −0.4 [2.4] | +1.5 [1.6] |
  | B3, nitrate | today's | 36 of 60 | 60 / 0 | −1.1 [3.8] | −8.1 [3.4] | | | |
  | B3, nitrate | with NO2− | 34 of 60 | 6 / 54 | +20.0 [3.8] | −5.7 [4.0] | | | |
  | B3, nitrate | with CO3− | 36 of 60 | 57 / 3 | +6.7 [5.5] | −2.6 [2.9] | | | |
- **Modes without calibrants** (site B ambient and zero): a decision (section 5).
- **How to choose calibrants**: a section in the user docs on the four ways a set goes wrong
  (it stops below the analysed range; a calibrant merges with an unresolved CHO neighbour, O
  against CH4 being 36.4 mDa, less than one peak width at R ≈ 2,800 above ~100 Th; a calibrant sits
  beside the ¹³C line of a stronger ion; a compound brings an ion for every mechanism of the mode)
  (MAS-177).

### 2 · The calibration node for TOF

Code, shipped in releases.

- **Three-parameter model.** Add Tofwerk's mode 2, `i = p1·m^p3 + p2`, to `mz_calibrate`, started
  from the mode-0 solution with p3 = 0.5 and fitted with the same soft-L1 loss. The handler fits
  both and keeps mode 2 only when it lowers the leave-one-out residual by more than a threshold,
  with at least four retained calibrants; the record says which model won and by how much. The
  minimum point count and the exact subset search change so that an exact fit is never preferred
  (MAS-183; the choice is MAS-181's).
- **A record that says what it was fitted on.** The quality block gains `points` (per match: ion,
  target and observed m/z, residual, S/N, retained or not), `span` [lo, hi], `collection` (id and
  a content hash of its isotopes under the mode's mechanisms), `model` and the node version. Older
  records stay readable and the seal covers the new keys (MAS-182).
- **Coverage check.** A quality issue (`extrapolated`, warn-only) when the file's strong peaks
  (S/N ≥ 20) reach well beyond the calibrant span at either end, with the threshold from the
  baseline and both spans in the message: "calibrated on 41–148 Th; peaks to 450 Th are
  extrapolated" (MAS-184).
  Built: the record keeps `strong_peaks` (the fifth lowest and highest peak of S/N ≥ 20), and
  the issue fires past 1.25 widths of the span in √m/z (`TOF_MAX_EXTRAPOLATION_SPANS`). The old
  TOF H set reaches 1.57 widths past, the corrected one 0.70, site B's nitrate sets 1.5–2.2.
  On sampled site files (60 days, at most 2 files per instrument, mode and day; MAS-184's prod
  job): TOF H's old 41–148 Th set fires on 17 of 36 files (those with strong peaks past ~375 Th,
  up to 2.19 widths), the corrected 41–228 Th set on none (at most 1.12). The fixed 62–188 Th
  nitrate set fires on 399 of 612 negative-mode files of both sites (up to 3.8 widths, peaks to
  1,300 Th); the stored records fire on 36/46 and 44/46 files of site B's two modes fitted on
  62–188 Th, with both spans in the message. The low end fires only on records whose lowest line
  sits at 79 Th or higher (14 of 46 files of one mode).
- **Calibrant hygiene.** Per collection × instrument, the share of recent files in which each
  calibrant is matched, and a flag on calibrant peaks with an unresolved neighbour or a ¹³C line
  beside them (MAS-185).
- **Ion-level calibrant entries.** *Parked, out of this plan* (the plan owner, 2026-12-09,
  MAS-1585). A calibrant entry would name the one ion it calibrates on, so that a compound would
  no longer bring an ion for every mechanism of the mode (MAS-186).
  - No set in use needs it. TOF H's set enters its cluster by its whole formula (C13H25NO2).
  - The sets whose compounds brought unwanted ions were not adopted: site B's nitrate proposal and
    site A's nitrate test (milestone 1).
  - MAS-186 is reopened when a set a site adopts needs a real compound with only one of its ions.
- **Drift-tolerant calibrant matching.** Find the calibrants by a consensus in TOF space - the
  mode-0 axis through two candidates of two ions on which the most ions find a peak within the
  residual tolerance - among the strongest peaks within 250 ppm, or within a 500 ppm search window
  when fewer than three ions agree there, instead of within the 100 ppm refine window of where the
  acquisition axis puts each line. The record keeps the pre-fit error and the drift warning against
  the acquisition axis, and adds the search (section 3, "Matching"; MAS-951).
- **Calibration transfer**, if the decision on modes without calibrants picks it: a file whose mode
  has no calibrants takes the parameters of the nearest fitted files of the same instrument and
  polarity, interpolated in time within a window, recorded as `status: transferred` with its
  sources and the gap. A fit of the file itself wins (MAS-187).
- **Collection edits lead to re-calibration.** Editing the compounds of a collection a mode uses
  flags its batches `recalibrate`, as pointing the mode at another collection already does
  (MAS-188).

### 3 · Keep it right

- **TOF thresholds in the quality gate**, from the baseline: post-fit residual, minimum points and
  ions, and the coverage check, before any site moves the gate to `enforce` (MAS-189).
  Set, warn-only as the rest of the bar:
  - *Post-fit residual*: 7 ppm, from 10. In the baseline the stored fits' mean error per
    instrument and mode has a median of 0.5–3.8 ppm and an upper quartile of at most 4.5 ppm. The
    two noisiest modes, TOF H and B1 bromide, have an IQR of 1.6 ppm, which puts the upper fence of
    their own spread (q75 + 1.5 IQR, Tukey's) at 6.6 and 6.9 ppm.
  - *Points and ions*: one more than the model has parameters, by the model the record names:
    three points from three ions for mode 0, four from four for mode 2. A model passes through as
    many points as it has parameters, and a TOF calibrant's place on the axis is its ion (the two
    lines of Br− read it at one place). Until now any two ions passed, so a mode-0 fit on Br− and
    Br3− alone, five lines at two places, was verified. The node never fits on fewer points than
    the model needs (`TOF_MINIMUM_CALIBRATION_POINTS`), so the points floor guards a record, and
    the ion floor is the new check. MAS-183's model check kept mode 2 on most of TOF H's files, on
    five ions.
  - *Coverage* stays at 1.25 widths (MAS-184), and the *kept-line share* at 40% (MAS-586).
  - *Hygiene flags* (MAS-185) are not built yet, so none is set here.
  - On the site files of 2026-10-24 to 11-22 no threshold flags most files of a mode whose fits
    are right, so none moved. 7 ppm adds 3–8% of the files of TOF H's propylamine and B1's
    nitrate modes to what 10 ppm flagged. The ion floor flags a third of B1's bromide fits, all
    flagged by the coverage check already. TOF H's corrected set raises no coverage issue, its old set raises it on every file
    whose strong peaks reach past 375 Th. The counts per instrument are in section 2, "The quality
    bar on site files on 2026-11-23".
- **A calibration trend per instrument**: calibrant residuals and the raw-axis offset over time,
  so a calibrant that starts to read off, or a chemistry change that moves a neighbour onto it,
  shows (MAS-190). On TOF H, 246 and 248 Th moved by 14 and 35 ppm in one week.
- **Regression coverage** (MAS-191): one real TOF specimen per reagent class in use, as small
  derived fixtures committed to the repository (`libraries/tofwerk/tests/data/`, whose README says
  what they hold). Each holds every peak within 200 ppm of a calibrant line, matched or not, the
  file's axis, the calibrants, and the fit the node made at ingest. The full specimens, every peak
  of each file, are kept in the fleet regression corpus (`runs/2026-11-17_mas191-tof-specimens/`,
  `runs/2026-11-19_mas936-tof-specimen/`).
  The tests: a refit of the kept lines with `mz_calibrate` gives the node's parameters and every
  residual; the node's `TofCalibrationHandler` fits each specimen as it did at ingest, to 0.01 ppm;
  and the calibration audit's refit equals the node's to 0.01 ppm. Real calibrants sit well inside
  every threshold, so the loss, the residual tolerance, the refine window and the S/N floor are each
  pinned on a specimen with one thing changed. Nitrate (−), bromide (−) and propylamine (+) are in
  (MAS-936).

### 4 · Re-calibrate existing data

Waits for the release that carries milestone 2 and, per instrument, for its calibrant set
(milestone 1). Section 6. TOF H's 814 nitrate files of 2026-11-10 to 11-17 are left out
(MAS-1688): every refit of them keeps one end of the axis only (milestone 1). They keep their
stored fits until a fit holds both ends.

### Order

0 → 1, per instrument. 0 → the model decision → 2 → 3. 4 runs after 1 and 2 for the instruments
it touches: site A first as the canary, then site B, the internal server last.

## 5. Open decisions

Calls for the plan owner, each a *Decision* issue in the project. The leanings are this plan's, not
the answers.

- **When the TOF fit uses three parameters** (MAS-181). *Decided:* fit both, and keep mode 2 only
  when it lowers the leave-one-out residual by more than a threshold (0.5 ppm proposed), with at
  least four retained calibrants; the comparison goes into the quality block. No new setting.
  *Changed* (2027-01-01, MAS-1805): the node keeps mode 0 for every file, and the comparison stays
  in the quality block. Chosen file by file on calibrants that end at 188–240 Th, mode 2 put files
  minutes apart on axes 25 to 76 ppm apart at 300–500 Th, and overcorrected the curvature mode 0
  leaves there (section 3, "The fit"). The low-end losses are accepted. *Since* (MAS-2006): the
  curvature is followed by one exponent per instrument, measured on ions above the calibrants and
  held in every fit of its files. An instrument has none until one is measured and set.
- **What calibrates files whose mode has no calibrants** (site B ambient and zero, about 16,000
  files) (MAS-178). Options: (a) a calibrant list per such mode from ions ambient or zero spectra
  reliably show (NO3−, HSO4− and their clusters), which needs the customer's chemistry and measured
  presence; (b) transfer from the nearest reagent-mode files of the same instrument; (c) leave them
  uncalibrated and say so in the UI and exports. *Decided:* (b) for multi-scheme instruments, (a)
  where an ambient spectrum carries enough known ions across the range, (c) only as the visible
  interim state. Also open: whether a transferred calibration is marked as such in the record and
  the badge.
- **Which fits lend a calibration transfer** (#3512, MAS-1196). Most negative-mode fits are stored
  below the bar for extrapolating alone, so a transfer from fits that clear the whole bar would
  leave most of site B's ambient and zero files unfitted once the fleet pass re-fits their
  neighbours. *Decided* (2026-11-26): a verified fit whose only issue is `extrapolated` lends; any
  other issue still disqualifies it. Each source in the record keeps its issue codes and calibrant
  span, and a transfer from a source that extrapolates holds one `extrapolated` issue naming the
  source and its span; it stays `transferred` and verified, and the badge keeps its colour. Left
  unchecked: the transferred file's own peaks are not held against the source's span, so the record
  says that a source extrapolated, not how far this file's peaks reach past it. Set aside: sources
  that clear the whole bar, and counting each rule's reach on the sites before choosing.
- **How existing data is re-calibrated** (MAS-192): scope, who runs it, what happens to assignment
  runs and exports made on the old axis, what customers hear and when, and how long the previous
  parameters are kept. *Decided:* section 6.
- **Calibrant sets per instrument** (milestone 1) are applied on the plan owner's word, one
  instrument at a time. *Decided* for site B: keep all five nitrate and bromide sets (MAS-584), and again after the low-end screen
  (MAS-1676).
  *Decided* for TOF H's nitrate files: the shared collection (MAS-1174), and after the screen
  under mode 2 on the site's own node, no refit: they stay stored as they are, out of the holiday
  pass (MAS-1688, milestone 1).
- **Ion-level calibrant entries** (MAS-1585). Build them, keep entering a cluster by its whole
  formula, or park the work. *Decided:* parked, out of this plan. A cluster is entered by its whole
  formula until a set a site adopts needs a real compound with only one of its ions (milestone 2).
- **Which axis a TOF record reports as its acquisition axis** (MAS-1660, #3494): the calibration
  attributes, as MAS-937 builds it; the stored `MassAxis`, fitted once per file to a mode; or the
  attributes with their disagreement with `MassAxis` kept on the record. Open. The leaning is the
  attributes, unchanged: none of 3,165 sampled site files disagrees (section 3, "The acquisition
  axis against `MassAxis`"), and the disagreement moves no fit, only the offset the trend reports.
- Related, in the assignment quality plan ([`assignment_quality_plan.md`](assignment_quality_plan.md)):
  the calibrant cap and the offset term live in the same node and the same quality block (MAS-53,
  MAS-145); the cap's TOF default is off.

## 6. Re-calibrating existing data

About 50,000 customer TOF files are in scope (the census in section 2): their calibration comes
from a set that stops far below their analysed range, from the acquisition software alone, or from
nothing at all.

**Why it is cheap.** A TOF fit is absolute (section 3). Re-calibrating a file is a refit from its
stored peak TOF indices followed by an apply, which recomputes every m/z axis of the file from the
TOF index. No peak re-detection, no re-conversion, and an earlier fit is restored bit for bit from
its parameters.

**Readiness** (MAS-193, 2026-11-18). A read-only census of every TOF file on every server, from
the database and the filestore: the database through the read-only role, the filestore as an
unprivileged user that can only read it. Every file's directory and its stores' metadata were
looked at; on up to three files a month per instrument the peak store was also opened and its
`tof` and `mz` coordinates read (144 files). The classes:

- *Refit-ready*: a source (`data.h5` or `signal.zarr`), `.props`, and a peak store with the `tof`
  coordinate, every variable the refit loads, and at least one peak.
- *Re-detect first*: a source and `.props`, but no peak store, an unreadable one, or one without
  `tof` or another variable the refit loads.
- *No peaks*: an empty peak store, no source, no `.props` or no directory.
- *Not read*: the directory is closed to the census's user. The runner reads as the app does, so
  this says nothing about the file itself.

The table splits the refit-ready files by what the refit has to fit against. *Fittable*: a
mode with a calibrant collection, the refit's scope (MAS-192). *No calibrants*: every mode of the
file is without a collection, or the file has no sample and so no mode. These have the stores
but nothing to refit against, and wait for calibration transfer (MAS-187).

| Site | Instrument | Files | Months | Refit-ready, fittable | Refit-ready, no calibrants | Re-detect first | No peaks | Not read | No sample | Parked | Assignment runs |
| -- | -- | --: | -- | --: | --: | --: | --: | --: | --: | --: | --: |
| A | TOF H | 3,072 | 2026-04 to 11 | 2,257 | 1 | 0 | 0 | 814 | 1 | 16 | 0 |
| A | TOF M | 4,681 | 2026-08 to 11 | 3,796 | 0 | 0 | 0 | 885 | 0 | 0 | 0 |
| B | B1 | 22,473 | 2026-05 to 11 | 15,584 | 1,325 | 0 | 5,564 | 0 | 0 | 498 | 0 |
| B | B2 | 20,127 | 2026-05 to 11 | 9,037 | 4,819 | 0 | 6,271 | 0 | 3 | 954 | 0 |
| B | B3 | 7,061 | 2025-09 to 2026-11 | 6,949 | 2 | 50 | 60 | 0 | 12 | 1 | 0 |
| internal | eight test TOFs | 2,241 | 2017-10 to 2026-03 | 2,231 | 1 | 0 | 9 | 0 | 0 | 0 | 0 |

The classes add up to the files on every instrument. Of the 46,002 refit-ready files, 39,854 are
in a fittable mode and 6,148 are not: 6,142 in modes without a collection (B1 1,325, B2 4,816,
one internal instrument 1) and 6 with no sample (B2 3, B3 2, TOF H 1). *No sample*: files with
no sample item, so no mode; all of them are in the class their stores give. *Parked*: files at `calibration_failed`.
The census takes each file's instrument as stored, so it counts eight internal instruments where
section 2 named five.

**Record kinds** per site, the census of section 2 a month on:

| Site | TOF files | Node `ok` | Node `poor` | Legacy, bare | Legacy, verified | Unfitted | Failed |
| -- | --: | --: | --: | --: | --: | --: | --: |
| A | 7,753 | 7,315 | 395 | 0 | 27 | 1 | 15 |
| B | 49,661 | 14,279 | 3 | 13,692 | 16,889 | 4,794 | 4 |
| internal | 2,241 | 62 | 0 | 9 | 2,161 | 9 | 0 |

- **No peaks is the ambient and zero modes of B1 and B2.** 11,791 of site B's 11,895 empty peak
  stores are in B1's ambient mode and B2's two ambient/zero modes, which have no calibrant
  collection. The other 104 are in reagent modes: 7 on B1, 37 on B2 and 60 on B3. The internal server's 9 are the unfitted files of one instrument. A refit
  has nothing to read on these files; calibration transfer (MAS-187) can still give them an axis.
- **The oldest files hold.** Every peak store is zarr v2 with consolidated metadata and a `tof`
  coordinate, and every file with a peak store has `sum_signal.zarr`. On every file opened the
  `tof` values were finite and inside the sum signal's axis, float64 but for 6 internal files
  (float32). The exception is B3's first month, 2025-09: 50 peak stores lack `peak_id`, so those
  files need re-detection first. `sparsity` is missing from
  4,702 stores on site B and 2,160 on the internal server; a read rebuilds it, so it blocks
  nothing. No store has a per-stream `stream` variable.
- **The parked files** are explained. On site B, 1,451 are in a mode without a calibrant
  collection: 497 in B1's ambient mode, 950 and 4 in B2's two ambient/zero modes. One B1 and one
  B3 file failed the fit. On site A, 15 TOF H files from 2026-10 failed the fit. One from 2026-04
  is parked because its mode had no collection, though it has one now and the file a node record.
  Every parked file has the stores a refit reads. The 1,451 in modes without a collection wait for
  calibration transfer (MAS-187); the 17 failed fits and the TOF H file whose mode has a
  collection now are in the refit's scope.
- **No site has a peak-assignment run on a TOF file**, so the derived stale check of MAS-192 is
  not needed before any site's run.
- **Not read on site A: the November files.** Their directories are closed to an unprivileged
  user, as TOF H's were for MAS-183. Every earlier file of both instruments is refit-ready, and
  all 1,699 have node records, so they are most likely refit-ready too.
- **Stored m/z against the record.** On each file opened, the largest gap between a stored peak
  m/z and the m/z the record's parameters give its TOF index. Sites A and B: 76 of 98 files within
  0.1 ppm, 14 with no peak to compare, and 8 more than 100 ppm off. The internal server: 29 of 46
  within 0.1 ppm, 3 with no peak, and 14 legacy files 5 ppm or more off. On those files the stored
  axis is not the one the record describes. A refit recomputes every m/z from the TOF index, so
  this does not block it, but their dry-run shift will be large. The cause was not read.
- **The other five servers.** Two have no TOF file. On the other three the census stopped before
  it counted any file: two could not open their filestore, and the third was not run. The census
  of section 2 counts no TOF there.

**The runner** (MAS-195), beside the audit tool, on the pattern of the paced re-process driver of
the composite-cut rollout (MAS-90: 7,358 files on one site in ten hours). Built as the maintenance
script `recalibrate_tof` (the operator's steps are in
[maintaining.md](../maintaining.md#re-calibrating-a-tof-instruments-stored-files)):

1. Refit and apply with the node's own handler, under the instrument's current calibrant set and
   model, newest first, in batches with a gap between them and a backlog guard. It applies what
   the node would apply at ingest under the site's gate, but never replaces an `ok` fit with a
   `poor` or failed one: such a file keeps its record and is listed in the ledger. The `ok` fit
   is judged by today's bar too (MAS-1197): a `poor` fit is held back only for an issue the old
   record does not raise, so a record stored `ok` before the bar tightened (MAS-189's 7 ppm and
   three ions) does not keep a fit that fails it for the same reason. A record whose quality
   block cannot be judged holds back a fit with any issue; `extrapolated` is judged for both on
   the fit's strong peaks.
2. A per-file ledger: old and new parameters, record version, residuals. It is kept for good,
   where the site's backup covers it.
3. Idempotent: a file whose record already carries the target collection version and node version
   (from MAS-182's record) is skipped, so a stopped run resumes.
4. A dry run that only reports the axis change per mass band each file would get.
5. Roll back a file or a batch from the ledger.
6. Rematch what it applied, in the same pass, a batch at a time and under the same backlog guard.
   Applying a fit clears the file's matches and only flags its batches `rematch` (section 3);
   nothing refreshes them by itself. The runner touches no peak-assignment runs; it lists those on
   the files it applied.

How it does each, as built:

- **The fit and the apply are ingest's.** A run calibrates each file through `calibrate_with_retry`,
  the pipeline's own loop, which now takes a caller's last word on a fit before it is applied
  (`before_apply`). The runner's turns down a `poor` fit over an `ok` record, and records what the
  file had before any fit it lets through. On a copy of the regression corpus, a file the runner
  calibrated and the same file calibrated by the pipeline's loop end with the same record, `.props`
  and axes, bit for bit.
- **The target** of a mode is its collection's id and isotopes hash and the node's version, as a
  record since MAS-182 carries them (`quality.collection`, `quality.node_version`).
- **The dry run** refits with the audit's read-only handler, in the attempts ingest makes
  (`calibration_attempts`, which both read). On an internal copy of 70 TOF files it gave every file
  the audit's `collection/node` fit, and so the same axis change in every band.
- **One attempt on a TOF file** (MAS-1765). Ingest used to retry a file with too few calibrants at
  twice the tolerance, up to 960 ppm. On a TOF the tolerance is also how closely the calibrants
  must agree on one axis, and since node version 3 the search covers a drifted axis by itself. So
  a retry only let calibrants count that agree less well. In a dry run on the internal server
  (2,171 fits over eight TOFs) five fits needed a wider tolerance, and all five missed the bar on
  `residual`. In four of them a peak 101 ppm from a labelled calibrant the files did not carry
  passed as it at 120 ppm. Now a TOF file gets one attempt, at the mode's tolerance, in ingest
  and in the dry run alike. That change kept node version 3: a fit made at the first attempt is the
  same as before, and a new version would put every re-calibrated file off target. Node version 4
  came with MAS-1810's search and MAS-1805, which keeps mode 0 for every file (section 3).
- **A rollback is bit for bit** whatever the old record was. An applied fit gives its axes back by
  itself. The converter's record does not: its coefficients count samples from the start of the raw
  file's axis, which the converter cut, so the stored axes are the record's from the index the cut
  ended at, which the runner finds and checks, and the peaks' m/z are where detection placed them,
  which no record gives back. Those are kept beside the ledger.
- **Modes without calibrants** follow as the runner's second step (MAS-1007), once the selection's
  fittable files are on target: a file the run did not reach, one a limit left, one that ended in
  an error or with an apply left open holds it back; one the live ingest is processing does not.
  Each file of a mode without calibrants then takes calibration transfer (MAS-187), newest first,
  under the same batches, gap, backlog guard, `STOP` and ledger lock as a refit. The transfer's own
  pieces choose and build it (`candidate_sources`, `nearest_sources`, `transferred_record`) and
  `calibration_mz_apply` applies it as `calibration_mz_transfer` does, with one narrowing: only a
  neighbour on target lends, so a transfer reads the new parameters. A neighbour off target lends
  nothing, and the next file on target on that side lends instead. A transferred record is on
  target when its `transfer.sources` names the files the step would take it from now and its
  `fitted_at` is no earlier than theirs: a second run does nothing, a stopped one resumes, and an
  ingest transfer made before its neighbours were refit, or from one side only, is made again.
  Its ledger events are a refit's, with `step: "transfer"` and the sources and their time gaps,
  so a rollback puts a transferred file back as it does a refit. The dry run plans each transfer
  read-only and counts the files it would transfer from two files and from one, those with no
  fitted file within the window, those whose neighbours are not on target, those that cannot
  take a transfer and why, and those already on target.

**The run** (MAS-196), on the plan owner's word, one site at a time: site A first as the canary,
then site B, the internal server last, each measured with the audit tool before and after. Within
an instrument the reagent modes go first. Its modes without calibrants follow as the runner's
second step, in the same run, so that a transfer reads the new parameters. The
internal server's legacy test files are refit only where the readiness census classes them
refit-ready, and the rest are left as they are, with no re-detection. An instrument is done when no
batch the runner touched is left at `rematch`. TOF H's nitrate files stay out (MAS-1688). The
runner cannot leave out a mode, and it holds a refit back only from an `ok` record, so TOF H's step
runs with `TOF_RECAL_TO=2026-11-09`, and its dry run must list no TOF H file after that day.

**What customers hear** (MAS-197): per instrument, a short note through the plan owner before the
run, from its dry run: what changes, over which acquisition dates, how far each mass band moves,
the run window during which matches are rebuilt, and what to re-check. That includes the analysis
batches that hold the instrument's files: during the run each is rematched again and again, its
samples are without matches for minutes at a time, a user's own rematch of it waits, and each
rematch brings its modes and collections current, so a collection edited since it was last
matched shows in its results too (`docs/maintaining.md`, "What users of analysis batches see").
After the run, one line
that it is done, with the ledger's numbers where they differ from the dry run.

**Decided** (MAS-192, 2026-11-05):

- **Scope:** every TOF file with a fittable mode, with no ppm threshold. The dry run computes each
  file's shift anyway, so a threshold would only skip the apply and the rematch, and it would leave
  files on records without MAS-182's block, which the runner's skip key would offer again on every
  run. Legacy files, with the acquisition software's calibration only, are in. One pass, after the
  release that carries milestone 2; a later node version does not start another.
- **Who:** the plan owner, per site, with the runner; not automatically after a release.
- **Matches** are rebuilt by the runner (item 6 above).
- **Peak-assignment runs** are not flagged by the runner. A run stores what its own ledger measured
  (`mass_calibration`), not the calibration of the file it read, so there is nothing to compare,
  and peak assignment is off by default since v1.8.0. The readiness census counts the runs on TOF
  files per site. If a customer site has any, a derived check lands before that site's run: a run
  stores a hash of its file's calibration parameters and shows as made on an earlier calibration
  when the hash differs. Derived rather than written by the runner, because a manual
  re-calibration or a collection edit makes a run stale the same way.
- **Exports** are left alone; the customer note names the dates covered.
- **Corpus specimens** taken from a site before its run carry the old axis, and are re-taken or
  re-baselined after it. The TOF specimens of the regression coverage (MAS-191) are taken after
  the run.
- **Previous parameters** are kept for good in the ledger, not for 90 days. A TOF fit's parameters
  stay valid indefinitely (the axis is recomputed from the TOF index, and re-detection does not
  change that), the whole ledger is tens of MB at most, and it is the only record of
  what a file read before.
