# MS2 readings: fragment sub-formulas with loss decomposition

*Reference for `mascope_tools.composition.ms2.readings` (`read_fragments`,
`ladder_gate` and the functions under them), `.subformula` (the element
tables, the ion's gates, the loss decomposition, the parent grid and the mass
offset, all re-exported by `.readings`) and `.hygiene` (`flag_harmonics`,
`flag_satellites`, `read_window`, `spectrum_counts`), and for how the
readings route serves them (section 11). The rules are peaky's
(`peaky/ms2/subformula.py`, `peaky/ms2/readings.py` and the side-lobe rule of
`peaky/ms2/attribute.py`, peaky PRs 78, 80 and 82), ported with peaky's known
answers as tests (`libraries/tools/tests/test_ms2_readings.py`,
`test_ms2_hygiene.py`), so that the two engines read one spectrum alike. The
design note is `docs/dev/ms2_analysis.md`, section 2.4.*

> Keep this in sync with the code. Every threshold below is a named constant in
> `subformula.py`, `readings.py` or `hygiene.py`; `test_ms2_readings.py` and
> `test_ms2_hygiene.py` fail when one is missing here or its value differs.

## 1. What it is - and what it is not

A fragment of a singly charged precursor is an **element-wise sub-formula of
the precursor ion** - the charge stays on the fragment - and the difference is
the neutral the precursor lost. A plain sub-formula search accepts any
difference, including ones no molecule has (a bare `C4`). This module accepts a
reading only when its loss **decomposes into at most `k_max` molecules**, and
ranks the readings of one peak against one parent.

It is a **composition test**, applied to every ion of the isolation window (the
target and its co-isolates) with the same rules. It never decides *which*
window ion a fragment came from: a peak two window ions can both explain keeps
both readings (`n_parents` 2). Attribution needs intensities across collision
energies and is a later module's (`ms2.attribute`, MAS-399). `read_fragments`
reads every peak it is given; harmonic ghosts and side lobes, centroids that are
no ions at all, are `hygiene`'s (section 5): `read_window` reads a window's
spectra and makes each of them one row with no formula.

```
MS2 peaks (m/z [+ intensity])           window ions {label: ion formula}
        |  apply_offset: mz_cal = mz / (1 + offset_ppm * 1e-6)
        v                                         | per parent, once per call:
   for each peak x parent <-----------------------+ all sub-formulas -> fragment gate
        |  bisect the parent's sorted sub-formula masses
        v  within max(ppm * mz_cal * 1e-6, mda * 1e-3)
   candidate fragment F  ->  loss L = parent - F  (element-wise)
        |  decompose L into <= k_max molecules (library + <= 1 unnamed piece)
        v  no decomposition -> not a reading
   ranked readings per (peak, parent)  ->  rows (every peak appears)
        |  one window's spectra together, read at k_max 4
        v
   ladder_gate: a fourth piece only on an observed ladder
```

## 2. Inputs

- **Peaks**: a 1-D array-like of m/z, or a mapping or frame with an `mz` column
  and optionally `intensity`. Every m/z must be finite and positive. A 2-D input
  (an `(n, 2)` centroid array, `(mz, intensity)` pairs) raises: flattened, every
  intensity would be read as one more m/z.
