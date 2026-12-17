`ULTRA TRACE MASCOPE - DESIGN DOC - ASSIGNMENT LEVELS`

# Assignment levels: one statement of confidence, apart from the engine's own choice

- **Status:** building
- **As of:** 2026-12-17
- **Tracked in:** [Assignment levels](https://linear.app/ultra-trace/project/assignment-levels-18ca39f7f49b)
  (Linear, P-MAS-27; the steps are listed under "The steps"; the gate it works
  towards is MAS-1118 in the Release 2.0 project)
- **What:** How the identification level becomes the only confidence a user sees,
  on peaky's scale and rules, how today's tier becomes the engine's own choice,
  and in which order that is measured and built.

## In short

Mascope says how sure it is of a formula in two ways, the tier and the
identification level, and the two can disagree: a row can read *assigned*
at level 5a, or *candidate* at 4a. After peaky's hand-over of December 2026
the plan owner settled it (decisions 39 and 40, in
[`assignment_quality_plan.md`](assignment_quality_plan.md)):

- **The level is the one statement of confidence.** Users, the bench and the
  gate read it. Its scale and its rules come from peaky, the reference
  engine, as a specification. Mascope writes its own code for them.
- **The tier becomes what it is in the code:** the engine's own choice of what
  to do with a reading. No user sees it as a grade, and it gets names that do
  not sound like one.
- **The bench turns to the level first.** Only then do rules change, so that
  each change is judged on what a user will read.

This note is the plan for that. The quality plan stays the record of what was
built before it and why.

## The three parts

| part | answers | read by |
|---|---|---|
| **Facts** | What was measured on a peak, with no verdict: its isotope lines found, absent or unreadable; whether it stands apart from its neighbours; a second channel; the rivals, and the test that put each one out. For a peak without a formula: what was searched, and why nothing fitted | the level, and the disposition |
| **Level** | How sure the formula is (its number and, at 4, its letter), and how far the claim reaches: the ion, the neutral, a class, a structure | the user, the bench, the gate |
| **Disposition**, today's tier | What the engine does with a reading: builds on it, offers it, or sets it aside | the engine: series, isotope-line owners, the batch |

A fourth field, the row's role (analyte, reagent, artifact, isotopologue),
stays as it is.

The rules between the parts:

1. The level and the disposition both read the facts. Neither reads the other.
2. A prior (plausibility, the context, a list that names the formula,
   persistence alone) is the disposition's. It can keep a reading offered
   instead of built on, and it never raises a level.
3. No level overstates what the evidence supports (decision 18, carried over).
   Where a fact is missing or unreadable, the level takes the lower letter.

**What ties them together today.** `identification_level.py` imports twelve
names from `tiering.py` and reads three of its facts (an absent line, an
unreadable line, a peak not separated) out of the tier's own reasons on the
row, and a run keeps its summary of levels inside the tiering record
(`pipeline.py`). So a change to a tier rule can move a level unseen.

**What replaces it** (MAS-1650, after the split of `tiering.py`, MAS-1383). Each
committed monoisotopic row records what was measured on its peak under a key of
its own, `provenance.peak_facts`, each fact with the sentence that says it and no
rule or cap: `absent_line`, `unread_line`, `unresolved_peak`, `separated_through`
and `rivals`, the test that put each one out; since MAS-1707,
`formula_structures`, how many structures the neutral formula permits by
enumeration; and `split`, the decompositions of its ion (MAS-1702). The tier
rules cite the fact; the level reads it. A row from before has no such record, and its facts are read off
its tier reasons in one place (`peak_facts.fact_of`). The facts have modules of
their own (`peak_facts`, `line_reading`, `line_facts`, `peak_separation`,
`rival_tests`, `name_universe`, `batch_vetoes` for a batch peak's isotope
vetoes and its 13C carbon count, MAS-1701, `split_facts` for the split's
decompositions, MAS-1702, and `route_facts` for a batch peak's route fact,
MAS-1704), which import neither side. The name universe (MAS-1706) is recorded
the same way, as `peak_facts.name_universe`: the
compounds the reference sources know for the row's neutral formula, by role and
uncapped, read before the level and not by it yet. The level's modules and the
disposition's import the facts and never each other, and `tooling/structure.py
check` fails a PR that crosses the line. A run records its summary of levels
beside the tiering record, under `identification_level` in its config; a run from
before keeps it inside the tiering record, where readers still find it. No level,
tier, role or formula moved. The calibrated window joins the facts with MAS-1697
(`calibrated_window`, `batch_window`): each sample's, its batch's pooled core and
run window, and each row's and batch peak's place in them ("The fact map", step 1).

## The names

Decided on 2026-12-14 (decision 43, MAS-1652). The field is the reading's
**disposition**: what is done with this reading, not how sure it is.

| today | what the engine does with it | new name |
|---|---|---|
| `assigned` | builds on it: starts series from it, claims isotope lines for it | `adopted` |
| `candidate` | keeps and shows it, starts no series from it | `proposed` |
| `below_assignability` | keeps it on record; most batch steps pass it by | `set_aside` |
| `unassigned` | there is no reading | `none` |

- The field is renamed with its values: `tier`, `engine_tier` and
  `consensus_tier` become `disposition`, `engine_disposition` and
  `consensus_disposition`.
- The word is the one quality control uses for what was decided to be done with
  an item. The plainer words are taken in the code: a *decision* is what the
  batch stages settled about a sample, a *verdict* is a person's review, and a
  *status* is a run's or a file's. *Standing* would read as a grade again.
- *Committed* is not among the values, although decision 39 uses the word. The
  code already uses it for two other things: any row with a formula, and
  *assigned or candidate*.
- *Unassigned* stays as a row's role.
- The rules are sorted first (MAS-1636), since that may show that the engine
  needs fewer than four values. The rename follows as a change of its own that
  moves no result (MAS-1657), before 2.0 fixes the SDK's names.

## The scale will still change

The specification is peaky's contract, `docs/EVIDENCE_LEVELS.md` at the
hand-over's tag `v0.11.0b1` (scale 0.13). It is a state of peaky, not its last
word. Peaky's owner calls level **3a** incomplete (2026-12-14), and a later
release is likely to change it: the contract defines 3a and gives it no rule.

So the build treats the rules as something that gets replaced:

- The rules sit in one module with a version, apart from the facts they read.
- A run stores the facts. When a rule changes, stored levels are derived again
  from them, without a new run.
- The engine never states 3a. A review may, on the evidence the contract names.
- No target on the card and no other step rests on 3a.
- Each peaky release is reviewed before it is taken up, 3a first (MAS-66).

## Negative records

A bright peak without a formula should say that it was searched and that nothing
fitted well. Today it says nothing: a run writes every unexplained peak as the
same empty row, and the formula search drops the candidates it refused. Peaky
keeps such a record, and its owner asks for it in Mascope (2026-12-14).

It is a fact like the others, so it is recorded once and shown later:

- **Recorded** (MAS-1651). Every peak without a formula carries one reason from
  a closed list:
  - it was not searched, and why;
  - no formula of the opened elements lies in the mass window;
  - every candidate was refused;
  - a later rule took the reading away, and which rule;
  - it was cleared by hand.

  A bright peak also keeps its closest refused candidates, each with the test
  that refused it. They own no peak, take no part in a vote and are nobody's
  rival. What counts as bright is measured before it is chosen.
- **Shown** (MAS-1656) in the ledger, the inspector, the exports and the SDK,
  in words a chemist can act on.

It states no level: a level is about a formula, and here there is none.

## Measuring on the level

The bench and the gate read the level from MAS-1631 on. The reference is read on
its level too, not on its tier, and it is run the way its owner runs it, as one
batch with the hand-over's settings (MAS-1630). On a TOF it states no level
otherwise.

| reads today | reads on the level |
|---|---|
| G1: assigned rows the reference does not confirm | rows Mascope states at 4 or above on which the reference has another formula, or none |
| G2: the reference's Assigned rows that Mascope commits | rows the reference states at 4 or above on which Mascope has the same formula, and the share it also states at 4 or above |
| G6, G7, G9, G11 "at assigned" | the same "at 4 or above" |
| G5: the reference's Assigned rows Mascope never searched | the reference's rows at its own 4 or above that Mascope never searched |
| G13, G14: assigned rows with an absent line, an unseparated peak | the same at 4 or above: a rule check, since the level puts such a row at 5b, so any count is a break |
| G12: assigned search rows nothing saw twice | the same at 4 or above, a reading: how many rows at 4 rest on one observation (MAS-1635); `-` where no search row reads 4 or above |
| the truth readings at assigned | at 4 or above, and what each engine states above its truth |
| the level crossed with the tier | the level against the reference's level, per set |
| the decoy arms' rows at 4 or above | unchanged: already on the level |

- **No target carries over.** The two count different rows: on 42 bromide
  samples of the bench, 71 % of Mascope's assigned rows read level 4 or above,
  and only 48 % of its rows at 4 or above are assigned. For the reference the
  first number is 93 %. The first card on the level is a baseline, and the plan
  owner sets the targets from it (MAS-1654).
- **The reference is read, not targeted** (decisions 18 and 27). Agreement with
  it is a reading. Truth sets and decoys say who is right.
- The tier's readings stay beside the new ones, marked as readings, until the
  tier leaves the user's view. G5 and G12 to G14 on the tier keep their
  targets (the plan owner, 2026-12-14): they check that the tier's rules hold,
  and those rules still run (MAS-1658).

### The search winners' rivals, measured

A row states level 4 only where every rival on its shortlist was measured and
put out. For the formula search's winners that measurement (4.15,
`stage_b_confidence`) is off by default, so on develop no search row reaches 4,
and a card on the level describes list hits only. MAS-946 measured it on: two
cards on develop at eb19ab8a7, every set with the decoy arms, one with the
option off and one with it on at a budget of 5000 winners, the field's ceiling.

| condition to turn it on | reading |
|---|---|
| no set runs more than twice as long | holds: Db 1.64x, Du 1.88x, Nm 1.5x, Nc 1.0x, Na 1.42x, Nq 1.78x |
| every tier that moves goes from assigned to candidate by the density rule | holds: no tier reading moved, the decoy arms' included |
| the decoy arms' share of rows at 4 or above does not rise on any set | fails on every set |

Decoy rows at level 4 or above, % of committed rows, off -> on (`*` where the
set runs no such arm):

| arm | Db | Du | Nm | Nc | Na | Nq | pooled |
|---|---|---|---|---|---|---|---|
| +9 ppm | 0 -> 43.8 | 0.9 -> 27.7 | * | * | * | 2.6 -> 41.6 | 0.7 -> 32.9 |
| -9 ppm | 1 -> 46.1 | 0.5 -> 35.4 | * | * | * | 0.3 -> 39.5 | 0.6 -> 38.5 |
| swap adducts | 8.1 -> 81.6 | 0.2 -> 33.2 | 0.2 -> 1.1 | 0.2 -> 4.2 | 1 -> 2.1 | 0 -> 10.8 | 2 -> 40.8 |
| +0.35 Da | * | * | 0 -> 4.8 | 1.3 -> 10.5 | 0.2 -> 3.5 | * | 0.2 -> 4.2 |

- **Decoys reach 4 about as often as real rows.** The control's rows at 4 or
  above rise from 23.9 to 52.4 % pooled. The other readings on the level say
  the same: G1, rows at 4 or above the reference does not confirm, 23.9 to
  30.9 %; G7, uncorroborated rows at 4 or above beyond 3 sigma, 226 to 1,245;
  G12, lone peaks at 4 or above, none to 17,674; G6, 265 to 1,584; G9, 3.2 to
  4.8 %. Agreement with the reference rises too: the same formula with both at
  4 or above, 26.9 to 58.7 %.
- **The decoys are decoys** (the plan owner's reading of the bench's database,
  MAS-1681). In the shifted arms the axis moved 9.00 ppm on average, and none of
  the 109,204 search rows at 4 or above in the ±9 ppm arms carries the
  control's ion on the same peak.
- **An isotope line does not separate them.** On the Orbitrap sets, the search
  rows at 4 or above as % of committed search rows: control 42.1, +9 ppm 32.6,
  -9 ppm 38.3, swapped adducts 43.3; only those with an isotopologue row of
  their own: 10.1, 5.3, 9.4 and 10.8.
- **The mass error does, on the Orbitrap sets.** The median absolute mass error
  of those rows at 4 or above: control 0.23 ppm, +9 ppm 0.92, -9 ppm 1.26,
  swapped adducts 0.86. Mascope's `mass` exclusion compares each rival's fit
  with the winner's, and never asks whether the winner sits inside the run's own
  accuracy; peaky's rules count competitors only inside each file's calibrated
  window, mu ± 3 sigma. On the TOF sets few rows reach 4 (control 5.0 %, +0.35
  Da 4.0 %, swapped adducts 1.4 %), and the mass error does not separate them
  (3.24 against 3.25 ppm).
- **So the default stays off** (decision MAS-1681). Measuring the search's own
  rivals says "the search found nothing better", not "the formula is
  identified". No new level-4 condition of Mascope's own is added: decision 40
  takes the rules from peaky, and decision 42 holds rule changes until the fact
  map is in. The fact map carries the calibrated window against the `mass`
  exclusion as a row, with this measurement as its test case (MAS-1645).
  MAS-1686 measures again once the level reads peaky's rules (MAS-1634), and
  turns the default on if the decoy arms' search rows at 4 or above stay near
  none.
- Not read: the winners measured per run, the search rows at each level and the
  added seconds per sample. The card does not carry them.

## The fact map

Every input of peaky's level rules, against the fact Mascope records for it
(MAS-1645, as of develop on 2026-12-16). The rules are the contract's at the
hand-over's tag, `v0.11.0b1` (scale 0.13); a section sign (§) is the contract's
section. Module paths are under
`server/backend/src/mascope_backend/api/new/peak_assignments/` unless they name
a library (`mascope_tools.composition`, `mascope_reference`).

A row's status is one of:

- **recorded**: Mascope records the fact as the contract defines it;
- **derivable**: Mascope records what the fact is computed from;
- **differs**: Mascope records a fact for the input under another definition or
  threshold, named in the row; the issue named records the contract's;
- **missing**: nothing is recorded; the issue named records it;
- **decision**: the contract reads peaky's own tier or confidence there, which
  the level may not read (rule 1 of "The three parts"); the owner's call is
  MAS-1710;
- **not an input**: the contract prints it and no rule reads it, or the rule
  cannot arise in Mascope.

Each missing fact is its own issue in milestone 2, and each blocks MAS-1634,
which cannot derive the letters the list at the end names without it. MAS-1634
reads the facts; none of these issues moves a level.

### The letters side by side

Mascope's letters today and the contract's are not the same letters for the
same evidence. MAS-1634 re-derives every one; it relabels none.

| Mascope today | the contract |
|---|---|
| 5b: an absent line in one sample, the plausibility floor, an unresolved peak | 5b: a batch veto, a contradiction by the row's own lines, an implausible-chemistry setter, or nothing enumerable |
| 5a: a rival open, rivals not measured, a line that could not be read | 5a: a competitor left in the calibrated window, or a 5a ceiling |
| 4b: every rival out, the split open | 4c: the ion formula only |
| 4a: every rival out, the split pinned | 4b: the split pinned, no positive fact; 4a: pinned, with a positive fact |
| 3b: the channel's ionization class; 2b: a cited list's one-structure mark | 3c: one named compound in the name universe; 2c: one structure by enumeration; 3b: an MS2 class loss |
| none | the buckets `reagent` and `NA` |

### The run and the source (§1, §3.3, §3.4, §10)

| input | Mascope today | status |
|---|---|---|
| The unit: a pooled (neutral, adduct) pair of one source, a batch's files at every file-count minimum 3, or one file alone | each sample's committed M0 row (`identification_level.apply_levels`); a batch peak states the level most of its members hold under the batch's facts (`batch_level`, `identification_level.members_level`) | differs: the pooling is MAS-1634's rule, read from per-sample facts |
| A merged row no pooled pair holds: a batch-level re-read takes 4c, or 5a, from the pair it replaced; a row a record made takes no level (§10.2) | a batch peak whose consensus reading no member committed states no level (`batch_level`); a batch's listed species are rows no stage elected (`known_species.listed_species_row`, `hand_level`) | differs: MAS-1634's pooling rule |
| The instrument class: R(200) at least 50,000 from the width model, or a TOF batch with a fitted axis; else `NA` (§1.2) | `instrument_type` from the file's type (`mascope_file.name.get_instrument_type`); R(200) is computed on request (`instrument_configs/lib.py`, `file_line_width`) and not stored | missing: MAS-1709 |
| The TOF window: the axis's centre(m) ± 3 sigma(m), widened by the pair's position uncertainty over its files; `tof_off_window`; the span flags; a self-calibrated stretch's leave-one-out sigma (§1.3) | each file's `mz_calibration` (its span, the issue `extrapolated`); the run's `measurement_model` (`mu_ppm`, `sigma_ppm`, a trend in m/z); the members' `BatchPeakOccurrence.mz_delta_ppm` | missing: MAS-1709 |
| TOF lines: only 34S, 37Cl and 81Br lines, at 0.03 of the anchor; a fact only from 37Cl or 81Br at 0.25; 0.15 FWHM (§1.3) | the same per-sample line gate as an Orbitrap's; a Br or Cl reading's own M+2 line is asked past the S/N gate (`absent_line.M2_HALOGENS`) | missing: MAS-1709 |
| TOF silicon: no Si without a siloxane-step chain of 3 *Assigned* Si readings; an Si reading off it at most 5a (§1.3) | no Si rule; Si comes only from a list | missing: MAS-1709; "Assigned": decision |
| TOF split: the HNO3 twins join the decompositions, an acid-cluster row is ion-only (§1.3) | `[M+HNO3+NO3]-` is on no profile; `clusters_on_oxygen` reads it for the `oxygen_free_cluster` cap | missing: MAS-1709 |
| The reagent carried over: NO3- in 90 % of a bromide TOF batch's spectra and 3 nitrate clusters put `[M+NO3]-` among the competitors' channels (§1.3) | none | missing: MAS-1709 |
| The TOF positive facts: the route fact and the same air (§1.3) | `provenance.route_fact` per batch peak, read on every instrument (step 4 below); no batch reads another | the route fact recorded: MAS-1704; the same air missing: MAS-944 |
| The context window disclosed where it alone keeps readings out (`window_outside`, §1.3) | none | not an input: a tag on a TOF pair at 4b or above, computed after its level; the readings it names are never competitors and never tested (`source.window_disclosure`). The windows themselves are the level space's (step 1, MAS-1698) |
| The reagent halogen, from the declared analyte channels (§3.4) | the run's `resolved_profile` | derivable |
| The run's inputs (§3.3): the reagent profile, the context and its flags, the polarity, the active lists and how each was activated, the width model, each file's height gate and calibration, the time series, the merged ledger, the protected neutrals, the batch checks, `amine_r_min` | `resolved_profile` (profile, context, `ratio_windows`, `context_priors`), the mode, every active `reference_source` row, matched on every run, `LineGate` per sample, `measurement_model`, the batch's track and peaks, `batch_checks` | derivable, but for the amine gate's inputs (MAS-1703); the calibration is recorded (MAS-1697); every list is always on, so the activation record is the run's list set |

### Step 0, sort out (§3.2, §4)

| input | Mascope today | status |
|---|---|---|
| The reagent bucket: a neutral made only of the reagent's own molecules, on a reagent adduct | reagent rows commit no formula: a fixed, cited library of the reagent's ions (`reagents.REAGENT_CLUSTERS`), role `reagent` | differs: a committed row whose neutral is reagent molecules only, outside that library, is levelled today; derivable from its formula and mechanism |
| `iso_veto`, rules C, REQ and HIGH: the carbon count from 13C, a required line absent, a line too high, along the stamped series | "Read batch checks" records each committed monoisotopic batch peak's `carbon_count` (rule C, Orbitrap: the counts by area and by height with their se, the batch's bias, the verdict at the veto bar; the bias from the batch's testable readings of a neutral free of F, S, Si, Cl, P, I and Br, a halide adduct's included, those at the scan's edge left out), `required_line` (REQ: 81Br and 37Cl at 0.25 of the parent or more, 34S, 29Si and 30Si where the ion has no halogen; on a TOF the halogen lines alone, a sample whose unseen line has a taller neighbour within one FWHM, or lines within half a FWHM summing to 0.6 of it, blended and untested, testable over 10 tested samples and as many as the blended) and `line_too_high` (HIGH), and lists the vetoing ones under `iso_veto` (`batch_vetoes`, in the batch checks record under `vetoes`, which the served record leaves out). The batch's samples stand for the series' spectra; a line is detectable at the run's `detect_snr`, the reference's 3x the height gate; REQ reads the one-heavy-atom lines, not a Br2 ion's M+4 | recorded: MAS-1701 |
| `iso_veto`, SAT: the line is another merged ion's isotopologue at its ratio | step 4.2f strips such a batch peak (`merged_isotopologue_of`, median 0.4 to 1.4 over 3 spectra); `iso_veto` names it `SAT`, with the reading it displaced (`batch_vetoes.handed_vetoes`), served while the strip stands (`batch_vetoes.standing_vetoes`) | recorded under the contract's name; 4.2f's own bar: MAS-1701 |
| `iso_veto`, WD: a withdrawn reading that is another trace's isotope line | a batch peak stamped as another's 37Cl or 81Br line whose own ion holds no such halogen (`batch_vetoes.stamped_as`, which `batch_level` reads at 5b); `iso_veto` names it `WD` with the stamping run, served while that stamp stands | recorded under the contract's name, 37Cl and 81Br lines only: MAS-1701 |
| `label_veto` (rule K): a 14N line in excess, a 14N line without its 15N partner, the 13C shadow, a 15N reading without its 14N twin; the alien set | each 14N nitrate reading of a labelled batch records `label_line`: `excess` (its median 14N/15N over the batch's cluster ratio above 2; the cluster ratio per sample is the median 14N/15N of the CHO neutrals committed on `[M+^NO3]-`, the pair under test and any shadow left out, each reference holding both lines in 3 samples or more where the reference asks 100 spectra, and its impurity twin detectable in as many where the reference asks a 15N line of 1000 counts), `absent` (its partner in at most 0.2 of 10 samples or more), `shadow` (Orbitrap, 50 samples or more) and `alien`; a labelled reading whose twin 4.2g read `absent` records `no_twin`; both listed under `label_veto`. The excess reads over 3 samples holding both, the reference's cluster statistics over 50 spectra | recorded: MAS-1701 |
| The committed reading contradicted by its own lines, tests (a), (b), (c) (§5.3) | an absent line in one sample (`tier_reasons.REASON_ABSENT_LINE`), 5b today; no line too low, no (b), no (c) | differs: MAS-1699 |
| A `below_assignability` setter of implausible chemistry; a below flag no setter explains | the plausibility floor (`formula_shape.PLAUSIBILITY_FLOOR`), 5b today; the shape rules cap the tier at candidate (`odd_electron`, `oxygen_free_cluster`, `polyhalide_cluster`, `oxygen_lattice`, `carbon_free`, `nox_skeleton`); `below_assignability` comes from the evidence band and the mass gate past z 6 | decision: MAS-1710 |
| Nothing enumerable: no ion composition, or a neutral outside the enumerable space | a formula that does not parse | missing: MAS-1698 (the space) |
| The lowconf ceiling: engine confidence Low or Suspect in every file | no such grade: `fit_score`, the evidence and its bands, and `p_correct`, withheld while its curve is provisional | decision: MAS-1710 |
| The fluorine ceiling: unconfirmed fluorine, its CF2 ladder, `f_ladder_lift`; a refuted ladder is a setter | none: plausibility grades F and each context caps it; CF2 is a contaminant unit of the batch's series | missing: MAS-1708 |
| `ion_only`: an ion-only channel, an acid cluster, a record-made row (§3.2, §8) | the mechanism's notation (an electron transfer adds no reagent unit, `identification_level.reagent_unit`); rows no stage elected (`hand_level`, `known_species.listed_species_row`) | derivable; the acid cluster with MAS-1709 |
| `lead`, `tied`, O ≥ 11 on a mass-saturated window; `label_untie`, `upair`, `lead_lift` | none | not an input: tags, or facts no step of the scale reads. A lead a list rescued withholds 3c (step 3) |

### Step 1, the ion (§5)

| input | Mascope today | status |
|---|---|---|
| The calibration core (§5.1, `tiers.core_point`): M0 rows of engine confidence High or Good, pure organic (no F, Cl, Br, Si or S, at most one N), isotope-backed, at most 15 ppm off; a file calibrates on 20 of them (`CAL_MIN_N`), the median and the scaled MAD of the errors within 2 ppm of it, sigma at least 0.15 ppm | two fits, and a run scores and caps at one (`measurement_model`). v1, after Stage A's match: the target library's matched lines (`mass_accuracy.mass_accuracy_anchors`). v2, the mass gate's refit (`mass_gate.fit_run_mass_accuracy`): the committed M0 rows an isotopologue tracks (`corroboration_of`), with the source's own monoisotopic lines. Each fits on 8 anchors (`MASS_ACCURACY_MIN_ANCHORS`), the median and the scaled MAD of every error, sigma at least 0.05 ppm; neither reads a tier. The run takes v2 where v1 was not measured, or where v2 moves the centre or the width by more than 0.25 of v1's width (`measurement_model.refit_adopts`), and records the model it judged at. Beside them, the level's own core (MAS-1697, `calibrated_window.py`): v2's anchors, the committed M0 rows an isotopologue tracks and the source's monoisotopic lines under the calibrant cap, at the contract's minimum of 20, the median and the scaled MAD of the errors within 2 ppm of their median, sigma at least 0.15 ppm; recorded in the run's `measurement_model` record under `calibrated_window` (the anchors, whether the sample calibrated alone, mu and sigma), and on each anchoring row | recorded (MAS-1697), on the core decision MAS-1710 names (4A): v2's anchors stand for peaky's High or Good core, so it keeps halogen, Si and S readings, more than one N and the source's lines, and has no 15 ppm guard |
| The calibrated window: each file's mu ± 3 sigma; the run window read off the files that calibrated alone; an uncalibrated file of a batch takes its own centre and the run sigma (§5.1) | `measurement_model` per sample, at the fit the run adopted: `mu_ppm`, `sigma_ppm`, and `width_ppm`, sigma in quadrature with `PRED_SIGMA_PPM` 0.5; v2's centre may follow a mass trend fitted over every committed M0 row (`mass_accuracy.fit_mass_trend`), where the contract's window is constant per file. The level's window is recorded apart from it (`calibrated_window.py`): a sample that calibrated alone, mu ± 3 sigma, constant, sigma not widened; each committed row's z in it and whether it sits inside (`provenance.calibrated_window`). The batch's level stage reads every sample's record (`batch_window.py`) and records the run window, the median of the windows of the samples that calibrated alone (of the lent ones where none did), and each short sample's window: its own anchors' median, else the run centre, and the run sigma, where the pool fell short. Each batch peak that reads a formula records its pooled m/z's (its members' median) position in the run window, and each member's in its sample's window (`provenance.calibrated_window`); the pass's record keeps the windows | recorded (MAS-1697); nothing reads it before MAS-1634; on a TOF the window is MAS-1709's |
| The batch-pooled core (§5.1; peaky's MERGE.md §3 step 1a; `calpool`): a file short of 20 core rows is lent a window when the batch pools at least 15 distinct carbon-bearing ions, each isotope-backed in at least 2 files, over at least 0.25 of the committed m/z range; on an Orbitrap only. The lent window is centred on the median of the file's own *Assigned* M0 rows (at least 15), else on the batch's centre; its sigma is the run sigma, else the pooled sigma. A source has no window, and no level, only when the pool falls short too | the batch's level stage pools its samples' carbon-bearing committed anchors, the source's lines left out, on an Orbitrap batch only (`calibrated_window.pool_core`): one row per ion, the tallest, an ion only where it anchors in at least 2 samples; it calibrates on 15 ions over 0.25 of the committed m/z range. A short sample is lent the run sigma, else the pooled sigma, about the median of its own anchors where it has 15, else the batch's centre. The pass records the pool's ions, the samples behind each, its span, whether it calibrates and why not, each lent window with where its width and centre come from, and `no_window` where no sample calibrated alone and the pool fell short | recorded (MAS-1697), on decision MAS-1710's 4A: the sample's anchors stand for its *Assigned* M0 rows; peaky's reagent-identity and reagent-mass exclusions are the source's lines, which the reagent pre-pass claims |
| A calibration file lent across runs (`--tier-calibration`, MERGE.md §3 step 1b) | none | not an input at the defaults: a run names the file by hand |
| **The calibrated window against the `mass` exclusion** (MAS-1681) | `mass` puts a rival out when its fit is under the winner's by the tie margin (`rival_set.ties_by_fit`, `arbitration.tie_gap`: 10 %, floor 0.005). The mass gate writes the winner's z against `width_ppm` (`provenance.mass_z`) and caps the tier past 3 (`mass_gate.OFF_CALIBRATION_Z`); no level reads it | differs: in peaky every ion of the space inside mu ± 3 sigma of the measured mass is a competitor, whatever its fit, so a decoy shifted off the true ion keeps that ion as a competitor until a line or a series excludes it; MAS-1697, MAS-1698 |
| The edge carry of a batch lock model (§5.1.1) | no lock model; `recalibration.py` refits the confidence curve | not an input: the contract's "a batch without a mass axis" |
| The level space: the context profile with its H/C, O/C, N/C and DBE/C windows (a reading outside them is no competitor: `levels/space.py`, the context filter; a committed neutral the space drops is levelled in the space widened to admit its class, `Space.relaxed`, its caps and windows raised to include it and a context-filter failure of its own kind admitted, `accept_kinds`, so same-kind rivals count), the contaminant families 2 files hold real evidence for (an *Assigned* row, or the file's own diagnostic line; `fluorinated` a CF2 chain of 3), no cross-family mixtures, the curated formulas, the shadow space, an unconfirmed heteroatom, the context's flags (§5.2) | the profile's `element_ranges` narrowed by the context (`profiles.resolve_element_ranges`); the context's windows weigh a reading (`heuristic_filter.context_window_plausibility`) and keep none out unless a context sets `context_windows_gate`, which no shipped one does (MAS-979), so every rival the run scored counts, whether the committed reading is inside the windows or not; Si, P, F, Cl, Br and I only through a list or the halogen-twin re-search (`halogen_twins.py`); the NOx skeleton is a tier cap (`nox_skeleton`) | missing: MAS-1698; "Assigned": decision |
| The competitors: every ion of the space inside the window, at the pooled m/z and each file's; the engine's alternatives; isotope-line competitors; the alias rule (§5.2) | the ions the run scored on the peak (`rival_set.RIVAL_SET`, 10 named); a list row's `grid_rivals`; a search winner's only with `stage_b_confidence` (`MEASURED_SHORTLIST`, off by MAS-1681); the nearest `ISOTOPE_CANDIDATE_LIMIT` (64) ions inside `INSTRUMENT_MZ_PRECISION_PPM`; a rival read as another ion's line (`monoisotopic: False`) | differs: MAS-1698 |
| Rule 2 (`hc0_step1`, off) and the run's HC0 table (§5.2, §7.0) | no HC0 table | not an input at the defaults: without a table nothing opens, in peaky too |
| The isotope line model: testable at 3x the height gate (5x for 15N, 18O and composites) and, for a contradiction, S/N 10; in band at 0.5 to 2x, with the run's efficiency per element; the scan's edge; artifacts; the labelled reagent's 14N line (§5.3) | `line_reading.LineGate` per sample: a line is asked at the file's `detect_snr`; found at any height in the match window, up to 1.4x (`LINE_HEIGHT_AT_MOST`) in the wider one; untestable on an artifact, past the range, under a taller neighbour, or on another neutral's line | differs: MAS-1699 |
| Tests (a), (b), (c) and (k) over at least 3 testable files (§5.3) | (a) per sample, an absent line only | missing: MAS-1699 |
| Matched elements: a line in band in half of at least 3 testable files, of an element the neutral carries (§5.3, §8) | a committed line that tracks its owner (`tier_reasons.follows_its_owner`) excludes a rival lacking its element, on the ion's counts, the adduct's atoms included | differs: MAS-1699 |
| The series line test (M10): lines read along the batch's series at predicted S/N 10, judged by the run's band per label and S/N bin; the 13C carbon range (§5.3.1) | step 4.2c's stamps (15N, 18O, 34S, 29Si, 30Si, 37Cl, 81Br: within `HOLD_WIDTHS` 2 of the sample's 13C band, 80 % of at least 3 samples); 13C is not stamped; no run band | missing: MAS-1700 |
| The series exclusion: an anchored CH2 or CF2 chain on the same adduct excludes a competitor whose shifted ion is committed at no anchor (§5.4) | `provenance.series` per batch peak (unit, step, depth, root, anchor); no member count, no exclusion; the route tag that anchors a member is recorded (`provenance.route_fact`, `two_routes`, MAS-1704) | missing: MAS-1705 |
| Another source's partner (`--corroborate`): a route another Orbitrap run reads anchors the series exclusion, and is a tag otherwise (§10.3) | none | not an input at the defaults: a run names its partners by hand; MAS-1705 records one where a run names it |

### Step 2, the split (§6)

| input | Mascope today | status |
|---|---|---|
| The grid, minus the locked side channels: formate, acetate, CO3-, O2-, O3-, NH4+ but a uronium run's own, Na+, chloride (§6.1) | each committed monoisotopic row records the decompositions of its ion (`peak_facts.split`, `split_facts.record_splits`, `mascope_tools.composition.decompositions`) over the grid: the profile's own channels as peaky lists them (`decompositions.PROFILE_CHANNELS`: `[M-H]-` or `[M+H]+` beside the reagent's cluster, whether or not the run committed through it; not Mascope's `detection` fingerprint), every channel the run committed through, `[M+NH4]+` beside `[M+H]+` and the row's own, less the ion-only channels and the locked ones, whose plausible readings are listed apart under `locked`, each named. A batch peak records its consensus ion's over the channels its members' runs read in, pooled, in its level record (`split_facts`). The engine's own channels are unchanged: the profile's `secondary_adducts` and `reagents.SECONDARY_CHANNELS`, nothing locked | recorded: MAS-1702. NH4+ is unlocked on a uronium run as the contract says, where peaky's code unlocks it on any positive run. Iodide's `[M-H+I2]-` is not in the grid: Mascope's notation cannot write a channel that adds and removes a proton |
| A plausible decomposition: counts, DBE under Senior's rule and the O cap, inside the element space, no labelled atom (§6.2) | each reading records `plausible` and the first test it fails (`fails`: `negative_count`, `empty`, `labelled_atom`, `dbe_negative`, `odd_electron`, `senior_cap`, `oxygen_cap`, `element_space`); the element space is the run's resolved grid. The finder's `same_ion` alternatives and `identification_level.held_units` are as they were | recorded: MAS-1702; the level space itself is MAS-1698's |
| The context window and the reagent-isobar rule (`window_isobar`, `window_only`, §6.3) | a plausible reading outside the context's windows records the ones it is outside (`outside`) and, other than the committed reading, `window: window_isobar` with its reagent molecule (HNO3, H^NO3, HBr, urea) or `window: window_only`. The engine's windows still only weigh | recorded: MAS-1702. The TOF acid twin (§1.3) is MAS-1709's |
| The 15N label's pin: no `label_veto`, not alien, a neutral that carries no label itself (§6.4) | a row's split record holds `label`: whether its channel, its ion and its neutral carry the labelled atom; the veto and the alien set are the batch peak's (MAS-1701). The engine pins 4a on a labelled channel or ion as before (`cross_channel.carries_label`), and the batch on a twin read `present` (`batch_level`) | recorded: MAS-1701, MAS-1702; MAS-1634 joins the row's label to its batch peak's vetoes |
| The PAm N-free rule (§6.4) | no propylamine profile | not an input |
| The amine gate and the NH4 admissibility rule (§6.5) | none: the uronium `[M+NH4]+` channel opens on the reagent's probes and needs no partner; the same-ion election takes it; then `ambiguous_nitrogen` | missing: MAS-1703 |
| Only one decomposition, k decompositions, the neutral not plausible (§6.4) | the readings of `peak_facts.split`, the committed one marked, and `ion_only` on an ion-only channel; the tier still reads `cross_channel` (`ambiguous_nitrogen` / `ambiguous_adduct`, or `same_ion_settled` by a second channel, by the stronger partner or by a radical reading), and today's level `held_units` | derivable: MAS-1634 counts the plausible readings; the contract pins by neither a second channel nor brightness |
| The urea-cluster partner rule (`cluster_partner`, off, §7.0) | none | not an input at the defaults |

### Step 3, names, structures and MS2 (§7)

| input | Mascope today | status |
|---|---|---|
| The name universe: the compounds per neutral formula by structure key across declared sources, each with a role (lift, count, record, names) and a licence; R2; a showable name from a lifting source; evaluable where every source covers the formula; the version and the roles on the run (§7.0, §2.1.2) | `provenance.peak_facts.name_universe` on each committed monoisotopic row (`name_universe`, `mascope_reference.universe`): `n`, `n_counted`, `r2_from`, `lift`, `name`, `name_from`, `compounds` (key, name, sources; 40 listed, `compounds_total` all), `lists`, `coverage_gap`, `evaluable` or `not_evaluated`, and the sentence; the run's `name_universe`: the rules' version, the roles' sha256, the reference data's version and each source's, `complete`, `absent`. The roles are `mascope_reference/universe_roles.toml`, decision MAS-1711's, with each source's licence and where it was read. The 32 sources only peaky carries are required. 31 load universe-only (MAS-1714: the 28 CompTox lists `comptox-<list>` and CPDat by DTXSID, resolved against the DSSTox export; peaky's registry from a bundle's members table, each entry with its scope; Kang 2024 from peaky's snapshot): a load's row has the kind `universe`, and nothing but the universe reads it. MCM v3.3.1 has no adapter until Decision MAS-1731 settles its terms, so until then no formula is evaluated | recorded (MAS-1706); sources loadable (MAS-1714) |
| **The 25-name cap** (MAS-1267) | `DEFAULT_MAX_IDENTITIES` fills in `query._STABLE_ORDER` (formula, source name, native id), so a structure database whose name sorts first can push a curated list's name out of `reference_identities`; the universe counts every record, apart from those 25 | recorded (MAS-1706): the count is uncapped |
| The rescue guard: a lead a list rescued (`reflist_dim`) takes no 3c (§7.3) | a list hit kept against stronger search rivals (`list_election.LIST_PRIOR_WEIGHT`, `grid_rivals.held_against`); a batch's listed species (`batch_known_species`) | differs: a prior that keeps a list's reading, not a rescue of a dim one; under peaky's default (`--list-roles off`) no list rescues a lead, so MAS-1634 reads it only if the hand-over's final run does |
| `series_name_hold` (on): a member of a CH2 series of 4 takes no 3c (§7.0) | no member count | missing: MAS-1705 |
| Citable, versioned lists, and the mode and ion-form flag (§7.1, §7.3) | `reference_source.version` and `citations` (a DOI or an ISBN on every shipped list), not copied onto the identity | derivable; the flag is a tag |
| 2c: one structure by enumeration (§7.2) | each committed monoisotopic row's `peak_facts.formula_structures`: the count under the contract's rules (`mascope_tools.composition.formula_structures`, `ENUM_RULES` 1), with no count and the reason past 6 non-terminal atoms, 50 structures, or an element or a label the rules do not cover. 2b still reads a cited list's one-structure mark (`one_structure_marks`), which no shipped list carries | recorded (MAS-1707) |
| MS2: the arbitration's winner, the reagent's release, a class loss above its mass decoys (§7.4) | `mascope_tools/composition/ms2`: sub-formula readings per parent, no arbitration, no release test, no decoys, nothing on the rows | missing: MAS-942 with MAS-391; it blocks nothing, since a source without MS2 facts levels on MS1 alone |
| Reviews: a review lifts or lowers the reported level, on the level map's evidence sets (§7.5, §1.0.1) | claims: level 1 by a person (`claims.REVIEW_LEVEL`), on evidence categories, no citations | differs: MAS-1634, task 4 |

### Step 4, the positive facts (§8)

| input | Mascope today | status |
|---|---|---|
| An own in-band isotope line of an element the neutral carries | see matched elements, step 1 | missing: MAS-1699 |
| On an Orbitrap batch, the series line test's facts; on one file, the 13C gate | see step 1 | missing: MAS-1700 |
| Rule C's batch 13C fact | `carbon_count.fact`: the reading agrees and both counts lie within max(1, 0.10 nC) of the ion's carbons, over 8 samples or more at a predicted 13C S/N of 10; `carbon_range`, every count both readings admit | recorded: MAS-1701 |
| The 15N label | see step 2 | recorded: MAS-1701, MAS-1702 |
| The route fact: two routes co-varying above the run's bar, calibrated on formula neighbours | "Read co-variation" records `provenance.route_fact` per batch peak (`route_facts`, the rule in `mascope_tools.composition.route_fact`): each route pair the peak sits on, its r with each spectrum's median log height over the committed M0s removed, over 20 shared spectra or more, the run's bar and whether the r clears it, the files both route ions are committed in together ("two routes", `two_routes`, a tag), the exclusions (an N or Br neutral, a committed formate alias, a labelled-nitrate profile, a negative cluster other than nitrate or bromide, whose pair is recorded uncalibrated for its routes and "two routes", an ion another committed neutral shares, a positive TOF) and `fact`; the run's summary keeps each bar under `route_fact`, with its CHO neutrals, their formula-neighbour decoys and the shares at each r. A committed M0's trace is its members' heights in the samples whose member commits the batch peak's reading. The formate alias is any committed neutral, without the level space's plausibility (MAS-1698). `provenance.co_variation` stays as it was, for display (decision 35) | recorded: MAS-1704 |
| The same air, on a TOF | none | missing: MAS-944 |
| The MS2 reagent release | none | missing: MAS-942 |
| NH4 tracking | none | not an input: a tag since scale 0.12.1 |
| 4a needs a positive fact; 4b is the neutral by exclusion; 4c the ion only | Mascope's 4a needs only a pinned split | differs: the letters above |
| The fact families (§2.1.1): *ion* (an own line: 13C, 34S, 37Cl, 81Br, Si, 18O, 15N, 2H) and *split* (the 15N label, a route, the same air, the MS2 release; *other adduct* defined and not built); the family changes words only | the level record's `facts`, each named with the record it was read from; no family | derivable from the facts above |

### The level options at their defaults (§7.0, §11)

The hand-over's final run may set other values (MAS-1630, MAS-1696). MAS-1634
takes that run's.

| option | default | what it reads | Mascope |
|---|---|---|---|
| `rule` | `universe` | the name universe | recorded (MAS-1706) |
| `tof_3c_base` | `4a` | a positive fact on a TOF | MAS-1709 and the facts above |
| `inpass_listed` | `active` | each list's role: a named hit of a lifting source | recorded: each source's role (MAS-1706) |
| `row_open`, `hc0_g6`, `hc0_routes`, `hc0_rownull`, `hc0_vk`, `hc0_step1` | `on`, `require`, `off`, `a_class`, `off`, `off` | the run's HC0 table | not an input: with no table nothing opens |
| `own_line_open`, `br_own_line_open` | `on`, `on` | a row's own in-band 37Cl or 81Br line on a urea or EasyIC Orbitrap run | MAS-1698 |
| `series_name_hold` | `on` | a CH2 series' size | MAS-1705 |
| `label_alone_4b` | `off` | the 15N label as the only fact | nothing at the default |
| `cluster_partner` and its three numbers | `off` | the urea cluster's `[M+H]+` partner | nothing at the default |

### 3a, not final (§1.0.1, §7.5)

No rule gives 3a; a review may, on a list's name with either an exchange count
or an MS2 class loss. Peaky's owner expects a later release to change it
(2026-12-14). These rows are not final, block nothing and are not filed: a
release that gives 3a a rule is reviewed first (MAS-66).

| evidence | Mascope today | status |
|---|---|---|
| `list_name`: a curated list names the compound | `reference_identities` names, and the name universe's (MAS-1706) | not final |
| `exchange_count`: an H/D exchange gives the number of labile hydrogens | none | not final |
| `ms2_class_loss`: a neutral loss shows a class | none on the rows (MAS-942) | not final |

### Mascope's own rules with no input in the contract

| Mascope today | the contract | for MAS-1634 |
|---|---|---|
| 5b on an unresolved peak (`tier_reasons.REASON_UNRESOLVED_PEAK`, `peak_separation`) | no level reads it: `res_ok` and `resolvability` feed the merge vote only (§3.2) | the fact stays, for the disposition; no level rule |
| 5a on a line that could not be read (`REASON_UNREAD_LINE`) | an untestable line is neither absent nor matched, and caps nothing | no cap; MAS-1549's rows are the test case (below) |
| 5a "rivals not measured" | the competitors are enumerated, never left unmeasured | MAS-1698 |
| A second channel excludes a rival and pins the split | a second route is a 4a fact above the run's bar; it pins nothing and excludes nothing | reads `provenance.route_fact` (MAS-1704) |
| The stronger partner settles the split | brightness is no fact | no rule |
| 3b from the channel's ionization class (`IonizationClass`, empty on every shipped profile) | 3b is an MS2 class loss on a 4a | no rule |
| 2b on a cited list's one-structure mark | 2b by review only; 2c by enumeration | MAS-1707 |
| A rival held back by plausibility or a prior stays open; the context's windows only weigh (MAS-979) | a prior excludes nothing either, but a rival outside the context's H/C, O/C, N/C or DBE/C window is no competitor while the committed reading is inside them: the level space drops it (§5.2). A committed reading the space drops too is levelled in the space widened to admit its class (`Space.relaxed`), where a rival that fails the same kind of window counts | differs, 5a against 4, for a committed reading inside the windows and a rival outside them: MAS-1698 records each competitor's window verdict and the widened space |

### The cases the brief carried

- **A line that cannot be read beside lines that were found** (MAS-1549). The
  contract caps no such row: a line under the scan's edge or under artifacts is
  untestable, and the row is judged on the lines that were testable. The
  siloxanes measured there (198 of 290 uronium rows, their own 29Si and 30Si
  lines at 0.9 to 1.1 of predicted) have a matched element, silicon, which the
  neutral carries: a 4a fact once the split pins. MAS-1699 records it.
- **The 25-name cap** (MAS-1267). 3c counts compounds across every source,
  uncapped; Mascope's cap can drop a curated list's name before a database's.
  MAS-1706 records the count apart from the 25 names a row carries.
- **The calibrated window against the `mass` exclusion** (MAS-1681). The
  contract bounds the competitors by each file's mu ± 3 sigma and never
  excludes one by its fit. Mascope tests the winner's z only for the tier,
  against a width widened by 0.5 ppm in quadrature, and the level reads fits.
  MAS-1697 and MAS-1698 record the window and the competitors in it; MAS-1686
  measures the decoys again once MAS-1634 reads them.
- **A TOF peak's neighbours** (the owner's comment of 2026-12-16 on MAS-1645).
  The contract reads none: peaky records a trace's neighbours (crowded, ratio,
  distance, side) for its unexplained traces' record, and no rule reads them
  (its `docs/NONANALYTES.md`). MAS-1682's facts are no input of these rules.

### The missing facts, filed

| issue | the fact | the letters it holds |
|---|---|---|
| MAS-1697 | each file's calibrated window, the run's, and the batch-pooled one | 5a against 4 |
| MAS-1698 | the level space, its context windows, and the competitors inside the calibrated window | 5a against 4 |
| MAS-1699 | a reading's lines over its files: tests (a), (b), (c), (k), matched elements | 5b, 5a against 4, 4a |
| MAS-1700 | the series line test, the run's bands, the 13C carbon range | 4a on an Orbitrap batch |
| MAS-1701 | the batch's vetoes (rules C, REQ, HIGH, the label twin's) and rule C's fact; recorded | 5b, 4a |
| MAS-1702 | the split's decompositions over the contract's grid | 4c against 4b |
| MAS-1703 | the amine gate and the NH4 admissibility rule | 4c against 4b on a uronium run |
| MAS-1704 | the route fact and the run's bar; recorded | 4a |
| MAS-1705 | the CH2 and CF2 chains: the series exclusion, the name hold | 5a against 4, 3c |
| MAS-1706 | the name universe | 3c |
| MAS-1707 | a formula's structures by enumeration | 2c |
| MAS-1708 | unconfirmed fluorine and its CF2 ladder | the 5a ceiling |
| MAS-1709 | the instrument class and the TOF test set | `NA`, and every letter on a TOF |
| MAS-1710 | Decision: what the level reads where the contract reads peaky's tier or confidence | the calibration core and a lent window's centre, the space, the lowconf ceiling, the 5b setters |
| MAS-1711 | Decision: each reference source's role in the name universe, and whether it takes in the sources only peaky carries | 3c |
| MAS-1714 | the sources only peaky carries, loaded universe-only | 3c on the full universe |
| MAS-1731 | Decision: whether Mascope may load MCM v3.3.1's species list | 3c on the full universe |

Each blocks MAS-1634, but MAS-1714 and MAS-1731, which block the parity gate
(MAS-1118): until the universe holds every source it requires, the gap rule
leaves 3c *not evaluated*. The facts that follow MAS-1634 keep their own issues: the
MS2 facts (MAS-942, with MAS-391) and the same air (MAS-944).

## The gate

There is one gate, the parity gate (MAS-1118), before peak assignment goes on by
default with 2.0. The gates of stages 3 and 4 are retired (decision 41). What
*on par* means, and which values pass, is the product owner's decision
(MAS-1116); the gate's expected values are written here once it is taken.

## The steps

A step's name is its Linear issue. The numbers 10.1 to 10.10 of the hand-over's
review are kept here only so that older text can be followed.

| milestone | step | was |
|---|---|---|
| **1 · Measure on the level** | the bench re-pinned at `v0.11.0b1`, develop's baseline refreshed: MAS-1628 | 10.1 |
| | the reference as its owner runs it: MAS-1630 | 10.2 |
| | the card on the level: MAS-1631 | 10.3 |
| | G5 and G12 to G14 on the level too: MAS-1658 | |
| | the hand-over's truth sets, a blind set for the gate only: MAS-1632, which waits for peaky's side, MAS-1653 | 10.4 |
| | the search winners' rivals measured, kept off by default: MAS-946, decision MAS-1681 | 4.15b |
| | the card's targets, a decision: MAS-1654 | |
| **2 · Facts in one place** | `tiering.py` split, a pure move: MAS-1383 | |
| | the facts in modules of their own, checked in CI: MAS-1650 | |
| | the fact map, each input of peaky's level rules against Mascope's fact or marked missing: MAS-1645 | 10.6a |
| | the missing facts the map filed: MAS-1697 to MAS-1709; what stands for peaky's tier and confidence, a decision: MAS-1710; each reference source's role, a decision: MAS-1711 | |
| | the negative record: MAS-1651 | |
| | the hand-over's other rules binned one by one: MAS-1639 | 10.10 |
| | the quality plan's leftovers sorted: MAS-1655 | |
| **3 · The level on peaky's rules** | the level derived by peaky's rules, stored levels derived again, engine 0.6.0: MAS-1634 | 10.6b |
| | the search winners' rivals measured by default, if the decoys stay off level 4: MAS-1686 | 4.15b |
| | each later peaky release reviewed: MAS-66 | 5.1 |
| **4 · The engine's own choice** | the tier's rules sorted into facts, choices and priors: MAS-1636 | 10.7 |
| | the names, decision 43: MAS-1652; then the rename: MAS-1657 | |
| **5 · What users see** | the tier leaves the ledgers, the inspector, the exports and the SDK's user columns: MAS-1637 | 10.8 |
| | a peak without a formula says why: MAS-1656 | |
| **6 · What the card still shows** | TOF, the assignment reads its calibration's span: MAS-1638 | 10.9 |
| | MS/MS levels: MAS-942; the same air on two instruments: MAS-944 | 5.8e, 5.8g |

Step 10.5 was decision 40 (MAS-1633).

```mermaid
flowchart LR
  M1["1 · Measure on the level"] --> M3["3 · The level on peaky's rules"]
  M2["2 · Facts in one place"] --> M3
  M3 --> M4["4 · The engine's own choice"]
  M4 --> M5["5 · What users see"]
  M3 --> M6["6 · What the card still shows"]
  M4 --> G["The parity gate"]
```

- **Milestones 1 and 2 run side by side.** Neither moves a formula, a level or a
  tier: one changes what is measured, the other where a fact is kept.
- **No assignment rule changes before the card reads the level and the fact map
  exists**, unless it fixes a plain bug (decision 42). A rule tuned on the tier
  would be tuned on a reading that is going away.
- **TOF waits for the card and the truth sets.** Read one sample at a time, the
  reference states no level on a TOF, and it finds under half of the formulas
  on its own TOF truth list. Work on the TOF data itself goes on meanwhile.
- **Milestone 6 is filled from the card**, not from the old list. What the gate
  still waits for is filed as its blocker.

## From the quality plan

The quality plan's project takes no new work and closes once its open issues are
sorted (MAS-1655). Each was written against the tier and the older reference, so
each is checked against the fact map, the binned rules and the newest card. Then
it moves here with a brief on the level, moves to another project, or closes with
the reason.

Already placed on 2026-12-14:

- **How fast a batch is assigned, and the fold-in**, which change no result:
  [Assignment speed and fold-in](https://linear.app/ultra-trace/project/assignment-speed-and-fold-in-7a4f821da666)
  ([`assignment_performance.md`](assignment_performance.md)).
- **The TOF signal** (baseline, noise, crowded peaks): milestone 5 of
  [TOF mass calibration](https://linear.app/ultra-trace/project/tof-mass-calibration-8271ef05d142).
- **Closed as overtaken by decisions 39 and 40:** whether the tier bounds the
  level (MAS-1481), which test holds a swapped adduct at assigned (MAS-1547), a
  batch escape for a tier rule (MAS-1548), a cap of Mascope's own level rules
  (MAS-1549), and the repair of level 2b on a list's mark (MAS-1267). What each
  measured is noted on the step that can use it.

## Decisions

The numbering goes on from the quality plan, where 1 to 40 stay.

41. **One gate** (agreed 2026-12-14 with the plan owner). The stage 3 gate
    (3.7, MAS-60) and the stage 4 gate (MAS-1104) are retired. They judged the
    engine on the tier, which no user will see, and on level rules that decision
    40 replaces. What was still right in them is read once, on the level, in the
    parity gate (MAS-1118): the cylinder sets, a chemist's reading of the
    brightest rows, the plausibility readings and the decoy arms. An engine
    version no longer belongs to a stage: it is bumped by the step that changes
    results, and 0.6.0 is MAS-1634's.
42. **The bench before the rules** (agreed 2026-12-14 with the plan owner). No
    assignment rule changes before the card reads the level and the fact map
    exists, unless the change fixes a plain bug.
43. **The tier is renamed to the disposition** (taken 2026-12-14 by the plan
    owner, MAS-1652). Its values are `adopted`, `proposed`, `set_aside` and
    `none`, for today's `assigned`, `candidate`, `below_assignability` and
    `unassigned`. Sorting the rules (MAS-1636) may still show that fewer values
    are needed; that changes their number, not their names. Until the rename
    (MAS-1657) the code, the API and the SDK keep the old words.
