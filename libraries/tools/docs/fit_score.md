# The Match Fit Score (v2)

*Reference for `mascope_tools.composition.heuristic_filter.score_pattern_v2`
(`SCORE_VERSION = 2`).*

## 1. What it is — and what it is not

The match score answers exactly one question:

> **How well does the observed data fit the predicted spectrum of *this* assignment?**

It is a **fit-quality measurement** on $[0, 1]$ (1.0 = perfect fit), computed per ion
from its isotopologue peaks. It is deliberately:

- **competitor-blind** — it knows nothing about alternative formulas that might explain
  the same peak;
- **not a probability of correctness** — mass alone cannot prove a composition
  ([Kind & Fiehn 2006](https://bmcbioinformatics.biomedcentral.com/articles/10.1186/1471-2105-7-234)),
  so "is this the *right* formula among the ones that fit?" is a separate
  **identification-confidence** layer (a distinct workstream that builds on this score);
- **deterministic and reproducible** — the same spectrum always yields the same score,
  with no dependence on a trained/calibrated model.

This separation is the central design decision: the score is the *pure-math measurement*;
chemistry, instrument context, and candidate arbitration are layered on top and never
folded back into it.

## 1a. Role in the peak-centric pipeline

The fit score is the **scoring engine** of the peak-centric assignment paradigm
([`peak_assignment_paradigm.md`](../../../docs/dev/peak_assignment_paradigm.md)): it ranks
candidate compositions per peak in **Stage A** (known/database compositions) and **Stage B**
(untargeted `find_compositions`). "Find the best-fitting known composition; if none fits well
enough, fall through to untargeted" is exactly *highest fit score in Stage A, gated by a
threshold*. The value persists as the `PeakAssignment` fit column; the confidence **tier**
(assigned / candidate / …) is decided by the separate confidence layer
([`assignment_confidence.md`](../../../docs/dev/assignment_confidence.md)).

**Wired into the engine (landed).** The peak-centric engine
(`api/new/peak_assignments/`) adopts the fit score *deliberately* as its scoring —
unconditionally, not via the legacy `MASCOPE_MATCH_SCORE_VERSION` switch:
- **Stage A** (`engine.score_ions_by_fit`): the per-ion fit score (`ion_score_v2` →
  `score_pattern_v2`) over each ion's full isotopologue envelope with the sample's fitted
  mass accuracy, replacing the targeted matcher's per-isotopologue
  `abundance_term · mz_term`. Every ion of the frame is scored in one pass
  (`ion_scores_v2` → `score_patterns_v2`, the many-envelope form, equal to the per-ion
  call to the rounding of a sum). Run after `apply_match_params`, so tolerance / intensity-floor
  gating carries into the fit. It scores with **real per-peak SNR** because it computes the
  isotopologue rows itself; the paths that *read* them back from the database have no SNR
  and score in the no-SNR mode of §3.3a (see §6).
- **Stage B** (`engine.untargeted_matches_to_peak_assignments`): two measurements, and
  they answer different questions. `assign_compositions` scores every candidate's envelope
  against the peak list (`match_isotopic_pattern`), at the sample's own mass width and with
  its own noise where the peak list carries a `signal_to_noise` column, and that is what
  RANKS the readings of a peak. What a committed row is TIERED on is the winner measured
  again as an ion, through the Stage A chain above (`judging_loop._seeded_rescore` →
  `seeded_scoring.score_seeds`): one `compute_match_isotopes` pass per sample with the
  run's gating, scored at the run's measurement model. Only that one number reaches the row: the two are the same fit on two
  frames, so a second score on the row would name a version that no longer differs. What
  the row does record beside it is `provenance.base_snr`, the noise the finder's
  detectability gate judged its absent lines against.
- **Tier bands (landed):** the confidence-tier bands no longer sit on the fit scale. They
  sit on **evidence** — fit × chemical plausibility, the product both stages already
  arbitrate a contested peak in — at `assigned_threshold = 0.75` /
  `candidate_threshold = 0.45` on `PeakAssignmentConfig`
  (`api/new/peak_assignments/config.py`). Only the scale moved: the key names and the
  shape of the `tier_bands` a run records are unchanged, and the fit is half of the
  product rather than a casualty of it — it stays the stored pure measurement. The bands
  sit below the legacy `match_params` 0.8/0.7, and they came down further with the
  multiplication, since plausibility ≤ 1 and weighting can only move a row down. How far
  was settled by sweeping the pair over a real ledger of 77,911 tiered rows rather than by
  taste: plausibility is a spike at 1.0 with a thin tail (92.8 % of tiered rows score
  exactly 1.0), so 0.75/0.45 was the pair closest to the split it replaces — assigned
  85.38 % against the 84.08 % fit-tiering at 0.8/0.5 gave, with 6.93 % of rows changing
  tier in both directions. Directional, not calibrated. The upper field also accepts its
  old name `identified_threshold` as a validation alias: the config is built from the
  assign request body, so a client pinned to the pre-rename name still tiers the run the
  way it asked instead of silently falling back to the default. One pair covers both
  stages, and now on one scale: the sweep ran while Stage B's fit was the v1 degradation
  above (holding the upper band at 0.80 would then have cost Stage B 5.3 % of its assigned
  rows and Stage A only 0.5 %), and Stage B is now tiered on `ion_score_v2` like Stage A,
  so per-stage bands are moot. Still open: recalibrating those bands per
  instrument once verification labels accumulate.

**Naming.** This is being renamed `match_score` → **`fit_score`** across the schema/API to
say plainly that it measures *fit*, not identification.

**Default (legacy targeted path).** `MASCOPE_MATCH_SCORE_VERSION` defaults to **1** so the
existing targeted match behaviour is unchanged; the fit score (`=2`) is adopted
*deliberately* — as the peak-centric engine's scoring — rather than by silently flipping the
legacy default. It also degrades gracefully: where a lighter aggregation path lacks the
per-isotopologue evidence, scoring falls back to v1.

One path used to escape that switch: the on-demand composition search
(`api/new/cheminfo`) scored every candidate with `ion_score_v2` unconditionally, so an
existing user-facing feature reported fit/tier/plausibility instead of the legacy match
score regardless of `MASCOPE_MATCH_SCORE_VERSION`. It is now gated on the peak-assignment
feature flag — see
[`peak_assignment_paradigm.md`](../../../docs/dev/peak_assignment_paradigm.md) §5.1.

**The on-demand composition search takes its mass sigma from the instrument, not from
the candidates.** `api/new/cheminfo/service.py` rescores each candidate with
`ion_score_v2`, and the fit score's mass term needs the instrument's mass accuracy.
Stage A can *fit* it (`fit_sample_mass_accuracy` over every isotopologue the library
matched across the spectrum), but the search cannot: its rows are the candidates for a
single m/z, spread across `±mz_precision` by construction, so a fitted sigma would
measure the search window and flatten the mass term to near-uniform. It uses the
sample's resolved `match_params.mz_tolerance` read as a ~3σ window (≈1.7 ppm Orbitrap,
≈5 ppm TOF) instead, and **reports no fit score at all** when no tolerance is
resolvable — `score_pattern_v2`'s own `FALLBACK_SIGMA_PPM = 2.0` is Orbitrap-only and
would collapse every candidate on a TOF sample. (Recorded here on 2026-10-22 from the
retired `docs/dev/handoff_fit_score_and_assignment.md`.)

## 2. Scientific rationale

High mass accuracy alone is insufficient to determine elemental composition: even at
<1 ppm the number of formulas within tolerance grows quickly with mass and heteroatom
count, and a measurement at 3 ppm **plus** 2 % isotope-abundance accuracy outperforms a
hypothetical 0.1 ppm instrument with no isotope information
([Kind & Fiehn 2006](https://bmcbioinformatics.biomedcentral.com/articles/10.1186/1471-2105-7-234)).
The fit score therefore scores the **whole isotope pattern**, not just the monoisotopic
mass: each predicted isotopologue contributes mass *and* relative-intensity evidence.

The construction is inspired by the probabilistic isotope-pattern matching of **SIRIUS**
([Böcker et al. 2009](https://academic.oup.com/bioinformatics/article/25/2/218/218950);
[Dührkop et al. 2019](https://www.nature.com/articles/s41592-019-0344-8)), where mass
deviations are modelled as normal distributions and the pattern is scored as an unweighted
product of per-peak likelihoods, with intensity errors on a log scale. v2 departs from it:
it combines the lines as an abundance-weighted geometric mean (§3.5), reads intensity as a
Gaussian on the linear share (§3.2), charges a detectable absent line a fixed penalty
(§3.3), and adds detection-limit awareness (real signal-to-noise) and resolution-aware
mass widths so the same score is valid for both Orbitrap and TOF instruments. Those parts
are Mascope's own.

### Why v2 replaced v1

The legacy score was a fixed linear blend — $0.6\cdot\text{mass} + 0.2\cdot\text{cosine}
+ 0.2\cdot\text{intensity}$ — averaged over *matched* peaks only, with a hard 5 ppm mass
window. It (a) ignored predicted peaks that should have been visible but were not, (b)
judged intensities without reference to noise, and (c) used an instrument-agnostic mass
window. v2 fixes all three. On the demo golden set, ranking ROC-AUC improves 0.876→0.890
and held-out calibration ECE 0.020→0.0069 (see
`tooling/score_eval/DESIGN.md`, which is untracked scratch — it lives in the author's
worktree, not the repo).

## 3. The model

Inputs, per predicted isotopologue $i$ (index $0$ is the **anchor** — the line every other
is measured against, and the one $p_i$ is normalised to. The targeted path orders the
pattern by descending predicted abundance, so its anchor is the most abundant
isotopologue, which for a bromine- or chlorine-rich ion is not the monoisotopic one; the
composition finder anchors on the monoisotopic line, the peak its candidates were
enumerated for, and then $p_i > 1$ for a brighter isotopologue. Every term below is
anchor-relative, so both orderings are correct as long as the caller is consistent):

| symbol | meaning |
|---|---|
| $p_i$ | predicted relative abundance (base-normalised, $p_0 = 1$) |
| $e_i$ | observed mass error in ppm (offset-centred: the fitted $\mu$ is subtracted) |
| $o_i$ | observed intensity ($o_i = 0$ if no peak matched) |
| $s_i$ | observed signal-to-noise of the matched peak |
| $\sigma$ | instrument mass-error std in ppm (`sigma_ppm`) |

**A line is a peak the file can resolve.** On a TOF the one peak at the 13C position also
holds the 15N, 2H and 17O lines a few mDa away, so a predicted line per isotopologue
would read that peak high against the 13C share alone. The composition finder therefore
predicts one line per peak the file can separate, at the file's own resolving power when
the run can read one (`heuristic_filter.merge_unresolved_lines`, carried on
`PatternScoring.resolution`). From the brightest line not yet taken, every line not yet
taken within half a FWHM either side of it is one line: $p_i$ is the sum of their shares
and its m/z their abundance-weighted centre. The envelope's floor then applies to these
lines, and a line under it that sits less than one FWHM from a kept line is added to that
line rather than dropped: one peak of that width does not separate the two (#2591; the
15N line of C4H8NO+ at a resolving power of 8000 is 6.3 mDa from its 13C line, where
half a FWHM is 5.4 mDa). Before that fold, the lines under the floor are grouped among
themselves the same way, from the brightest, but one FWHM either side: a group whose sum
clears the floor is one kept line, at its members' abundance-weighted centre (#3027; the
33S and 15N lines of C6H12N2O2S+ at 40000, 0.79 % and 0.73 % of M0, are 2.4 mDa apart
where a FWHM is 4.4 mDa). The targeted path's TOF library groups its lines the same way
(`heuristic_filter.group_unresolved_lines`, at a resolving power of 10,000) and folds a
line under 1 % of its most abundant one into a line over it less than one FWHM away
(`heuristic_filter.fold_targets`), but does not group its lines under 1 % among
themselves first (#3163). It drops nothing: a line under 1 % with no such
neighbour stays a line of its own, down to 0.001 % (#2587). A file with no
resolution read is scored one line per isotopologue.

**Guard.** If the anchor is absent ($o_0 \le 0$) the score is $0$ — with nothing to
measure the envelope against there is no assignment.

### 3.1 Mass likelihood (Gaussian, resolution- and SNR-aware)

$$ L^{\text{mass}}_i = \exp\!\left(-\tfrac{1}{2}\left(\frac{e_i}{\sigma_i}\right)^2\right),
\qquad \sigma_i = \sqrt{\sigma^2 + \left(\frac{k}{s_i}\right)^2} $$

A Gaussian in ppm, as in SIRIUS, but with a **per-peak width**. The fixed part $\sigma$ is
the **instrument's measured mass accuracy**, fitted per sample from the matched peaks' mass
errors (robust median/MAD) and combined in quadrature with a fixed tolerance of 0.5 ppm
(`PRED_SIGMA_PPM`). The tolerance is chosen, not measured: it keeps ordinary mass scatter
from marking a right formula down. Right matches do not need it to cover their scatter: on
two of the bench's three Orbitrap sets the confirmed rows scatter as the fitted width alone
says (MAS-1889). The reference engine scores with the same width, and the level's 0.80 bar
assumes it, so the value was kept (MAS-1985). Fitting the width per sample makes the score
**resolution-fair** (a 2 ppm error is near-perfect on a ~10 ppm TOF but poor on a ~1 ppm
Orbitrap). The second part is an **SNR-dependent centroiding term** $k/s_i$: a
weak peak's centroid is *legitimately* less precise, so its mass error should not be judged
against the tight high-SNR width. The demo goldens confirm this cleanly —
$\sigma_{\text{mass}}^2 = \sigma_{\text{floor}}^2 + (k/\text{SNR})^2$ with
$\sigma_{\text{floor}} \approx 0.23$ ppm and $k \approx 2.36$ ppm (`MASS_SNR_K`) — so mass σ
falls from ~0.63 ppm at SNR≈4 to ~0.10 ppm at SNR>1000. High-SNR peaks are unchanged
($k/s_i \to 0$). On the golden set this lifts ranking (top-1 contested 0.706→0.723) and,
especially, the low tail of correct-assignment scores (p10 0.45→0.50) — the trace
isotopologues that were over-penalised — while ROC-AUC and calibrated ECE hold. The fallback
`FALLBACK_SIGMA_PPM = 2.0` is Orbitrap-appropriate and *wrong* for TOF — always pass the
fitted $\sigma$. Under SNR 5 this term alone is wider than the confirmed rows scatter on
two of the bench's three Orbitrap sets, and on a TOF it adds next to nothing (MAS-1889).

### 3.2 Intensity likelihood (noise-propagated tolerance)

Let $r_i = o_i / o_0$ be the observed abundance relative to the base peak. The tolerance on
$r_i$ comes from **propagating each peak's noise** through the ratio (the relative error of a
quotient is the quadrature sum of the relative errors, and $\delta o / o \approx 1/\text{SNR}$).
That is the additive noise the signal-to-noise is measured against. There is no ion
shot-noise term, and nothing for TOF detector saturation or Orbitrap space charge and
peak coalescence:

$$ \sigma^{\text{rel}}_i = \max\!\left( r_i\sqrt{\tfrac{1}{s_i^2} + \tfrac{1}{s_0^2}},\; 0.05\,p_i,\; 10^{-3}\right), \qquad
L^{\text{int}}_i = \exp\!\left(-\tfrac{1}{2}\left(\frac{r_i - p_i}{\sigma^{\text{rel}}_i}\right)^2\right) $$

So a weak, noisy isotopologue is judged loosely (its ratio is uncertain) while a strong,
clean one is judged tightly — rather than a single global intensity tolerance. The floors
($5\%$ of predicted abundance, and $10^{-3}$) prevent over-confident penalties.

**The run's own tolerance (§3.2a).** The equations above are the score at today's
tolerance. A run of the peak-assignment engine fits how well it measures a share and
passes it as `tolerance`; then $p_i$ in the numerator is replaced by the nearer end of
an admitted band and the $5\%$ floor by the tolerance's floor. See §3.2a.

The base peak carries only mass evidence ($L_0 = L^{\text{mass}}_0$, since $r_0 \equiv 1$);
every other **matched** peak contributes $L_i = L^{\text{mass}}_i \cdot L^{\text{int}}_i$.

### 3.2a The envelope tolerance, fitted per run

The $5\%$ floor says an instrument reads a clean line's share to $5\%$. On an Orbitrap
that does not hold for a dim line. A scan keeps a centroid only where it clears that
scan's floor, and the file's peak list averages the scans, so a minor line near the
floor is read diluted by the scans it missed, or not found at all. Measured on the gate
sets' committed 13C lines (`docs/dev/assignment_quality_plan.md`, step 5.3), by height:
a median $0.72$ to $0.92$ of the share at an expected SNR of 3 to 10, $0.87$ to $0.92$
at 10 to 20, $0.97$ from 50 up, and at 3 to 10 most of the predicted lines absent from
the list. The reference engine's 0.10 line reads the same censoring and fits a response
per file; this is its form (decision 32).

`tolerance` (`mascope_tools.composition.envelope_tolerance.EnvelopeTolerance`) carries
a band of admitted share per bin of expected SNR $p_i s_0$, a centre $c$, a floor $f$
and a detectability threshold. A matched line is charged only for how far its share
lies outside the band $[\ell(p_i s_0),\, 1 + c]\, p_i$:

$$ d_i = \begin{cases} r_i - \ell_i p_i & r_i < \ell_i p_i \\ r_i - (1+c)\,p_i & r_i > (1+c)\,p_i \\ 0 & \text{otherwise} \end{cases},
\qquad \sigma^{\text{rel}}_i = \max\!\left( r_i\sqrt{\tfrac{1}{s_i^2} + \tfrac{1}{s_0^2}},\; f\,p_i,\; 10^{-3}\right),
\qquad L^{\text{int}}_i = \exp\!\left(-\tfrac{1}{2}\left(\frac{d_i}{\sigma^{\text{rel}}_i}\right)^2\right) $$

The run fits it on its own committed envelopes, in the form its instrument class takes:

- **Orbitrap-class: a response curve per file.** The 13C lines' observed / predicted
  share, binned by expected SNR (3, 10, 20, 50, 100 and up); per bin the median and the
  20th percentile, made non-decreasing in SNR by pool-adjacent-violators and capped at
  $1$. $\ell$ is the 20th percentile, $c = 0$, $f = 5\%$. A bin with too few lines
  takes the end of the nearest bin above it that has one, and above the last such bin
  the band is the share alone. The same lines set the detectability threshold, in
  place of $k_{\text{detect}}$: an absent line is charged from the lowest bin in which
  at least half the predicted 13C lines are in the list, where a bin below it falls
  short of that. Counted from the bottom, a short bin above one that holds its lines
  is charged as today. Where every bin falls short, the threshold is above the
  highest.
- **TOF: a centre and a width per run** of the committed lines' relative error
  $r_i/p_i - 1$ (median and scaled MAD). $\ell = 1 + c$, so the band is the single
  point the centre moves the share to, and $f$ is the width where it is wider than
  $5\%$. A line $15\%$ under its share with the centre $3\%$ under at a fitted $12\%$
  width is a one-sigma miss. $k_{\text{detect}}$ stays at 3.

A file with too few lines for a curve of its own takes the curve fitted over its lines
and those of its batch's files that share its acquisition settings, then today's
numbers. The SNR terms stay as they are: they only ever widen. Without a base SNR a
line has no place on the curve and is read at today's band. With `tolerance=None` (or
the default `EnvelopeTolerance()`) the score is exactly the one above. The engine's side
is `server/backend/.../peak_assignments/envelope_fit.py`; the run records what it
fitted under `config.envelope_tolerance`, and `EnvelopeTolerance.from_record` rebuilds
it from that record.

The composition finder's matcher (`heuristic_filter.score_ion_envelope` and its bulk
form) decides before the score whether a peak in a line's m/z window is the line at
all: it keeps it where its share reads within $40\%$ of the prediction
(`ISOTOPE_MATCHING_INTENSITY_TOLERANCE`), and the score sees any other as absent. On a
file with a curve the window opens down to $\min(0.6,\, \ell(p_i s_0))$, so a
censored line the curve admits is matched rather than charged as a miss
(mascope#2502). Its upper end stays at $1.4$, the guard against an unrelated peak, and
a line whose base SNR is missing or not above 0, which the score reads as unknown
too, keeps the fixed window.

### 3.2b A line read by its scan presence (3.5d)

The curve models a loss that a raw Orbitrap file's peak store counts instead: per peak,
the scans holding a centroid within half its width, $n$, of the $N$ scans averaged
(`n_scans`, `n_scans_total`; `mascope_signal.peak.N_SCANS`). Where the caller passes them
(`n_scans`, `n_scans_total`, one per line, as `observed_snr` is), a matched line whose
anchor is counted too is read at its mean per scan
(`mascope_tools.composition.scan_presence`).

A scan reads a line at $x \sim \mathcal{N}(\mu_i, 1)$, in units of the scan's noise, and
keeps it where $x \ge F$, the per-scan floor (§3.3). The averaged list holds the kept
scans' sum over every scan, at an SNR $s_i$ that is the mean per-scan SNR over the kept
scans times $n_i/\sqrt{N}$ (`OpenTFRawBackend.average_centroids` scales it so; the vendor
library reads its SNR off the noise-reduced averaged spectrum), so the scans that keep the
line read it at $\bar x_i = s_i \sqrt{N} / n_i$. They are its upward fluctuations: $\bar
x_i$ overshoots $\mu_i$ as the mean over every scan undershoots it. $\mu_i$ is the
censored-normal (Tobit) maximum-likelihood estimate with known noise (Tobin 1958; Amemiya
1984), the root of

$$n_i\,(\bar x_i - \mu_i) = (N - n_i)\,\frac{\varphi(F - \mu_i)}{\Phi(F - \mu_i)}$$

which is unique, the log-likelihood being concave in $\mu_i$; Newton's steps from $\bar x_i$
reach it from above. The line at its mean per scan is $o_i \mu_i \sqrt{N} / s_i$, which is
$o_i$ where $n_i = N$, and

$$r_i = \frac{o_i\, \mu_i / s_i}{o_0\, \mu_0 / s_0}$$

the line's mean per scan against the anchor's. It is held to the predicted share itself:
the band of §3.2a, which allows for the dilution this takes out, is the fallback for a
line without counts, and for one that some scans missed and that has no SNR or that the
estimate puts at or below the noise ($\mu_i \le 0$). The SNR terms are the same, on $r_i$.
The composition finder's matcher keeps its fixed window for such a line, without the
curve's lower end, for the same reason.

Under the floor model the median of $r_i / p_i$ over simulated lines is $0.99$ to $1.00$
from 20 scans up at every presence and $0.99$ to $1.08$ on four. The mean over the kept
scans, $(o_i / f_i) / (o_0 / f_0)$ with $f = n/N$, reads $1.40$ at half presence and $1.76$
at $0.31$; the mean over every scan reads $0.70$ and $0.54$. Three things the model does not
hold move the estimate:

- **The floor.** $F$ is the demo raws', one number for every file. Read at $F = 2$ on a
  file whose scans keep lines from 3, a line kept by $30\%$ of the scans reads $0.77$ of
  its share and by half $0.86$; on one whose scans keep them from 1, $2.06$ and $1.36$.
  A floor read per file is mascope#3111.
- **The SNR's law.** On the published demo raws (4 to 176 scans, the median per bin of
  presence) the averaged SNR is $1.00$ to $1.04$ times the measured kept mean times
  $n/\sqrt{N}$ with OpenTFRaw, and $0.90$ to $0.96$ times it with the vendor library. An
  SNR $10\%$ low reads a line's share $2\%$ high at a presence of $0.31$ and $1\%$ at
  $0.69$; one $4\%$ high reads it under $1\%$ low.
- **An analyte that varies within the averaged window.** Its dim line's kept scans are
  also its high-concentration scans, a bias a noise-only model does not cover, and a
  compound present in only part of the file is read as if the scans that miss it were
  below the floor. 3.5c's paired per-scan ratio is robust to both; the count is not.

**On the demo.** Demo bundle 1.5.0 is the first whose stores carry the counts. On it
`tooling/score_eval` (v2 scorer) reads top-1 $0.8514$, contested top-1 $0.7339$, ROC-AUC
$0.9255$ and calibrated ECE $0.0126$ over 17,423 anchors. With the counts ignored, the same
bundle reads $0.8424$, $0.7179$, $0.9235$ and $0.0145$. So the counts lift top-1 by $0.009$,
as they did when filled from each raw of bundle 1.4.4 before the stores kept them ($0.8367$
to $0.8461$, §3.3). The rest of the change from 1.4.4 ($0.8369$, $0.7121$, $0.8959$ and
$0.0167$ over 16,936 anchors, at the same commit) is 1.5.0's corrected uronium seed
(`docs/demo_dataset.md`, section F).

### 3.3 Detectability gate (censoring at the detection limit)

A predicted peak that is **absent** ($o_i = 0$) is only evidence *against* the assignment
if it should have been seen. Its expected SNR is $p_i \cdot s_0$ (its abundance relative to
the base peak, times the base peak's SNR), so:

- **detectable but absent** ($p_i\, s_0 \ge k_{\text{detect}}$): contributes a fixed
  penalty $L_i = \text{miss\_penalty}$ — the assignment predicts a visible peak that is not
  there;
- **undetectable** ($p_i\, s_0 < k_{\text{detect}}$): **excluded** from the score — its
  absence is expected (below noise) and carries no information.

This is a censored-data treatment: missing low-abundance isotopologues do not punish
genuine low-intensity ions, but a missing $^{81}$Br twin of a bromine ion does. Defaults
$k_{\text{detect}} = 3$, $\text{miss\_penalty} = 0.3$. A run's fitted curve raises the
threshold to where that file's lines are actually present (§3.2a).

**An absent line can cost less than one that is there.** The penalty is fixed, while a
present line's likelihood falls far below it: it passes under $0.3$ once the line is
about $1.55$ tolerances off ($\sqrt{-2 \ln 0.3}$), mass and intensity taken together. At
the default 5 % tolerance a clean line 10 % off its share is two tolerances off and reads
$0.14$. A run that fitted a wider tolerance (§3.2a) charges that line less, and can charge
it less than an absent one. §3.5 has what this does to a score.

**On a TOF most of the lines charged as absent could not have been seen.** The gate asks
only for the expected SNR. It does not read what the peak list keeps near the line, nor
whether a taller peak hides it. The run's own line records do. On the 1,526
reference-confirmed rows of the bench's three TOF sets, 1,733 isotope lines had no match
in the 15 ppm window:

| what the run says of the line | lines |
|---|---|
| predicted under what the peak list keeps there | 1,473 (85 %) |
| cannot be read, nearly always beside a taller peak | 173 (10 %) |
| found, but more than 15 ppm off | 62 (4 %) |
| absent | 25 (1.4 %) |

So a low fit on a TOF often says that the isotope lines could not confirm the formula,
not that they speak against it: 924 of those rows (61 %) score under 0.80, and 21 of the
924 have a line that is truly absent. Dropping the charge is not the fix. It would take
the decoy rows at 0.80 or above from 2 to 34 % to 53 to 77 %, by decoy arm, since a TOF
mass match with no isotope line read is weak evidence.

**With the anchor's scan count (§3.2b)** the threshold could follow from it instead
(`scan_presence.absent_line_detectable`); the score does not do this yet. The anchor's
per-scan SNR in the $n_0$ scans holding it is $t_0 = s_0 \sqrt{N} / n_0$ (the
averaged SNR is the per-scan one times $n_0/\sqrt{N}$:
`OpenTFRawBackend.average_centroids` scales it so, and the vendor library reads its SNR off
the noise-reduced averaged spectrum). A line reads $x \sim \mathcal{N}(p_i t_0, 1)$ per
scan, and a scan keeps it where $x \ge F$, the per-scan floor (`SCAN_FLOOR_SNR = 2`, the
lower edge of the centroids the demo raws' scans write). What the kept scans add at its m/z
to the averaged list, beyond the noise's own,

$$\ell_i = \Big(p_i t_0\, \Phi(p_i t_0 - F) + \varphi(p_i t_0 - F) - \varphi(F)\Big)\, \frac{n_0}{\sqrt{N}}$$

(the truncated normal's first moment), is what the list would have read it at; the absent
line is charged where $\ell_i \ge k_{\text{detect}}$, the list's own cut. With no floor
this is $p_i s_0 \ge k_{\text{detect}}$, the rule above. With the anchor in every scan the
threshold on $p_i s_0$ is $3.2$ at $N=1$, $4.2$ at $N=4$, $5.3$ at $N=10$, $9.2$ at
$N=100$ and $14.4$ at $N=1000$, never falling as $N$ grows.

As a hard gate this charges the full miss penalty on lines the list holds about half the
time. On the demo bundle, its stores' counts filled from each raw, it lowered `score_eval`'s
top-1: $0.8461$ with the matched-line reading of §3.2b alone and $0.8447$ with both at $F =
2$, $0.8481$ and $0.8443$ at $F = 2.8$ (develop $0.8367$). It costs more at $2.8$, the floor
that matches the demo's detection rate, so the threshold is not what fails. The score
therefore gates an absent line as above, at $k_{\text{detect}}$ or the curve's threshold,
counts or not, until a soft gate charges it by the chance the list would have held it
(mascope#3123).

### 3.3a No-SNR mode (callers without per-peak signal-to-noise)

SNR is **optional**: every SNR term in the model is a *concession granted on evidence
that a peak is noisy* — it only ever widens a tolerance. A caller with no usable SNR
(`observed_snr=None`, or per-row values that are zero, negative, NaN or infinite — the
DB-read aggregation paths, which read matched isotopes back without noise data) therefore
grants no concession: each row is judged at the fixed instrument width `sigma_ppm` and the
abundance floors, exactly as a clean high-SNR peak is. The one term that cannot fall back
per-row is the detectability gate, whose expected-SNR test needs the **base** peak's SNR;
with it unknown, an absent isotopologue is instead penalised when its predicted abundance
alone says it should have been seen ($p_i \ge$ `REL_DETECT_NO_SNR`, default $0.10$ — the
~1:10 dynamic range any matchable peak demonstrably exceeds).

Because the real-SNR ratio tolerance only exceeds the 5 %-of-abundance floor below
SNR ≈ 20, a normally-measured envelope scores the same in both modes; they diverge only
for genuinely weak peaks, and then conservatively. The residual difference: an absent
isotopologue predicted between $k_{\text{detect}}/s_0$ and `REL_DETECT_NO_SNR` is excluded
rather than penalised in no-SNR mode (max deviation ≈ 0.085; see §6). Note the
`DEFAULT_CALIBRATION_V2` Platt fit was made on the real-SNR path and is **not** calibrated
for this mode.

### 3.4 Satellites

Ringing/satellite artefacts near intense peaks are **not** real matches; the caller flags
them and they are treated as absent (so the detectability gate applies). See
`ion_score_v2` in the backend adapter.

### 3.5 Aggregation (abundance-weighted geometric mean)

The included per-isotopologue likelihoods are combined as a **predicted-abundance-weighted
geometric mean**:

$$ \text{score} = \exp\!\left(\frac{\sum_i w_i \ln L_i}{\sum_i w_i}\right), \qquad w_i = p_i $$

This is $\exp$ of the weighted mean log-likelihood. It is not the joint likelihood of
independent lines, which is their unweighted product: the mean divides the amount of
evidence back out, and the weighting counts a weak line down a second time, beside the
noise-scaled width it is already judged at. The abundance weighting means the dominant
isotopologues drive the score while trace peaks contribute proportionally less. The result
is in $[0,1]$ and equals $1$ only for a flawless fit. It is **not monotone in isotopic
corroboration**: a flawless one-line pattern and a flawless five-line pattern both score
$1$, and a lone peak whose isotope lines would sit under the noise scores on its mass
alone. More lines lower the score only when they are absent or off. What the number of
lines says is carried by the engine's caps (a lone peak, a line read), not by this
score.

Nor does it always rank an absent line last (§3.3). For a C10H16NO7- ion at SNR 1000 and
the default tolerance, every line in place but the 13C line:

| 13C line | score |
|---|---|
| in place | 1.00 |
| absent | 0.89 |
| 10 % high | 0.82 |
| 15 % high | 0.65 |

The absent line costs less than the one 10 % high: its charge is fixed, while the other
grows with the error. Read the lines themselves before ranking two formulas on a small
difference in fit.

## 4. Parameters

| parameter | default | role |
|---|---|---|
| `sigma_ppm` | per-sample fitted (fallback `2.0`) | fixed mass-term width; the instrument-resolution lever |
| `MASS_SNR_K` | `2.36` (ppm) | SNR-dependent mass width: $\sigma_i=\sqrt{\sigma^2+(k/s_i)^2}$; fit on the demo goldens |
| `k_detect` | `3.0` | expected-SNR threshold above which an absent peak is penalised |
| `miss_penalty` | `0.3` | likelihood assigned to a detectable-but-absent peak |
| `rel_detect_no_snr` | `0.10` | no-SNR fallback (§3.3a): predicted abundance above which an absent peak is penalised when the base peak's SNR is unknown |
| `tolerance` | `None` (today's: band the share itself, floor `0.05`, `k_detect`) | the run's fitted envelope tolerance (§3.2a): the admitted band per bin of expected SNR, the centre, the floor, and the detectability threshold |
| `n_scans`, `n_scans_total` | `None` (no counts: read as before) | per line, the scans holding its peak and the scans averaged (§3.2b): a counted line is read at its mean per scan, the censored-normal estimate from its count and SNR, and held to its share; an absent line is gated as without counts (§3.3) |
| `SCAN_FLOOR_SNR` | `2.0` (`composition.scan_presence`) | the per-scan SNR under which a scan writes no centroid (§3.2b, §3.3) |
| `PRED_SIGMA_PPM` | `0.5` (`composition.mass_accuracy`) | fixed tolerance, chosen and not a measured scatter (§3.1), added to $\sigma$ in quadrature by `scoring_sigma_ppm` |

## 5. Properties (validated on the demo)

- **Reproducible / instrument-fair:** deterministic; resolution handled by the fitted
  $\sigma$. Live demo fit-quality: median **0.92**, max **1.0**.
- **Corroboration across the demo's ions:** the median score rises with the number of
  clean, in-tolerance isotopologues (1 peak ≈ 0.3 → full envelope ≈ 0.95). This is a
  property of the demo's population, not of one ion: an ion with no detectable isotope
  line scores on its mass alone (§3.5). v1 gave ~0.95 regardless.
- **Correctly demotes weak matches:** 86 % of sub-0.5 ions on the demo have 0–1
  in-tolerance isotopologues — absent/trace assignments that v1 inflated on mass alone.

## 6. Limitations

- **Mass term is unforgiving of individual mass-accuracy outliers (investigated; by
  design).** The mass width $\sigma$ is fitted (robust MAD) from the sample's confident
  matches, whose errors cluster tightly near 0, so it is small (Orbitrap ~0.2–0.3 ppm;
  effective ~0.6 ppm after the `PRED_SIGMA_PPM` quadrature). An ion whose peaks carry
  *genuinely larger* mass errors than the bulk — e.g. the demo's $\mathrm{Br_3^-}$ at
  ~0.7–0.9 ppm (its intensity pattern is flawless) — sits at ~1.3–1.6 $\sigma$ and the
  Gaussian mass term drops to ~0.3–0.7, pulling the fit to ~0.6 — which no plausibility can
  lift back to the assigned band, since evidence only weights the fit downward.
  A golden-set investigation (see the handoff roadmap, B3) showed **no distribution-level
  fix is warranted**: the mass-error core is m/z-flat (~0.13–0.18 ppm), there is **no
  m/z-dependent $\sigma$ growth**, **no m/z-dependent offset** ($\mathrm{Br_3^-}$'s region
  has signed mean ~0), and only a mild high-intensity (space-charge) uptick. A **Student-t**
  mass term (heavier tails) actually scores $\mathrm{Br_3^-}$ *lower*, because its peaks are
  at the *shoulder* (~1.4 $\sigma$), not the deep tail where a t-distribution helps. So
  $\mathrm{Br_3^-}$ is a real **mass-accuracy outlier** and ~0.6 honestly reflects that its
  mass fit is worse than a typical assigned-tier ion; the calibrated confidence (~0.57) conveys
  the same. The one data-supported refinement that came out of the investigation is unrelated
  to $\mathrm{Br_3^-}$ and is now **implemented**: the **SNR-aware mass $\sigma$** of §3.1 —
  weak peaks have ~3× larger errors (0.22 vs 0.07 ppm) and are no longer scored against the
  tight bulk $\sigma$. (It does not lift $\mathrm{Br_3^-}$, whose peaks are high-SNR.)
- **Geometric-mean harshness (rare):** one badly-fitting high-abundance peak can dominate.
  On the demo this affects ~1 % of ions. The aggregation was revisited (MAS-1888): every
  committed row of the bench's six sets, 623,426 with their decoy arms, was also scored by
  the unweighted product of the same likelihoods, and by that product with an absent line
  charged the chance that it went unseen. The weighted mean separates real rows from decoy
  rows best on 12 of the 15 set and arm pairs. The products put 15 to 27 % of the
  reference-confirmed Orbitrap rows and 72 to 97 % of the TOF ones under 0.45. The weighted
  mean with that softer charge, read on a sample, is no better overall either. So the score
  was kept (MAS-1956). Not measured: a soft floor or a robust mean, and whether another
  scorer would have elected a better formula, since this score chose the rows. The tables
  are in [`assignment_levels.md`](../../../docs/dev/assignment_levels.md), "The fit score
  three ways".
- **No-SNR mode is slightly envelope-blinder (§3.3a):** without a base-peak SNR the
  detectability gate falls back to predicted abundance alone, so an absent isotopologue
  predicted between $k_{\text{detect}}/s_0$ and `REL_DETECT_NO_SNR` is excluded rather
  than penalised — a score deviation of at most ≈ 0.085 versus the real-SNR path. The
  Platt calibration is fitted on the real-SNR path, so no-SNR callers report the raw fit
  without a calibrated $P(\text{correct})$.
- **A fitted band concedes on the low side (§3.2a).** A formula that predicts more of
  a dim 13C line than the spectrum holds - an over-claimed carbon count - is no longer
  told apart by that line where the file's curve admits the shortfall; the reference
  engine reports the same limit of the same form. The band never opens above the
  share, so an under-claim is charged as before.
- **Depends on isotopologue matching completeness:** a *missed* match looks like a missing
  predicted peak, so the score is only as good as the upstream peak matching.
- **Single-ion:** it scores one ion's isotope envelope; cross-peak corroboration (adducts,
  in-source fragments) is the confidence layer's job, not the score's.
- **Not a probability:** pairing with `calibrate_score` (Platt) yields a single-candidate
  $P(\text{correct})$, but that belongs to the identification-confidence layer (a separate
  workstream), not the fit score.

## References

- Barlow, R. E.; Bartholomew, D. J.; Bremner, J. M.; Brunk, H. D. *Statistical
  inference under order restrictions: the theory and application of isotonic
  regression.* Wiley, 1972. (The pool-adjacent-violators fit of §3.2a.)

- Tobin, J. *Estimation of relationships for limited dependent variables.*
  **Econometrica** 1958, 26(1):24–36. (The censored normal's likelihood, §3.2b.)
- Amemiya, T. *Tobit models: a survey.* **Journal of Econometrics** 1984,
  24(1–2):3–61. (Its estimation with a known variance, §3.2b.)
- Johnson, N. L.; Kotz, S.; Balakrishnan, N. *Continuous univariate distributions*,
  vol. 1, 2nd ed. Wiley, 1994, ch. 13. (The truncated normal's moments, §3.2b and §3.3.)

- Kind, T.; Fiehn, O. *Metabolomic database annotations via query of elemental
  compositions: mass accuracy is insufficient even at less than 1 ppm.* **BMC
  Bioinformatics** 2006, 7:234.
  [link](https://bmcbioinformatics.biomedcentral.com/articles/10.1186/1471-2105-7-234)
- Kind, T.; Fiehn, O. *Seven Golden Rules for heuristic filtering of molecular formulas
  obtained by accurate mass spectrometry.* **BMC Bioinformatics** 2007, 8:105.
  [link](https://bmcbioinformatics.biomedcentral.com/articles/10.1186/1471-2105-8-105)
- Böcker, S.; Letzel, M. C.; Lipták, Z.; Pervukhin, A. *SIRIUS: decomposing isotope
  patterns for metabolite identification.* **Bioinformatics** 2009, 25(2):218–224.
  [link](https://academic.oup.com/bioinformatics/article/25/2/218/218950)
- Dührkop, K. et al. *SIRIUS 4: a rapid tool for turning tandem mass spectra into
  metabolite structure information.* **Nature Methods** 2019, 16:299–302.
  [link](https://www.nature.com/articles/s41592-019-0344-8)