- **Window ions**: one ion formula, a sequence of them (each labelled by
  itself), or an ordered mapping `label -> ion formula`: the target plus the
  co-isolated window ions. Only strings: every one goes through `parse_ion`'s
  checks. Labels must be unique after `str()`, and all ions must share one
  polarity. Each ion is given once: one ion under two labels or two spellings
  (`C10H17+` and `H17C10+`, `C7H8+` and `C7H8+.`, `[15N]` and `^N`) raises, as
  it would be read as two parents and composition cannot tell isomers apart.
  Which ions are a window's is the caller's to say: they are named, never
  guessed (the note's decision 4).
- **`offset_ppm`** (default `0.0`): the spectrum's constant-ppm axis offset,
  usually `mass_offset` on the surviving precursor.
- **`tolerance`** (`Tolerance(ppm=READING_TOLERANCE_PPM, mda=READING_TOLERANCE_MDA)`),
  **`k_max`** (`K_MAX_DEFAULT`), **`allow_radical`** (`True`), **`spectrum`**
  (`''`, the caller's key for the spectrum, which `ladder_gate` groups by:
  give each spectrum of a window its own).

**Notation.** Formulas are written in Mascope's notation: Hill order as
`utils.to_hill_order` writes it (C first, H second, the rest alphabetically),
an ion with exactly one sign (`'C9H11+'`, `'C10H17O5-'`), 15N as `[15N]`
(`'C4H10[15N]O4+'`). Peaky's caret label `^N` is accepted on input, in an ion,
a loss or a counts mapping, and written as `[15N]`. 15N is a **distinct
element** everywhere - in masses and in counts - so a labelled-ammonium adduct's
`H3[15N]` loss (18.0236) is never confused with `H2O` (18.0106) or `H3N`
(17.0265). The elements read are `ELEMENTS`: C, H, O, N, S, P, Si, F, Cl, Br,
I and [15N]; any other symbol, another isotope label included, raises.

## 3. The rules, step by step

1. **Parse the ions** (`parse_ion`, `format_ion`). Exactly one `+` or `-` is
   required: a formula without one is a neutral passed by mistake, and `2+` or
   `++` would be a doubly charged ion, which nothing here models. A trailing
   radical mark (`'C7H8+.'`, a bullet or a middle dot) is accepted and
   **checked**: on an even-electron formula it is a typo and raises. Formula
   bodies - of ions, and of loss strings given to `decompose_loss` - are parsed
   **strictly**: the whole string must be element tokens and every symbol known.
   `utils.parse_composition` skips what it cannot read (`'C2H4o2'` -> C2H4,
   `'H2O-H2'` -> H4O); here both raise.

2. **Recalibrate** (`mass_offset`, `apply_offset`). Anchors are
   `(measured_mz, ion_formula)` pairs. `offset_ppm` is the **median** anchor
   error `(measured - theoretical) / theoretical * 1e6` (positive: the axis
   reads high; with the usual two anchors, precursor and reagent ion, the
   median is their mean). The theoretical m/z is `ion_mz` of the anchor's own
   formula and charge, so an anion anchor (`'[15N]O3-'`, 62.98540) sits two
   electron masses above the cation of the same formula. Each anchor's residual
   is the same error re-read on the corrected axis, so an outlier keeps its
   sign. `apply_offset(mz, offset_ppm) = mz / (1 + offset_ppm * 1e-6)`. A
   **constant-ppm** model only: one or two anchors cannot fit a low-mass
   absolute term - that is what the tolerance's mDa floor absorbs.

3. **The sub-formula grid of a parent** (`_parent_grid`, cached per
   composition AND charge - one formula as a cation and as an anion is two
   grids). `read_fragments` fetches each window ion's grid once per call, so a
   window of more ions than the cache holds does not rebuild them peak by peak.
   All element-wise sub-formulas (one numpy meshgrid over `0..count` per
   element), then the **fragment gate**, one vectorised function that both the
   grid and `fragment_ok` call:
   - at least one non-H atom;
   - DBE >= `FRAGMENT_DBE_MIN_EVEN` (-0.5) when even-electron (H3O+, NH4+ and
     every protonated saturated molecule sit at -0.5), DBE >=
     `FRAGMENT_DBE_MIN_ODD` (0) when odd-electron;
   - DBE <= Senior's cap + `FRAGMENT_SENIOR_MARGIN` (0.5), the cap being
     `SENIOR_CAP_BASE` + C + Si + (N + [15N]) / 2 (`SENIOR_CAP_PER_ATOM`; P adds
     to the DBE but not to the cap).

   Masses are the atoms' monoisotopic masses (pyteomics, Mascope's source)
   minus `charge` electron masses (`config.ELECTRON_MASS`), sorted ascending.
   The **parent itself is never gated**: its composition is an input, and an
   ammonium cluster of a saturated molecule sits at ion DBE -1.5
   (`C6H18[15N]O2+`, C6H14O2 + 15NH4+, a co-isolate of peaky's exploratory
   fixture) yet is its own precursor peak. A grid above `GRID_MAX_ROWS` rows is
   refused - by `read_fragments` when it reads the window ions, before any peak.

4. **The window.** `tol = max(ppm * mz_cal * 1e-6, mda * 1e-3)` Da
   (`Tolerance.window_da`); every grid row with `|mass - mz_cal| <= tol` is a
   candidate. `ppm = (mz_cal - mass) / mass * 1e6`. Why the floor: an
   Orbitrap's low-mass error is an absolute offset; peaky's exploratory fixture
   read its C2H3O+ fragment at -3.8 and -4.1 ppm (-0.16 and -0.18 mDa) after the
   precursor recalibration. A pure 5 ppm window is 0.21 mDa at m/z 43; the
   0.3 mDa floor makes it 7 ppm there and is inert above m/z 60.

5. **The loss and its parity.** `L = parent - F`, element-wise. DBE is affine
   in the counts, so **DBE(L) = DBE(parent) - DBE(F) + 1**: a loss between two
   ions of the same electron parity has an integer DBE (closed-shell); between
   ions of opposite parity a half-integer one (a radical). `F = parent` is the
   precursor reading (`is_precursor`, loss `''`, 0 pieces).

6. **Decompose the loss** (`decompose_loss`, memoised per `(loss, k_max)`).
   - **Necessary bound.** k closed-shell molecules of DBE >= 0 sum to
     DBE(L) + k - 1, so k >= max(1, ceil(1 - DBE(L))); one radical piece
     (DBE >= 1/2) plus closed ones gives k >= max(1, 1.5 - DBE(L)), which for
     the radical loss's half-integer DBE is the same number. A loss whose bound
     exceeds `k_max` is refused before any search: H4O (DBE -1)
     needs 2 (H2O + H2), H5[15N]O needs 2, H7[15N]O2 (DBE -2) needs 3, H8
     (DBE -3) needs 4.
   - **Pieces.** Library formulas (`CLOSED_SHELL_LOSSES`, and for a radical loss
     exactly one of `RADICAL_LOSSES` or one unnamed radical remainder) plus **at
     most one unnamed remainder**. A closed-shell loss holds no radical piece
     and a radical loss never two: [15N]O + [15N]O2 ([15N]2O3) is no reading at
     any `k_max`, nor [15N]O + [15N]O2 + [15N]O3 ([15N]3O6) at 3 or 4. The 14N
     formulas do read, through the named N2O: N3O6 as `O2 + N2O + NO3` - a
     composition, not a claim that N2O left.
   - **Unnamed closed-shell remainder**: integer DBE >= 0; Senior's second rule
     - the sum of valences (`VALENCES`: C, Si 4; N, [15N], P 3; O, S 2; H, F,
     Cl, Br, I 1) >= 2 x the largest valence present; and **at least one H or
     halogen** (`H_OR_HALOGEN`). The last clause refuses bare-skeleton pieces
     (`C4`, `C`, `O`, `C2O`); `CO`, `CO2`, `N2`, `O2`, `O2S`, `CS2`, `COS` and
     `N2O` are library pieces, so they stay possible. A halogen-only piece
     passes: `I2` and `Br2` are not in the library but read as one unnamed
     piece, which is the iodide reagent's declustering (I3- -> I-, an
     [M-H+I2]- adduct -> [M-H]-).
   - **Unnamed radical remainder**: half-integer DBE >= 1/2; the sum of
     valences >= 2 x the largest - 1 (CH3: 7 >= 7, HO: 3 >= 3); H or halogen.
   - **Choice** (deterministic): fewest pieces, then fewer unnamed pieces, then
     library priority (the ascending list of the pieces' library indices,
     compared lexicographically). The name lists the pieces in that order, the
     unnamed remainder last: `H5[15N]O -> 'H2O + H3[15N]'`,
     `CH6 -> 'H2 + CH4'`, `H4O2 -> 'H2O + H2O'`, `C5H14O -> 'H2O + C5H12'`.
   - **Search** (`_decompose`). By total size k = 1, 2, ... `k_max`. A frontier
     holds every multiset of k - 1 library pieces that fits inside the loss
     (ascending library indices, so no permutations; one radical piece at most,
     and only for a radical loss), in lexicographic order. Size k reads as one
     more library piece that completes the loss exactly (all named, tried
     first), else as a frontier multiset plus one valid unnamed remainder. The
     first hit is the answer, which is exactly the choice rule above. A
     frontier multiset whose rest needs more pieces than `k_max` leaves (the
     same bound, applied to the rest) is dropped before it grows; it never
     drops one that can read - the tests compare it with an unpruned
     enumeration of every multiset. `k_max` above `K_MAX_LIMIT` is refused.

   Why the remainder rules differ from `heuristic_filter.rule_senior`: that
   rule gates a candidate *neutral* and deliberately leaves Senior's second
   rule out, because it refuses carbenes and would need a search over
   hypervalent states. An unnamed loss piece is a different claim - one stable
   molecule left, on top of the named ones - and the second rule, with fixed
   valences, is what keeps NH (4 < 6) from passing as one.

7. **Rank** within one (peak, parent) (`FragmentCandidate.sort_key`):
   (a) closed-shell losses before radical losses; (b) fewer loss pieces;
   (c) fewer unnamed pieces; (d) smaller |ppm|; (e) the formula string. Every
   candidate is reported (`rank`, `n_candidates`): ties are ordered, never
   hidden. With `allow_radical=False` radical losses are no readings at all.

8. **The readings** (`read_fragments`). One `Reading` per (peak, parent,
   candidate), ordered by input peak, then parent order as given, then rank.
   `n_parents` is how many parents have at least one candidate for the peak. A
   peak no parent explains gets **one** row - every input peak is in the
   output. That row keeps its `spectrum`, `peak`, `mz`, `mz_cal` and
   `intensity`, its `role` is `'unexplained'`, and it carries `''` in every
   other text field, 0 in `loss_pieces`, `unnamed_pieces`, `rank`,
   `n_candidates` and `n_parents`, `False` in `radical_loss` and
   `is_precursor`, and NaN in `dbe` and `ppm`, so a filter on a flag or a piece
   count never picks it up as a reading. `best_readings` keeps the rank-1 rows
   plus the unexplained and flagged rows.

## 4. The ladder gate

`K_MAX_DEFAULT` is 3: every extra loss piece admits more losses, and so more
chance compositions, at every peak. An ammonium adduct of a polyol or an
oxygenated product walks a longer chain - [M+NH4]+ loses NH3 and then water
step by step - and its fourth step (NH3 + 3 H2O, DBE -3) needs four molecules
whatever the library.

`ladder_gate(readings, k=LADDER_K)` reads the readings of **one window** across
its energies (each spectrum read by `read_fragments` at `k_max` `LADDER_K`,
with its own `spectrum` key). A reading whose loss needs a **fourth** piece is
kept only when the **same window ion** shows, at **any spectrum** of the
readings, the step before it: a reading that is first among the non-precursor
readings of its (spectrum, peak, parent) with at most three pieces - what
`k_max` 3 would rank first - and whose loss is this loss minus **one named
closed-shell library molecule**, whichever pieces the decomposition prints.

- The printed decomposition is one of several of the same loss and need not
  hold the piece the ladder took: C9H22NO6+ -> C8H11O+ loses CH11NO5, printed
  `H3N + CH4O + H2O2 + H2O2`, while C8H13O2+ (loss CH9NO4) is read one H2O back.
- One molecule means one named closed-shell piece: two waters, an unnamed
  remainder or OH do not make a step, printed or not.
- `ladder_support` records the step's loss: the first printed piece, in the
  decomposition's order, that is one and finds one; else the first such step
  in the lexicographic order of the steps' count vectors on `ELEMENTS`.
- Losses are compared as count vectors, never as strings, so the result does
  not depend on how a formula was spelled or on the interpreter's hash seed.
- A four-piece reading never supports another. Readings above `k` pieces are
  dropped. The rest are kept as they are and **re-ranked**: `rank` and
  `n_candidates` within (spectrum, peak, parent), `n_parents` within
  (spectrum, peak); a peak whose every reading was dropped becomes one
  unexplained row at its place.
- The rows must be in `read_fragments`' order, and anything else raises: each
  (spectrum, peak) together and at one m/z, an unexplained row alone, the ranks
  of each (spectrum, peak, parent) 1, 2, ... in row order. Two spectra under
  one `spectrum` key (the default `''`), or a table re-sorted by ppm or
  intensity before the gate, would be read with the wrong steps and re-ranked
  across spectra.

Example: the hexose [M+NH4]+ C6H16NO6+ -> C6H7O3+ (loss H9NO3,
`H2O + H2O + H2O + H3N`) is read only when C6H9O4+ (loss H7NO2) or C6H10NO3+
(loss H6O3) is read in the same window. On peaky's three public fixtures no
peak needs a fourth piece at all: the gate and `k_max` 3 read exactly the same
readings (tested).

## 5. Peak hygiene: harmonic ghosts and side lobes

Two kinds of MS2 centroid are no ion, and read as sub-formulas of almost
anything - of a large O/N-rich window ion nearly every m/z is one. Both are
**flags on the peak, never deletions**: `flag_harmonics` and `flag_satellites`
return, per spectrum, one `PeakFlag` or `None` per peak, in the peaks' order;
`read_window` reads the window with each flagged peak one row with no formula.

Both read **one window's spectra** together, `{spectrum key: peaks}` in their
order (one per collision energy), the peaks as `read_fragments` takes them with
`intensity`, `signal_to_noise` and `resolution` (the resolving power, m/z over
the line width) where known - the columns of the MS2 centroid routes. A peak
without an intensity is never flagged. Both read **by place**: a place some
spectrum of the window shows as an ion is an ion's at every energy, so a
product weak at its first energies, or whose line is gone at a later one, is
read at all of them and never half erased. A place is matched within the
reading window (`tolerance`, `max(ppm * mz, mda)`, as `read_fragments` reads),
on the peaks' own m/z: within one window the axis offset is one ratio, and
cancels.

```
one window's spectra {key: peaks (m/z, intensity, S/N, resolution)}
     |                                   |
flag_harmonics                      flag_satellites
  ion places: in no line's band,      ion places: no peak >= 50x brighter
  or above every cap at S/N >= 10       within 5 widths (or no width known)
  ghost: brightest under the cap      lobe: every peak at its place is a
  within 40 ppm of m/z / 4, m/z / 9     candidate, in every spectrum
     |                                   |
     +--------------> read_window <------+
        read_fragments per spectrum; a ghost, or a lobe no window ion reads
        as its precursor -> ONE row: role 'harmonic' / 'satellite', no formula
                              |
              ladder_gate (no step)    spectrum_counts (out of TIC, counted)
```

### 5.1 Harmonic ghosts (`flag_harmonics`)

An Orbitrap reads m/z off an ion's axial frequency f (m/z ~ 1/f^2), and a
strong line's transient carries weak harmonics at 2f and 3f: peaks at about
m/z / 4 and m/z / 9 that no ion made.

1. **Every line L of a spectrum is tested**, a co-isolate's and a strong
   fragment's as much as the precursor's. For each order n of
   `HARMONIC_ORDERS` (2, 3), a ghost candidate lies within `HARMONIC_PPM`
   (40 ppm) of m/z(L) / n^2 and holds at most `HARMONIC_CAP[n]` of L's
   intensity in the same spectrum (2f 0.5 %, 3f 8 %; a peak at the cap is
   under it). Of several candidates in a band the brightest is the ghost: one
   line has one ghost per order, and a second, weaker peak in the band is
   something else. 4f (m/z / 16) is not read; it was not seen. Where a peak is
   the ghost of several lines it is named after the brightest (of equally
   bright lines, the lower order, then the earlier peak).
2. **An ion's place.** A peak's m/z is an ion's place when, in its own
   spectrum, no line's cap holds it: it sits in no line's band (a ghost exists
   only beside its line - the product of a precursor gone at that energy, one
   that a ppm of jitter puts just out of the band, a spectrum of that peak
   alone), or it holds more than the cap of every line whose band holds it,
   read at an S/N of at least `HARMONIC_CLEAR_SN` (10) or with no S/N known. A
   peak within the reading window of an ion's place is no candidate at any
   energy, and of the others in its band the brightest is the ghost.
3. **Why the S/N.** Near the S/N floor a peak is seen only where the noise
   lifts it - read up to about two noise sd high, so its share of its line up
   to s / (s - 2) of the true one at S/N s: twice it at S/N 4, 1.25 times at 10.
   A ghost reads above the cap only there (at the highest energies, where its
   line has fallen), and one noisy energy would otherwise switch the rule off
   at every energy; at S/N 10 a 3f ghost of a few per cent stays under 8 %.

The flag (`PeakFlag`): `role` `'harmonic'`, the peak's `mz`, its `line` (0-based
position among the spectrum's peaks) and `line_mz`, its `share` of the line,
the `order` n and its `offset`, ppm from m/z(line) / n^2. `note` is peaky's
wording: `'2f ghost of the line at 179.1068 (m/z / 4): -1.9 ppm, 0.0985 % of
it'`.

**Known answer** (peaky's exploratory fixture, its 179.1069 window in the
server's S/N-3 spectra): the precursor C11H15O2+ carries its 2f ghost at
m/z 44.7766 at NCE 1, 5, 10 and 15, -1.9, -1.9, -2.0 and -2.7 ppm off m/z / 4
and 0.0985, 0.0985, 0.0938 and 0.0814 % of the line; the rule flags those
four and nothing else, there or in any window of peaky's three fixtures.

### 5.2 Side lobes (`flag_satellites`)

A peak list processed from Orbitrap profiles carries weak centroids a few line
widths beside a much brighter line, which the profile does not hold.

1. **A lobe candidate**: another peak of the same spectrum, of any role, at
   least `SATELLITE_RATIO` (50) times brighter, lies within `SATELLITE_FWHM`
   (5) of ITS line widths, the width being that brighter peak's m/z over its
   `resolution`. The line named is the brightest such peak.
2. **A side lobe**: every peak at its place, in every spectrum of the window
   that holds one, is a candidate. A peak with no such neighbour, or whose
   neighbours report no resolution, makes its place an ion's at every energy:
   a real fragment one of whose peaks clears the band or the ratio is kept. A
   peak with no finite positive intensity is neither a lobe nor an ion's
   place. A window whose peaks report no resolution is never tested.
3. **A window ion's precursor is never a side lobe.** `flag_satellites` reads
   peaks only and flags such a peak too; `read_window` keeps the precursor
   reading of a peak a window ion reads as its precursor - the caller named
   that ion, and peaky's rule reads fragments only.

The flag: `role` `'satellite'`, `order` 0, `offset` in line widths from the
line, signed (negative below it); `note` e.g. `'side lobe of the line at
161.0961: -2.32 line widths (-2.20 mDa), 1.01 % of it'`.

**Known answer** (peaky's synthetic case): a centroid 2.2 mDa below a line 99x
brighter (2.32 widths at a resolving power of 170 000, where an Orbitrap's
negative lobe sits) reads as C7H14[15N]O3+, a sub-formula of the target only;
at every energy it is a satellite. At 400 000 (5.5 widths), or with one peak
only 40x weaker than its line, it is a fragment. On peaky's three public
fixtures no peak peaky reads as a fragment or a precursor is a side lobe;
113 of the 424 peaks it reads as unexplained are (section 10).

### 5.3 The window's readings (`read_window`) and counts (`spectrum_counts`)

`read_window(spectra, window_ions, *, k_max, tolerance, offset_ppm,
allow_radical, keep=False)` reads each spectrum with `read_fragments` under its
own key, with the same arguments. Each peak `flag_harmonics` flags, and each
peak `flag_satellites` flags that no window ion reads as its precursor - a ghost
first where both flag one - becomes **one row** laid out as an unexplained one
(section 3, step 8), with `role` `'harmonic'` or `'satellite'` and `flag_note`
the flag's note, at the place its first reading held. Every other row is as
`read_fragments` writes it: whole peaks are replaced, so nothing is re-ranked
and no other peak's `n_parents` moves. A flagged peak is therefore:

- **in no fragment and no reading**: it has no formula, rank 0, and
  `best_readings` keeps it as it keeps an unexplained row;
- **no ladder step**: `ladder_gate` reads it as no reading (read the window at
  `k_max=LADDER_K` and gate the result);
- **out of the spectrum's TIC and peak count**: `spectrum_counts(readings)`
  gives, per spectrum in the order the spectra first appear, `tic` (the summed
  intensity of every peak that is not flagged, a peak with no intensity adding
  0), `n_peaks`, and the flagged peaks counted apart, `n_harmonic` /
  `harmonic_intensity` and `n_satellite` / `satellite_intensity`. Each
  (spectrum, peak) counts once. A ghost is its line seen again and a lobe a
  processing artifact of its line: counting either would count the line twice.

`keep=True` reads every peak as `read_fragments` does, flagging none - for
debugging, as peaky's `--keep-harmonics`.

## 6. Constants

In `mascope_tools.composition.ms2.subformula`, re-exported by `.readings`, but
for `CORE_VERSION`, which is in `.readings`, and the six of section 5, which
are in `.hygiene`.

| constant | value | role |
|---|---|---|
| `READING_TOLERANCE_PPM` | `5.0` ppm | relative half-width of the reading window |
| `READING_TOLERANCE_MDA` | `0.3` mDa | absolute floor of the window (the low-mass offset) |
| `CORE_VERSION` | `1` | the core's version: what a reading was made by, and what the readings route caches it under (section 11). Raised whenever a rule, a threshold, the library or the masses change a reading, a flag or a count; `test_ms2_hygiene` pins the readings of peaky's public fixtures to it |
| `K_MAX_DEFAULT` | `3` | most molecules a loss may split into |
| `K_MAX_LIMIT` | `6` | `k_max` above this raises; 6 still reads NH3 + 5 H2O (H13NO5, DBE -5). The search holds only multisets that fit inside the loss and stops at the first size that reads: the tests' eight deep losses at 6 take 5 to 40 ms each, once (cached), and 20 to 60 times longer without the pruning |
| `LADDER_K` | `4` | the piece count `ladder_gate` admits on a ladder |
| `GRID_MAX_ROWS` | `5_000_000` | largest sub-formula grid built per parent (a C60H100O30N3S2 parent is 2.3M rows) |
| `FRAGMENT_DBE_MIN_EVEN` | `-0.5` | fragment gate: least DBE of an even-electron fragment ion |
| `FRAGMENT_DBE_MIN_ODD` | `0.0` | fragment gate: least DBE of an odd-electron fragment ion |
| `FRAGMENT_SENIOR_MARGIN` | `0.5` | fragment gate: how far a fragment ion's DBE may sit above Senior's cap |
| `SENIOR_CAP_BASE` | `1.0` | Senior's cap, the constant term |
| `SENIOR_CAP_PER_ATOM` | C, Si `1`; N, [15N] `0.5` | Senior's cap, per atom |
| `VALENCES` | C, Si 4; N, [15N], P 3; O, S 2; H, F, Cl, Br, I 1 | DBE (2 x DBE = 2 + sum((v - 2) n), `config.UNSATURATION_COEFFICIENTS` for the elements it lists) and Senior's second rule |
| `H_OR_HALOGEN` | H, F, Cl, Br, I | an unnamed loss piece must hold one |
| `ELEMENTS` | C, H, O, N, S, P, Si, F, Cl, Br, I, [15N] | the element axis, in peaky's order |
| `CLOSED_SHELL_LOSSES` | 43 formulas | section 7 |
| `RADICAL_LOSSES` | 16 formulas | section 7 |
| `DEFAULT_TOLERANCE` | `Tolerance(5.0, 0.3)` | the documented window |
| `_GRID_CACHE` | `32` | sub-formula grids cached, per (composition, charge); `read_fragments` holds its window's grids for the call, so a larger window builds each once a call, not at every peak |
| `_LOSS_CACHE` | `65536` | loss decompositions cached, per (loss, `k_max`) |
| `HARMONIC_ORDERS` | `(2, 3)` | the harmonics read: nf, seen at m/z / n^2 |
| `HARMONIC_PPM` | `40.0` ppm | how far a ghost may sit from m/z(line) / n^2: the calibration's higher terms put it -2 ppm off on peaky's fixture, tens of ppm on other files (2 mDa at m/z 50) |
| `HARMONIC_CAP` | `{2: 0.005, 3: 0.08}` | the most a ghost holds of its line in the same spectrum: 2f five times the fixture's ghost (0.08-0.10 %; real ions at m/z / 4 of a line hold a few % to tens of %), 3f twice the few per cent a 3f ghost holds |
| `HARMONIC_CLEAR_SN` | `10.0` | the S/N a reading above every cap needs to make its place an ion's |
| `SATELLITE_RATIO` | `50.0` | how many times brighter than a side lobe its line is, at least: peaky's MS1 side-lobe guard's ratio |
| `SATELLITE_FWHM` | `5.0` | how many of its line's widths (m/z / resolving power) a side lobe lies within: the outer edge of peaky's MS1 side-lobe band (1 to 5) |

## 7. The loss library (priority order)

The library only **names** pieces and breaks ties between decompositions of
equal size; a loss that is not a library formula is still read as one unnamed
piece when it passes the remainder rules. Names are formulas, never trivial
names and never a structure: `C3H6O` is a composition, whatever the reader
thinks left.

**Closed-shell** (`CLOSED_SHELL_LOSSES`): H2O, H3N, H3[15N], CO, CO2, H2, CH4,
C2H4, CH2O, CH4O, CH2O2, C2H2O, C2H4O2, CHN, CHNO, CH4N2O, H2O2, HNO2,
H[15N]O2, HNO3, H[15N]O3, H2S, CH4S, O2S, O3S, HF, HCl, HBr, HI, N2, O2, C2H2,
C3H6, C4H8, C3H6O, C2H4O, C5H8; then three neutrals peaky's channels lose
often: C2H6O (ethyl esters and ethers), H2O4S (organosulfates), C2H6OSi
(dimethylsilanone, the ring-contraction loss of cyclic methylsiloxanes); and
last three real losses with no H or halogen, which the remainder rule would
refuse as unnamed pieces: CS2 and COS (dithiocarbamates, thiocarbamates) and
N2O.

**Radical** (`RADICAL_LOSSES`): H, CH3, HO, HO2, NO, [15N]O, NO2, [15N]O2, NO3,
[15N]O3, CHO, CH3O, C2H5, Cl, Br, I.

## 8. Outputs

`read_fragments`, `ladder_gate` and `read_window` return a tuple of `Reading`:

| field | type | meaning |
|---|---|---|
| `spectrum` | str | the caller's key for the spectrum |
| `peak` | int | 0-based position of the peak in the input |
| `mz` / `mz_cal` | float | the input m/z / the recalibrated m/z every candidate is judged on (on unexplained rows too) |
| `intensity` | float | from the input `intensity`, else NaN |
| `parent` / `parent_ion` | str | the window ion's label / its normalised ion formula (`'C7H8+.'` -> `'C7H8+'`, `'C10H20^N+'` -> `'C10H20[15N]+'`) |
| `formula` | str | the fragment ion formula, e.g. `'C6H9+'` |
| `parity` | str | `'EE'` / `'OE'` of the fragment |
| `dbe` | float | DBE of the fragment ion formula |
| `ppm` | float | the reading's mass error |
| `loss` | str | parent - fragment, Hill; `''` for the precursor |
| `loss_pieces` / `unnamed_pieces` | int | molecules in the decomposition / how many unnamed (0 or 1) |
| `loss_name` | str | the pieces joined by `' + '` |
| `radical_loss` | bool | a half-integer-DBE loss (the fragment's parity is not the parent's) |
| `is_precursor` | bool | the fragment is the parent itself |
| `rank` | int | 1 = best within (spectrum, peak, parent); 0 = an unexplained row |
| `n_candidates` | int | readings within (spectrum, peak, parent) |
| `n_parents` | int | parents with at least one reading of the peak; above 1 = composition-ambiguous |
| `ladder_support` | str | the step a four-piece reading stands on (`ladder_gate`), else `''` |
| `pieces` | tuple | the decomposition's pieces, as `loss_name` spells them |
| `role` | str | `'precursor'` (a precursor reading), `'fragment'` (any other reading), `'unexplained'` (no window ion reads the peak) - all three follow from `rank` and `is_precursor`, and are written so whatever was given - or `'harmonic'` / `'satellite'`, a flagged peak's one row (section 5) |
| `flag_note` | str | a flagged row's note, naming its line; `''` on every other row |

`ms2.frame.readings_frame` builds a pandas DataFrame of them with fixed dtypes
(`READINGS_COLUMNS`, every field but `pieces`), whatever the content. A role
other than these five raises, and so do a flag role on a row of rank above 0
and a `flag_note` on an unflagged row. `flag_harmonics` and `flag_satellites`
return `{spectrum key: (PeakFlag or None, ...)}` (section 5);
`spectrum_counts` returns a `SpectrumCounts` per spectrum (`spectrum`, `tic`,
`n_peaks`, `n_harmonic`, `harmonic_intensity`, `n_satellite`,
`satellite_intensity`).
`fragment_candidates` returns the readings of one (peak, parent) as
`FragmentCandidate`s (with `mz_theo` and `pieces`); `decompose_loss` returns a
`LossDecomposition` (`pieces`, `unnamed`, `radical`, `k`, `name`) or None;
`mass_offset` returns a `MassOffset` (`offset_ppm`, `anchors`).

## 9. Properties and gotchas

- **Composition, not attribution.** `n_parents` above 1 means two window ions
  can both make the peak; nothing here prefers one. In peaky's monoterpene
  ammonium-adduct window, 137, 81, 95 and 109 are sub-formulas of both
  C10H20[15N]+ and the co-isolated C10H19O+.
- **Fewest pieces wins before named pieces.** A loss that is valid as ONE
  unnamed molecule is never split into two named ones: C11H15O2+ -> C2H3O+
  reads `C9H12O`, not `H2O + C9H10`.
- **Piece order is library order**, not mass order: `CH6 -> 'H2 + CH4'`.
- **Closed-shell and radical readings rarely collide at Orbitrap tolerance.**
  Two readings of opposite parity at one nominal mass differ by an odd number of
  14N atoms. The cheapest trades are [15N] for NH (10.8 mDa, only in a parent
  holding both 14N and 15N) and N for CH2 (12.6 mDa); closer ones need
  multi-atom trades ([15N]2 for NO, 2.2 mDa; CH4N3 for C3H6O, 1.3 mDa). Ranking
  rule (a) decides mostly in wide windows.
- **The parent is never gated; fragments are.** `fragment_ok` is the fragment
  test: do not pre-screen window ions with it.
- **Long dehydration chains need the ladder or an explicit `k_max`.** A
  hexose's [M+[15N]H4]+ (C6H16[15N]O6+) reads at `k_max` 3 up to -[15N]H3
  -2 H2O; -3 H2O is 4 molecules, -4 H2O is 5 and -5 H2O is 6.
- **The window is judged on `mz_cal`.** A 12 ppm axis error left uncorrected is
  outside the default window.
- **Singly charged only**: `parse_ion`, `format_ion` and `ion_mz` refuse any
  other charge.
- **Deterministic.** Same input, same readings, across runs, with cold caches
  and under any hash seed (tested in two processes).

## 10. Where it differs from peaky

- **Notation.** `[15N]` where peaky writes `^N`, and `utils.to_hill_order`'s
  order, which puts `[15N]` before `N` (`C6H17[15N]NO5+`; peaky writes
  `C6H17N^NO5+`). Peaky's spelling is read on input.
- **Masses.** Mascope's monoisotopic masses (pyteomics) differ from peaky's
  table in the last digits, most for I (1.1 uDa) and S (0.3 uDa). Pyteomics
  ships NIST's table as it stood before 2015 (AME2003); peaky's mixes older and
  newer values. Neither is current throughout: against NIST's current masses
  (AME2012), peaky's I, F and Si are exact and pyteomics' S, O and N are
  closer, and both carry the older P and Br values. Pyteomics' I is 1.1 uDa
  high but within 127I's own uncertainty (3.9 uDa); S is off in both,
  pyteomics' by 0.17 uDa and peaky's by 0.48, against an uncertainty of
  0.0014 uDa. A reading's ppm moves by at most 0.01 ppm (0.0097: an ion's
  relative difference cannot exceed its worst element's, S's), so a candidate
  within 0.01 ppm of the window's edge, or two candidates whose |ppm| differ
  by less than that, can come out differently. Over 288,000 random candidate
  lists the two engines agreed but for such near-ties.
- **Shape.** `read_fragments` is peaky's `assign_fragments` returning `Reading`
  rows rather than a DataFrame (`readings_frame` builds one), with the window
  as one `Tolerance` and a `spectrum` key on each row; `ladder_gate` takes those
  rows. `read_window` is peaky's `read_window` without the gate: one
  window's spectra as a mapping of key to peaks, the ghosts and lobes flagged;
  `ladder_gate` is the caller's (section 5.3).
- **Side lobes are flags on the peak, out of the TIC.** Peaky tests the
  fragments only (a fragment merged across the energies by its formulas and
  m/z, `attribute.merge_fragment_peaks`) and keeps a lobe's peaks in the TIC,
  unexplained. Here, as for a harmonic ghost, a lobe is the line seen again:
  every peak but a window ion's precursor is tested, by its place across the
  energies, and a lobe is out of the TIC and the peak count. So the TIC does
  not depend on which window ions happen to read a lobe as a formula; only a
  named precursor keeps one in. On peaky's three public fixtures the two
  agree on every fragment and precursor (no lobe among them); the 113 lobes are
  peaks peaky reads as unexplained and counts in its TIC.
- **Where a window ion's precursor is a ghost**, peaky reads it as the ghost;
  so does `read_window` (no MS2 scan holds a line at four or nine times its
  window's m/z), while a lobe never takes a named precursor (section 5.2).

## 11. The readings route

`GET /api/samples/{id}/ms2/readings?group=<key>&ions=<formula>,...` serves
the core's readings of one MS2 group, over ions its caller names
(`mascope_backend.api.new.ms2.readings`, the SDK's `Ms2Resource.get_readings`;
the design note `docs/dev/ms2_analysis.md`, section 2.5). It reads with this
package and adds only what a server needs around it: which spectra make the
window, which ions are read, the offset, the rows as JSON and a cache.

```mermaid
flowchart TD
  A["group key + named ions"] --> B{"each ion in the window?"}
  B -- no --> R1["422: the nearest key, the ion's offset from it"]
  B -- yes --> C["aliases: the first named is read"]
  C --> D{"one ion within max(10 ppm, 5 mDa) of the key?"}
  D -- no --> R2["422: the nearest named ion's offset"]
  D -- yes --> E{"located precursor within 10 ppm of the target?"}
  E -- yes --> F["offset_ppm: mass_offset on it"]
  E -- no --> G["offset 0, said"]
  F --> H["read_window at k_max 4, then ladder_gate"]
  G --> H
  H --> I["per spectrum: counts and rows; cached in the MS2 store"]
```

1. **The window is the parent peak's.** A group is one (polarity, parent
   peak, activation) group, but the rules of sections 4 and 5 read one
   window's spectra together: a ghost or a lobe by its place across the
   energies, a fourth piece on a ladder seen at any energy. So the readings of
   a group are those of every group of its parent peak in the sample, one
   averaged spectrum each, at or above the request's S/N floor
   (`noise_threshold`, 10 by default), as `ms2/centroids?by_activation=true`
   serves them, on the file's calibrated axis. Every group of a window answers
   the same spectra; `group` says which was asked for.
2. **In the window.** Each named ion's exact m/z must lie within
   +/-(width / 2 + 5 mDa) of the key, at the widest width the group's scans
   used (`MS2_WINDOW_PAD`, as `ms2/window` draws it). A group that stores no
   width has no window to hold a co-isolate in, and holds its precursor
   alone. Any other ion is refused (422) with the key nearest it among the
   sample's groups and its offset from that key, in mDa and ppm: a typo or
   another window's ion says where it belongs.
3. **Aliases.** Two named ions within the reading window of each other
   (`DEFAULT_TOLERANCE.window_da` at the larger m/z: the CHO / N[15N] pair is
   0.44 mDa) read the same peaks, and the window cannot tell them apart. The
   one named first is read; the other is listed in `left_out` with the ion it
   is an alias of.
4. **The target.** The key is the isolation centre the method typed, and one
   of the ions read must lie within max(`KEY_MATCH_PPM`, `KEY_MATCH_MDA`) =
   max(10 ppm, 5 mDa) of it, the precursor search window of
   `mascope_thermo.thermo.locate_precursor`: a key typed with two decimals is
   fine, a formula of another window is not. Of several, the target is the one
   nearest the located precursor. With none, the request is refused with the
   nearest named ion's offset from the key.
5. **The offset.** Each window is recalibrated once (section 3, step 2), on
   one anchor: the target and the precursor the MS2 store located for the
   group's parent peak. Only when that peak lies within
   max(`TARGET_MATCH_PPM`, `TARGET_MATCH_MDA`) = max(10 ppm, 0.3 mDa) of the
   target's exact m/z, peaky's target match: a peak farther off is not the
   target's, and an offset on it would move every reading by as much. Then,
   and when no precursor was located, the window is read with no offset, and
   `recalibration.note` says why and what offset would match.
6. **The reading.** `read_window(spectra, ions, k_max=LADDER_K,
   offset_ppm=...)` with the ions in the order read, the target first, then
   `ladder_gate`, and `spectrum_counts`: the documented pipeline of
   sections 4 and 5.3, as peaky's `ms2 analyze` runs it by default.

**The rows.** Per spectrum, `group` and its counts (`tic`, `n_peaks`,
`n_harmonic`, `harmonic_intensity`, `n_satellite`, `satellite_intensity`),
and one row per `Reading`: `peak` (its place among the spectrum's peaks at the
S/N floor, as the centroids route lists them), `mz`, `mz_cal`, `intensity`,
`signal_to_noise`, `role`, `window_ion` (`parent_ion`), `formula`, `parity`,
`dbe`, `ppm`, `loss`, `pieces`, `unnamed_pieces`, `radical_loss`, `rank`,
`n_candidates`, `n_parents`, `ladder_support` and `note` (`flag_note`). JSON
has no NaN, so an empty text and a NaN are `null`; `loss_pieces`,
`loss_name` and `is_precursor` are `len(pieces)`, `' + '.join(pieces)` and
`role == 'precursor'`. `ions_source` is `named`. The engine's MS2 pass
(`peak_assignments.ms2_pass`) reads each window through this same read, over
the ions its ledger and its batch name, and caches it here: a request that
names those ions in the same order is served that entry. Reading them by
default, as `ledger` and `targets`, is GitHub #2917.

**The cache.** The readings are kept in the file's MS2 store
(`readings/<key>`, `Ms2Store.cached_readings` and `cache_readings`), keyed by
a digest of everything they are made of: `CORE_VERSION`, the route's own
`READINGS_FORMAT`, the group asked for, the ions named in their order, the
window's width and located precursor, the S/N floor, and every value of the
window's spectra. A recalibration of the file, a sample whose time window
averages other scans and a new core each make another key, so a cached entry
answers what reading again would; `cached` says which it was. A store keeps the newest
`READINGS_CACHE_ENTRIES` (64) and is written under the store's lock, waiting
at most `READINGS_CACHE_LOCK_TIMEOUT` (5 s); an entry counts once the cache's
`order` lists it, so a write cut short is never served. A file with no store
is read raw, and cached nowhere.

## References

- Kind, T.; Fiehn, O. *Seven Golden Rules for heuristic filtering of molecular
  formulas obtained by accurate mass spectrometry.* **BMC Bioinformatics**
  2007, 8:105.
  [link](https://bmcbioinformatics.biomedcentral.com/articles/10.1186/1471-2105-8-105)
- NIST. *Atomic Weights and Isotopic Compositions for All Elements*, version
  4.1 (2015), relative atomic masses from AME2012.
  [link](https://physics.nist.gov/cgi-bin/Compositions/stand_alone.pl)
- Peaky, `docs/MS2.md` sections 1 to 9, 11.2 and 11.12 (harmonic ghosts);
  [github.com/ultra-trace-systems/peaky](https://github.com/ultra-trace-systems/peaky).
