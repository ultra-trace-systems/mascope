`ULTRA TRACE MASCOPE - DESIGN DOC - ASSIGNMENT LEVELS`

# Assignment levels: one statement of confidence, apart from the engine's own choice

- **Status:** building
- **As of:** 2027-01-02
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
enumeration; `split`, the decompositions of its ion (MAS-1702); and, on a
uronium run, `amine`, what the amine gate and the NH4 admissibility rule read
of each `[M+NH4]+` reading of its ion (MAS-1703). The tier
rules cite the fact; the level reads it. A row from before has no such record, and its facts are read off
its tier reasons in one place (`peak_facts.fact_of`). The facts have modules of
their own (`peak_facts`, `line_reading`, `line_facts`, `peak_separation`,
`rival_tests`, `name_universe`, `batch_vetoes` for a batch peak's isotope
vetoes and its 13C carbon count, MAS-1701, `split_facts` for the split's
decompositions, MAS-1702, `route_facts` for a batch peak's route fact,
MAS-1704, since MAS-1708 `fluorine_facts`, `amine_facts` for the amine gate's
and the NH4 admissibility rule's inputs, MAS-1703, `tof_facts` for the
instrument class and the TOF test set, MAS-1709, `series_facts` for a
batch peak's CH2 and CF2 chains, MAS-1705, `isotope_line_facts` for a
reading's isotope lines over its files and peaky's tests a, b, c and k,
MAS-1699, and `series_line_facts` for a batch peak's lines read along the
batch's series, MAS-1700), which import neither side.
The name universe (MAS-1706) is recorded the same way, as
`peak_facts.name_universe`: the
compounds the reference sources know for the row's neutral formula, by role and
uncapped, read before the level and not by it yet. The level's modules and the
disposition's import the facts and never each other, and `tooling/structure.py
check` fails a PR that crosses the line. A run records its summary of levels
beside the tiering record, under `identification_level` in its config; a run from
before keeps it inside the tiering record, where readers still find it. No level,
tier, role or formula moved. The calibrated window joins the facts with MAS-1697
(`calibrated_window`, `batch_window`): each sample's, its batch's pooled core and
run window, and each row's and batch peak's place in them ("The fact map", step 1).
The level space and the competitors join them with MAS-1698
(`level_competitors`, over `mascope_tools.composition.level_space`): the families
each sample's readings open and each of the batch's ionization modes', each
committed row's competitors in its window as `peak_facts.competitors` and its
own-line opening as `peak_facts.own_line_open`, and each batch peak's competitors
in its window record, in its own mode's space. A reading's isotope lines join
them with MAS-1699 (`isotope_line_facts`, over
`mascope_tools.composition.line_tests`): each committed row's lines in its
sample and its competitors', with the tests over that one file, as
`peak_facts.isotope_lines`; the sample's height gate and line efficiency in the
run's level space record; and each batch peak's tests over its samples in its
level record's pair facts ("The fact map", step 1). The series line test and the
13C gate join them with MAS-1700 (`series_line_facts`, over
`mascope_tools.composition.series_lines`): on an Orbitrap, each batch peak's
lines read along the batch's series, judged by the run's own band per line and
S/N bin, with the carbon range its 13C line admits, in its level record's pair
facts as `series_lines`, and the run's bands per ionization mode in the level
stage's outcome; per sample, each committed row's 13C gate as
`peak_facts.isotope_lines.c13_gate`, and the run's own 13C band in its level space
record ("The fact map", step 4).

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

**Built (MAS-1634).** The level is derived by peaky's rules from the facts the
runs record. The vocabulary is `level_scale` (the 13 codes, the buckets
`reagent` and `NA`, the claims, the fact kinds and families); the rules are
`level_rules`, rules version 11, over `PairFacts`, the contract's terms for one
pooled pair; `level_inputs` reads a sample's row and its run's records into
them, and `batch_level` a batch peak's pooled records. The urea
cluster-partner rule, laid over a batch's levels, is `cluster_partner`.
Stored runs are re-levelled from their facts by `relevel` (the maintenance
script `relevel_runs`); a run that lacks a fact the rules read states no level
and is marked `needs_rerun`, its level of the old scale kept as
`identification_level_before`, never relabelled. The engine is 0.6.0. The
reduced decisions the step took itself, each a reading of the contract on
Mascope's facts:

- **The pair** is a batch peak's reading, one per ionization mode, not every
  merged row of one (neutral, adduct): the facts are recorded per batch peak.
  Its window is its own mode's (MAS-1736): a pair whose mode has no run window
  states no level, whatever the other mode has.
- **A sample alone** reads no series exclusion and no route fact: its run
  records no chains and no traces.
- **An isotope-line competitor** is never excluded on one file, as in the
  contract, and on a batch neither: the height test over its files is not
  recorded. The competitors past the 25 a record lists stand, untested.
- **Carbon on a batch** comes from the series line test; where the series was
  not read (no S/N), no 13C gate can run, and C is no fact.
- **The urea cluster-partner rule** takes (a), the partner's level without the
  pair, from the converged pass. That level rests on the pair, and settles
  nothing, where a series put a competitor of the partner out while either of
  the two is an anchor. Its r is read over a common trend of 10 ions or more,
  and (c) asks for every own line enough files could show. (e) computes the r
  of the cluster and each committed row of Y on another adduct from the
  members' heights, with the route record's own common trend and r.
- **The split is asked in the level's space**, the one the competitors are
  counted in (`level_inputs.split_space`): the level space where it admits the
  committed neutral, else the shadow, never the space widened for its
  competitors. A run records its split in the search grid (MAS-1702), so each
  reading's elements and windows are asked again of the level space the run or
  the batch's mode recorded; a count test's failure stands. X through
  `[M+Br]-` is then open against X + HBr through `[M-H]-`, as in the contract,
  though no grid holds bromine. A run that recorded no level space is marked
  `needs_rerun`.
- **A listed formula** is in the space whatever it is, as the contract asks a
  curated one nothing, but for a radical (below). Any other neutral neither
  space holds is levelled in the shadow where another of the profile's channels
  reads a plausible neutral off its ion (`LevelSpace.reaches`), else in the
  widened space, else it is untestable.
- **A committed radical**, one a list names (HO2) or one the search chose, is
  levelled on its facts (MAS-1710, 3A): its odd electron puts it out of no
  space (`LevelSpace.verdict`, `committed`), and every other count test is
  asked of it. Its own split is never plausible, so it reads 4c at most:
  neither the 15N label nor the amine gate pins one. One that only the formula
  search names, no reference list nor the target library, reads 5a at most
  where its ion holds an odd electron (`level_scale.CEILING_RADICAL`, decision
  46). Through `[M+Br2]-` a radical's ion is a closed shell, which a molecule
  makes as well, and keeps its 4c. As another ion's neutral
  or a split's a radical is none the space holds, even one a list names, so it
  is no competitor and opens no split (MAS-1465). The contract
  differs on three counts: its space asks the DBE of a neutral no list names
  (`degeneracy._space_reason`), which would leave such a radical untestable,
  though its search commits none; the label pins a listed one; and its window
  holds the two its registry names (HO2, IO2), which a split does not (§6.2).
- **Who protects Y at the amine gate.** The contract protects what its list
  pass alone committed, on a peak its grid left unread. Here every list is
  matched before the search, so the gate counts a person's row, and a listed
  neutral (a target library's, a reference list's) whose elements the search
  grid refuses. A listed Y the grid makes keeps its NH4 reading and leaves the
  split open.
- **What a batch's series reads.** A pair the pass rejects or holds under a
  ceiling is no member of a chain, no second route of another pair and no ion a
  competitor's shift can land on. A pair with an element its own line opened
  anchors nothing, pinned or not: its space holds the neutral by that line
  alone. A formate alias takes the route fact and leaves the anchor's route tag.
- **The name hold** (`series_name_hold`) reads the batch peak's CH2 chain: at 4
  unrejected members, itself included, one named compound gives no 3c. A sample
  alone has no chain and no hold.
- **Left different from the contract's split.** The level space lacks the
  contract's minimum carbon for a halogen in a neutral (MAS-1698's space), and
  a bromine ion's merged lines are not tested jointly (`br_own_line_open`,
  below). A sample's own-line opening reads the line's state in its envelope
  (MAS-1698's record), a batch peak's the line tests, as the contract's does.
  An X + reagent isobar that only a window refuses stays live, as the
  contract's text has it (§6.3); its code drops one that needs a family the
  run opened. The locked side channels' readings are those the run recorded, a
  disclosure and no level.
- **Where a letter still differs from the reference's** on a reading both
  commit, a fact does: the engines' scores on either side of 0.80; the
  competitors, of an element only one run opened or tied in one engine alone;
  a line's peak, which one engine reads as another ion's; a channel only the
  reference committed through; and the setters of implausible chemistry, which
  are decision MAS-1710's.
- **A row no stage elected** (a person's, a batch's listed species) reads the
  ion formula at best, 4c, where its run's facts reach it, and 5a where no run
  enumerated its competitors. What its run recorded of the instrument, the
  level space and the channels levels it on the day it is written, as a
  re-level levels it (`level_inputs.recorded_facts`): `NA` on a TOF sample,
  the reagent's bucket for its own molecule.
- **The claims' mapping** (version 3) reads the level map's evidence sets: a
  standard alone, a separation alone and the data and a list agreeing name a
  compound, 3c; a pattern with its split open is 4c.
- **The card's G15 on the level** counts the rows at 4 or above a 5b rule
  names, at 0, in G13's and G14's place on the level; the reference's codes
  read as they are.
- **The rows the step holds down**, which the daily card cannot fail while
  the truth sets are off the bench, are counted on the card itself: of the
  reference's rows at 4 or above, those the first engine commits the same
  formula on below 4, by the rule that holds each (`G2_level_held`), read off
  the head of the row's level line, where the rules write the rule that
  decided first.
- **A decoy arm** is levelled in its control's calibrated window, as the
  contract levels an arm in its main run's context (§10.4): its rows are
  placed, and their competitors counted, in the window the control recorded.
  The arm's own line efficiency and 13C band are still its own, where the
  contract takes its main run's; on the demo bromide sample the two runs'
  efficiencies agree and neither 13C band is calibrated.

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

  **Built so far** (MAS-1651). The formula search says on each peak it found
  nothing for whether it searched it, found no formula in the window or
  refused every candidate, and keeps the three closest refused ones with the
  test that refused each (`mascope_tools.composition.search_outcomes`). A
  run's unassigned rows each carry one reason under `provenance.unexplained`
  (`peak_assignments/unexplained.py`, a fact module): `search_off`,
  `below_height_limit`, `past_peak_limit`, `no_formula_in_window`,
  `every_candidate_refused`, `reading_taken_away` with the step (`election`,
  `envelope_claim`, `judging`) and `cleared_by_hand`. What was searched is
  the run's resolved profile and its config's `unexplained.channels`, not
  copied onto rows. The candidates are kept from S/N 5, peaky's limit, the
  plan owner's choice from a measurement on the demo batches (MAS-1717). A
  batch peak that reads nothing states one reason too: the batch search's
  own result, else its samples' (`batch_peak_occurrence.unexplained`). A
  line of another batch peak's ion states none, whether its samples voted it
  or a standing stamp names its parent (`batch_unexplained`).
- **Shown** (MAS-1656) in the ledger, the inspector, the exports and the SDK,
  in words a chemist can act on.

  **Built** (MAS-1656). The slim ledger row serves the record in columns of
  its own (`unexplained`, `unexplained_rule`, `unexplained_refused`,
  `refused_candidates`; `unexplained.ledger_columns`), the batch ledger the
  batch peak's record (`unexplained`, `batch_unexplained.standing_record`),
  and the export and the SDK's member rows both, the candidates as one flat
  cell. The inspector's **Why no formula** says it in one sentence with the
  run's element grid, window and limits, lists the closest refused formulas
  under **Refused, not suggestions** with no tier or level, and names the
  next step (the run's limits, or the chemistry); a batch peak's **Why
  unassigned** says the same. Both ledgers filter on the reason in **Show**
  and sort brightest first. A run or a batch from before the record says it
  did not record why. An import cannot forge the record (a server-owned
  provenance key).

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
  first number is 93 %. The targets on the level were set from its first cards
  ("The card's targets", below).
- **The reference is read, not targeted** (decisions 18 and 27). Agreement with
  it is a reading. Truth sets and decoys say who is right.
- The tier's readings stay beside the new ones, marked as readings, until the
  tier leaves the user's view. G5 and G12 to G14 on the tier keep their
  targets (the plan owner, 2026-12-14): they check that the tier's rules hold,
  and those rules still run (MAS-1658).

### The card's targets

Set by the plan owner on 2026-12-20 (decision 44, MAS-1654), from develop's
card of that night and the reference's own rows, read the same way. The decoy
row was set again on 2027-01-01, on MAS-1634's rules (decision 45, MAS-1937).
A target can fail a PR: by a new miss, or by making worse a miss develop
already has. They are in `tooling/assignment_compare/thresholds.json`.

| reading | sets | target | develop, 2026-12-20 |
|---|---|---|---|
| decoy rows at 4 or above, % of the arm's committed rows | Orbitrap, each arm | no worse than MAS-1634's end card, per set | Db 0, 1, 8.1; Du 0.9, 0.5, 0.2; Nq 2.6, 0.3, 0 (+9 ppm, -9 ppm, swapped adducts) |
| G6: rows at 4 or above on a peak the reference reads as another compound's isotope line | every set | at most 5 | Db 1, Du 225, Nm 1, Nc 2, Na 2, Nq 34 |
| G7: rows at 4 or above beyond 3 sigma with no isotope line that tracks them | every set | 0 | Db 149, Du 51, Nm 23, Nc 2, Na 1, Nq 0 |
| G5: peaks the reference states at 4 or above that Mascope never searched | Orbitrap | 0 | 0 |

- **Decoys, no worse than MAS-1634's end card.** Decision 44 set at most 1 %, on
  the rules before peaky's: seven of the nine arm readings met it, and with the
  search winners' rivals measured (below) the same nine read 11 to 82 %. Peaky's
  rules state 4b by exclusion, so a wrong formula alone in its window can read 4
  in the reference's own arms too: on one uronium file, 22 of its 46 rows at
  -9 ppm. A fixed share would fail the rules the level now follows. Each arm
  holds what that card reads, set by set, so a later step may not let more decoy
  rows reach 4.
- **G6, 5 rows.** Such a row is an error whoever names the compound. On 246 of
  the 261 rows of Du, Nq and Na, Mascope itself states that compound at 4 or
  above in the same sample. On Du most are CHO formulas on a siloxane's 30Si
  line. The other four sets read 1 or 2. MAS-1634's rules count such a line as a
  competitor, and its card misses the target all the same. The plan owner
  accepted the miss in that step alone (decision 45). MAS-1949 finds where it
  comes from.
- **G7, 0.** A formula that sits off the run's mass model with no isotope line
  behind it is not known at level 4. The reference gives the same formula on
  none of the 226 rows. At the card's width its own ledgers hold 7 rows beyond 3
  sigma on the Orbitrap sets, each with an isotope line. 130 of Mascope's are
  two formulas on Db, C8H11NO11 and C8H11NO12.
- **G5, 0.** It asks whether a peak was looked at, not whether the two engines
  agree. A TOF's reference states no level, so it is not read there.

Every other reading on the level is a reading:

- **G1, G2, the level shares and the level against the reference's** measure
  agreement with the reference (decisions 18 and 27). So do the rows a batch
  series lifts, beside G12.
- **G9, implausible neutrals.** Its shape rule counts real compounds. On Du most
  of Mascope's 1,193 rows are siloxanes, triethyl phosphate and dimethyl
  sulfoxide, and the reference's own share is 3.6 %.
- **G11, formate pseudo-acids.** 0 on every set. The reference has 6 such rows on
  Db, all C11H18O4, under 0.1 % of the intensity.
- **G12, lone peaks.** One may reach 4 when every rival is excluded (MAS-1635).
- **G13 and G14.** Both are 0 today, but MAS-1634 replaces the two rules they
  check. Its own check, G15, takes their place: no row at 4 or above that a 5b
  rule names.
- **The TOF decoy arms.** 56 rows at 4 or above over 15 samples and both arms on
  the rules before peaky's. Under peaky's a TOF sample alone reads `NA`, so its
  arms have no row at 4 or above, and they take no target.

Two things the targets do not see:

- **A card without the decoy arms.** Most PR cards run none, so a step that
  changes the level's rules asks for them in its `**Bench.**` line.
- **A step that states less.** Nothing on the daily card fails a PR that puts
  fewer formulas at 4 or above. The truth sets say what is missed (MAS-1632).

Decision 44 asked for the values to be read again once, on MAS-1634's card,
before the parity gate. Decision 45 is that reading.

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

### The fit score three ways

The science review of 2027-01-01 found two things in the fit score
(`heuristic_filter.score_pattern_v2`, MAS-1828 findings 1 and 2). It weighs
each isotope line by its predicted share, so the monoisotopic line decides
almost alone. And an absent line costs a fixed 0.3, so a missing line can
outscore one that is slightly off. The plan owner chose to measure before
choosing (MAS-1888). Two scorers were set beside the shipped one, as tooling
in `tooling/score_eval/`, and every committed row of the bench's runs was
scored all three ways.

| scorer | how it combines the lines' likelihoods |
|---|---|
| as shipped | geometric mean weighted by each line's predicted share; an absent line that should have been seen costs 0.3 |
| summed | the product of the same likelihoods, unweighted: the sum of their logarithms, exponentiated so it stays on 0 to 1 |
| censored | the summed score with an absent line's 0.3 replaced by the chance it would have read under the detection threshold, `Phi(threshold - expected S/N)` (the Tobit likelihood, Tobin 1958, at Currie's 1968 detection limit) |

**The review's arithmetic holds.** A C10H16NO7- ion at anchor S/N 1000, width
0.6 ppm, every line in place but the 13C line:

| 13C line | as shipped | summed | censored |
|---|---|---|---|
| in place | 1.00 | 1.00 | 1.00 |
| 10 % high | 0.82 | 0.14 | 0.14 |
| 15 % high | 0.65 | 0.01 | 0.01 |
| 39 % off | 0.26 | 0.00 | 0.00 |
| absent | 0.89 | 0.30 | 0.00 |

The shipped score ranks the absent line above the one 10 % off; so does the
summed score. Only the censored one puts the absent line last. A lone weak
peak with an exact mass and no line above the noise scores 1.00 shipped and
summed, 0.97 censored.

**How it was measured.** `fit_rows.py` reads each committed row (a
monoisotopic row with a formula) of a sample's control run and of each decoy
arm's run of that control. A run stores the fit but not the frame the fit was
scored on: an absent line, each line's predicted share and its S/N are not in
the database. So each row's lines are read again through the engine's own
chain (`seeded_scoring.score_seeds`), at the measurement model the run
recorded, a decoy on its arm's moved axis. The shipped score of those lines
is the stored fit on 99.998 % of the 623,426 rows: to the four decimals a
control run stores, and exactly on a decoy arm's. `fit_report.py` makes the
tables, and counts the rows that differ (14 here) and those that could not be
read (none here). A CLI test holds the shipped scorer to `score_pattern_v2` and
to the stored fit of rows sampled from a private copy of the nitrate sets.

The rows are those of develop's baseline card of 2027-01-01 (commit
`eb9a8d99a`, with the decoy arms), all six sets, read by the plan owner on
the shared bench (MAS-1950). Confirmation is the reference's (peaky
`v0.11.0b1`): the same neutral formula on the same peak. No set of the bench
has an authors' list.

A private copy of the four nitrate sets, run at the same commit, gave the
same control and shifted-arm rows, formula by formula. Its swapped-adduct arm
was another decoy: it searched iodide and bromide, the shared bench chloride
and iodide. An arm takes the first wrong adducts its deployment holds a
mechanism for (`decoy.swap_channels`), so that arm's numbers compare only
between deployments that hold the same ones. With iodide and bromide Nq's
swapped arm read 0.78 / 0.74 / 0.80.

**Separation** is the area under the ROC curve: the chance a control row
outscores a decoy row, with ties counted half. It is read on all control
rows, and on the reference-confirmed rows alone, right formulas against wrong
ones:

| set | arm | control rows | decoy rows | AUC shipped | summed | censored | confirmed rows: shipped | summed | censored |
|---|---|---|---|---|---|---|---|---|---|
| Db | +9 ppm | 41,594 | 43,911 | 0.61 | 0.57 | 0.57 | 0.75 | 0.67 | 0.68 |
| Db | -9 ppm | 41,594 | 44,245 | 0.68 | 0.64 | 0.64 | 0.79 | 0.72 | 0.73 |
| Db | swapped adducts | 41,594 | 46,351 | 0.56 | 0.53 | 0.54 | 0.69 | 0.62 | 0.63 |
| Du | +9 ppm | 107,197 | 99,274 | 0.79 | 0.73 | 0.73 | 0.84 | 0.77 | 0.77 |
| Du | -9 ppm | 107,197 | 104,643 | 0.80 | 0.76 | 0.75 | 0.85 | 0.79 | 0.79 |
| Du | swapped adducts | 107,197 | 85,762 | 0.86 | 0.80 | 0.80 | 0.90 | 0.83 | 0.83 |
| Na | +0.35 Da | 4,804 | 1,926 | 0.79 | 0.56 | 0.64 | 0.84 | 0.57 | 0.60 |
| Na | swapped adducts | 4,804 | 4,719 | 0.64 | 0.60 | 0.61 | 0.68 | 0.61 | 0.57 |
| Nc | +0.35 Da | 1,477 | 153 | 0.58 | 0.54 | 0.52 | 0.67 | 0.59 | 0.51 |
| Nc | swapped adducts | 1,477 | 1,439 | 0.56 | 0.58 | 0.64 | 0.68 | 0.64 | 0.65 |
| Nm | +0.35 Da | 6,421 | 378 | 0.67 | 0.51 | 0.45 | 0.57 | 0.39 | 0.34 |
| Nm | swapped adducts | 6,421 | 5,856 | 0.62 | 0.59 | 0.63 | 0.51 | 0.50 | 0.55 |
| Nq | +9 ppm | 6,384 | 5,603 | 0.55 | 0.51 | 0.52 | 0.73 | 0.61 | 0.63 |
| Nq | -9 ppm | 6,384 | 6,728 | 0.46 | 0.45 | 0.48 | 0.62 | 0.54 | 0.57 |
| Nq | swapped adducts | 6,384 | 4,561 | 0.68 | 0.63 | 0.66 | 0.83 | 0.68 | 0.72 |

Decoy rows above the control's median, %:

| set | arm | shipped | summed | censored |
|---|---|---|---|---|
| Db | +9 ppm | 35 | 40 | 40 |
| Db | -9 ppm | 29 | 33 | 33 |
| Db | swapped adducts | 41 | 46 | 46 |
| Du | +9 ppm | 17 | 20 | 20 |
| Du | -9 ppm | 17 | 20 | 20 |
| Du | swapped adducts | 11 | 13 | 12 |
| Na | +0.35 Da | 3 | 45 | 20 |
| Na | swapped adducts | 32 | 39 | 35 |
| Nc | +0.35 Da | 46 | 49 | 43 |
| Nc | swapped adducts | 37 | 40 | 27 |
| Nm | +0.35 Da | 29 | 49 | 56 |
| Nm | swapped adducts | 32 | 36 | 35 |
| Nq | +9 ppm | 43 | 53 | 53 |
| Nq | -9 ppm | 54 | 55 | 54 |
| Nq | swapped adducts | 25 | 28 | 28 |

**The bands.** Control rows under the two bands the tier and the level read,
%, and the reference-confirmed rows under 0.45:

| set | control rows | under 0.75: shipped | summed | censored | under 0.45: shipped | summed | censored | confirmed rows | confirmed under 0.45: shipped | summed | censored |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Db | 41,594 | 48.7 | 58.9 | 60.4 | 22.8 | 39.4 | 40.1 | 15,792 | 2.3 | 23.0 | 23.8 |
| Du | 107,197 | 20.0 | 34.8 | 35.3 | 7.1 | 19.3 | 19.4 | 80,137 | 1.0 | 14.6 | 14.6 |
| Na | 4,804 | 34.0 | 90.6 | 98.0 | 6.0 | 89.3 | 91.7 | 842 | 0.7 | 96.9 | 97.1 |
| Nc | 1,477 | 58.3 | 90.1 | 97.4 | 16.3 | 85.9 | 88.5 | 313 | 3.5 | 85.6 | 88.2 |
| Nm | 6,421 | 28.9 | 62.0 | 75.1 | 8.2 | 58.4 | 59.6 | 376 | 10.6 | 71.8 | 73.9 |
| Nq | 6,384 | 52.8 | 59.1 | 59.4 | 22.8 | 39.1 | 39.4 | 1,183 | 1.9 | 26.8 | 26.9 |

Every control row that changes side of a band moves down. A product of
likelihoods is never above their weighted geometric mean, so the summed score
cannot move a row up. Against the summed score, 29,351 rows cross 0.45, 15,766
of them confirmed, and 25,826 cross 0.75, 18,687 confirmed. Against the
censored one, 29,961 cross 0.45, 15,936 confirmed, and 28,321 cross 0.75,
19,388 confirmed. The confirmed formulas that most often fall under 0.45 on
the summed score, with their rows and median scores:

| set | confirmed formulas | most often (rows, shipped to summed) |
|---|---|---|
| Db | 271 | C9H14O5 (88, 0.88 to 0.09), C10H14O6 (80, 0.77 to 0.15), C10H16O6 (79, 0.76 to 0.05) |
| Du | 318 | C10H16O2 (232, 0.95 to 0.04), C10H16O5 (232, 0.90 to 0.00), C6H14O4 (216, 0.91 to 0.07) |
| Na | 660 | C6H5NO4 (6, 0.82 to 0.26), C5H8O5 (6, 0.88 to 0.24), C5H6O5 (6, 0.89 to 0.09) |
| Nc | 228 | C13H13NO5 (4, 0.82 to 0.09), C13H14O10 (3, 0.83 to 0.09), C15H16O11 (3, 0.73 to 0.06) |
| Nm | 172 | C12H10O8 (4, 0.77 to 0.08), C2H4O4 (4, 0.80 to 0.07), C4H8O4 (4, 0.67 to 0.06) |
| Nq | 74 | C7H8O5 (10, 0.69 to 0.00), C6H5NO3 (10, 0.59 to 0.00), C4H2O4 (9, 0.81 to 0.08) |

`fit_report.py --all-crossings` lists every formula, for both scorers and both
bands.

- **The shipped score separates best overall.** Its AUC is the highest on 12
  of the 15 set and arm pairs, and on 14 of them for the confirmed rows. On
  the two demo sets, which hold 89 % of the control rows, it leads on every
  arm.
- **The censored score leads on three arms.** They are the swapped adducts of
  two TOF sets, Nc (0.64 against 0.56) and Nm (0.63 against 0.62), and Nq's
  -9 ppm arm (0.48 against 0.46). On confirmed rows it leads on Nm's swapped
  adducts alone (0.55 against 0.51). The summed score passes the shipped one
  once, on Nc's swapped adducts (0.58).
- **On the TOF sets the alternatives charge lines that are only hidden.** 70
  to 97 % of the confirmed rows have a line the gate called detectable that is
  not in the gated frame. On a TOF that line is usually predicted under what
  the peak list keeps, and less often beside a taller peak or outside the
  15 ppm window (the TOF lines below), so the absence is not evidence against
  the formula. Both alternatives charge it at full weight, and put 72 to 97 %
  of the confirmed rows under 0.45.
- **On the Orbitrap sets an absent line is rare.** 1 to 2 % of the confirmed
  rows have one. There the lines that are present decide: 19 % of Nq's
  confirmed rows, 5 % of Du's and 3 % of Db's have an isotope line with a
  likelihood under 0.1. The product lets such a line decide. The weighted mean
  gives it its share of the weight, about a tenth for a 13C line.
- **Nq's shifted arms separate under no scorer.** Their AUC over all committed
  rows is 0.45 to 0.55 for all three. On Db it is 0.57 to 0.68 and on Du 0.73
  to 0.80, with the shipped score ahead. MAS-946 found what separates those
  arms at level 4 or above: the mass error against the run's own accuracy.
- **The bands are the shipped score's.** The other two would need bands of
  their own before their shares could be compared. The AUC does not depend on
  a band.

**The shipped fit chose the rows.** In the control and in every decoy arm, the
run gave each peak its formula by the shipped fit. The untargeted search, which
made 92 % of the rows, elects on the fit and then on the closest mass
(`heuristic_filter._candidate_rank_key`); Stage A elects on the fit times the
formula's plausibility (`engine.invert_matches_to_peak_assignments`). So the
three scorers are compared on the shipped score's own picks. Whether another
scorer would have picked a better formula for a peak was not measured.

Bands fitted to the alternatives were not measured either.

**Two more readings, taken for the decision** (MAS-1956). They come from the
plan owner's answer, not from `fit_report.py`.

*The scorer between the three*: the shipped weighted mean, with an absent line
charged `Phi(threshold - expected S/N)` in place of 0.3. It was read on a sample,
at most 2,500 rows per set and group, so its shipped columns differ a little from
the tables above. The AUC is of confirmed rows against decoy rows:

| set | arms | AUC shipped | AUC between | confirmed under 0.45, %: shipped | between |
|---|---|---|---|---|---|
| Db | +9 ppm / -9 ppm / swapped adducts | 0.75 / 0.79 / 0.70 | 0.75 / 0.78 / 0.71 | 2.3 | 2.6 |
| Du | +9 ppm / -9 ppm / swapped adducts | 0.86 / 0.86 / 0.90 | 0.86 / 0.85 / 0.90 | 0.7 | 1.0 |
| Nq | +9 ppm / -9 ppm / swapped adducts | 0.73 / 0.62 / 0.82 | 0.73 / 0.65 / 0.82 | 1.9 | 1.8 |
| Na | +0.35 Da / swapped adducts | 0.84 / 0.68 | 0.85 / 0.63 | 0.7 | 70.0 |
| Nc | +0.35 Da / swapped adducts | 0.67 / 0.68 | 0.65 / 0.72 | 3.5 | 59.1 |
| Nm | +0.35 Da / swapped adducts | 0.57 / 0.52 | 0.49 / 0.63 | 10.6 | 48.1 |

On the Orbitrap sets it is the shipped score within 0.03. On the TOF sets it is
better on two pairs, worse on two and not told apart on two (bootstrap, 95 %).

*The TOF lines the score charges*: the runs' own line records, on 1,526 confirmed
rows of Na, Nc and Nm. They have 1,733 isotope lines with no match in the 15 ppm
window:

| what the run says of the line | lines |
|---|---|
| predicted under what the peak list keeps there | 1,473 (85 %) |
| cannot be read, nearly always beside a taller peak | 173 (10 %) |
| found, but more than 15 ppm off | 62 (4 %) |
| absent | 25 (1.4 %) |

The fit does not read these records. 924 of the 1,526 rows (61 %) score under
0.80, and 21 of those have a line that is truly absent. Without the charge, the
decoy rows at 0.80 or above would go from 2 to 34 % to 53 to 77 %, by arm.

**The score stays as it is** (decision 47). The method page and `fit_score.md` say
what it does not do (MAS-1965).

### The mass scatter against the scoring width, measured

The fit score reads a mass error through a Gaussian as wide as the run's fitted
width, with 0.5 ppm (`PRED_SIGMA_PPM`) and 2.36 / S/N ppm (`MASS_SNR_K`) added in
quadrature. Where that width equals the true scatter, one line of a right formula
falls under the assigned band (0.75) past 0.76 widths, 44.8 % of the time, and
under the candidate band (0.45) past 1.26 widths, 20.6 % of the time. MAS-1889
measured how wide the width is, on the 185 control runs of develop's baseline
card of 2026-12-31 (c58b11cbb), with `bench.py mass-scatter --card
origin-develop/20261231-013003`.

A row is **confirmed** where the reference commits the same formula through the
same adduct on the same peak. No set on the bench carries an authors' list yet.
Spreads are robust ones (scaled MAD), the plain standard deviation in brackets.

| | Db | Du | Nq | Nm | Nc | Na |
|---|---|---|---|---|---|---|
| class | Orbitrap | Orbitrap | Orbitrap | TOF | TOF | TOF |
| fitted width, ppm, median of the runs | 0.28 | 0.21 | 1.12 | 5.26 | 2.84 | 2.73 |
| run's scoring width, ppm | 0.57 | 0.54 | 1.23 | 5.28 | 3.04 | 3.04 |
| confirmed M0 rows | 15,792 | 80,137 | 1,183 | 376 | 313 | 842 |
| their scatter, ppm | 0.25 | 0.21 | 0.67 | 1.68 | 1.47 | 1.24 |
| in widths, S/N term included | 0.40 (0.42) | 0.37 (0.35) | 0.56 (0.48) | 0.43 (0.42) | 0.48 (0.41) | 0.40 (0.38) |
| all committed M0 rows, in the same widths | 0.70 (1.09) | 0.45 (0.67) | 1.12 (0.93) | 0.40 (0.74) | 0.73 (0.91) | 0.40 (0.60) |
| all committed rows, isotope lines too, in the run's width | 0.77 (1.25) | 0.53 (0.97) | 1.10 (0.92) | 0.41 (0.78) | 0.75 (0.97) | 0.41 (0.63) |
| confirmed past 0.76, % | 7.3 | 2.4 | 6.5 | 33.8 | 15.7 | 5.2 |
| confirmed past 1.26, % | 0.3 | 0.1 | 0 | 9.6 | 0 | 0 |
| past 0.76 with only the 0.5 ppm taken off, % | 28.4 | 30.9 | 15.0 | 34.3 | 17.3 | 5.3 |

The confirmed rows' scatter by S/N, in ppm, beside the two laws. *Score law* is
the whole scoring width. *Gate law* is the mass gate's 1.15 / sqrt(S/N). The gate
does not follow it all the way: it allows the class's width, 0.3 ppm on an
Orbitrap and 3 ppm on a TOF, and widens that by the law below S/N 15 only. The
*gate* columns are what it allows. The law was measured on an isotope line's error
less its parent's, not on one line's error as here. The TOF sets are given apart,
since their centres differ.

| S/N | Db + Du + Nq | score law | gate law | gate, Orbitrap | Nm | Nc | Na | score law, Nm / Nc, Na | gate, TOF |
|---|---|---|---|---|---|---|---|---|---|
| under 5 | 0.33 | 0.80 | 0.57 | 0.58 | - | - | - | - | - |
| 5 to 10 | 0.28 | 0.63 | 0.42 | 0.42 | 1.56 | - | - | 5.28 / - | 4.29 |
| 10 to 20 | 0.23 | 0.57 | 0.31 | 0.32 | 1.47 | 1.53 | 1.12 | 5.30 / 3.04 | 3.0 |
| 20 to 50 | 0.21 | 0.55 | 0.21 | 0.30 | 1.50 | 1.33 | 1.18 | 5.27 / 3.04 | 3.0 |
| 50 to 100 | 0.18 | 0.54 | 0.14 | 0.30 | 1.25 | 1.65 | 1.17 | 5.30 / 3.04 | 3.0 |
| 100 to 300 | 0.18 | 0.54 | 0.09 | 0.30 | 1.79 | 1.56 | 1.39 | 5.27 / 3.04 | 3.0 |
| 300 to 1000 | 0.13 | 0.54 | 0.05 | 0.30 | 2.00 | 1.29 | 1.22 | 5.30 / 3.04 | 3.0 |
| over 1000 | 0.12 | 0.54 | 0.03 | 0.30 | 1.23 | - | 1.82 | 5.30 / 3.04 | 3.0 |

A bin of fewer than ten rows is left out.

Anchors behind a width:

| | Orbitrap, 170 runs | TOF, 15 runs |
|---|---|---|
| fitted on fewer than 20 anchors | 0 | 3 (Nc 2, Na 1) |
| fitted on exactly the minimum, 8 | 0 | 0 |
| median anchors | 216 | 25 |
| search ranked at the class's width, its own fit refused | 9 (Nq) | 15 |
| fitted width under that class width, which then stands | 0 | 8 (Nm 1, Nc 4, Na 3) |

What they show:

- **Does 0.5 ppm match the Orbitrap scatter?** No: on Db and Du the confirmed rows
  scatter 0.25 and 0.21 ppm, which is the fitted width alone, and the 0.5 makes
  the scoring width two and a half times that.
- **Does a TOF need its own S/N law?** These sets show none to fit: from S/N 10 to
  1,000 the confirmed rows scatter 1.1 to 2.0 ppm with no narrowing, and the 2.36
  / S/N term adds under 0.01 ppm to a 3 ppm width at S/N 10.
- **How many right formulas does a TOF lose to the bands?** By their mass alone
  220 of 1,531 confirmed rows (14.4 %) fall under assigned and 36 (2.4 %) under
  candidate, against 3.2 % and 0.1 % on the Orbitrap sets.

Read with them:

- **The 0.5 ppm pays for the bands on an Orbitrap.** Without it 30.3 % of the
  confirmed Orbitrap rows would sit past 0.76 widths, not 3.2 %. On a TOF it does
  next to nothing: 14.9 % without it, 14.4 % with it. It cannot be changed apart
  from the form of the bands (MAS-1828), and a narrower width also moves the score
  under the level's 0.80 bar, which MAS-1956 keeps the score for.
- **The TOF loss is mostly one set's centre.** All 36 rows past 1.26 and 127 of
  the 220 past 0.76 are Nm's, whose confirmed rows sit 0.59 widths off their
  run's centre, about 3 ppm.
- **The bands cost more than the mass term.** 38.5 % of the confirmed TOF rows
  and 9.6 % of the Orbitrap ones have a fit under 0.75. Their isotope lines do
  the rest.
- **Both S/N laws are too wide at the bottom** on Db and Du: under S/N 5 they say
  about 0.80 and 0.57 ppm where the confirmed rows scatter 0.33. On Nq those rows
  scatter 0.57, as the gate's law says, but Nq has 73 of the 8,145 rows there.
- **Confirmed rows are chosen, so their scatter is a lower bound.** Both engines
  pick a formula by its mass, in a window. All committed M0 rows, wrong ones
  included, give the other side: 0.45 and 0.26 ppm on Db and Du. On a TOF,
  where several formulas fit one peak, the pull towards zero is stronger.
- **The rows repeat.** The same ions come back in every sample of a set: the
  97,112 confirmed Orbitrap rows hold 2,676 different ions, the TOF ones 1,181.
  An ion that two sets share counts once.
- **No constant changes here.** The width is the level's window, so a change
  waits for MAS-1634. The choice is MAS-1985.

### Br-(HF) and hydrates, looked for

The science review of 2027-01-01 asked whether two kinds of cluster go unread.
MAS-1896 looked for both. Neither is there to claim, and no rule changes.

**Br-(HF) and CF3O- on a bromide source.** Read with `bromide_hf.py` from the
stored peaks and averaged spectra of the public demo's 80 bromide files (bundle
1.5.0), each ion within 5 ppm:

| ion | m/z | files with a peak | files with any signal | median height | median S/N |
|---|---|---|---|---|---|
| 79Br-(H2O) | 96.9295 | 46 | 46 | 315 | 1.3 |
| 81Br-(H2O) | 98.9274 | 77 | 77 | 622 | 2.7 |
| 79Br-(HF) | 98.9251 | 0 | 0 | - | - |
| 81Br-(HF) | 100.9231 | 0 | 0 | - | - |
| CF3O- | 84.9907 | 0 | 0 | - | - |

- **Neither ion is there**, in the peak lists or in the spectra under them.
- **Br-(HF) does not explain the hydrate's strong 81Br line (MAS-723) here.** That
  line reads strong on the demo too, a median 1.92 times the 79Br line over the 45
  files with both, where 0.97 is predicted. It is one line 6.0 ppm wide, 0.33 ppm
  from its own mass, and Br-(HF) would stand apart 23 ppm below it.
- **It is a weak test.** The hydrate is itself near the noise, so Br-(HF) is only
  known to be under about a third of its 81Br line: the weakest peak a file stores
  is about 200 high. The files start at m/z 82, so nothing can be read against Br-.
  MAS-723 was seen on another instrument.

**Peaks one or two waters above a committed ion.** Read with `bench.py hydrates
--card origin-develop/20261231-013003`, develop's baseline card of 2026-12-31
(c58b11cbb). An ion counts where it is assigned or candidate. Each figure is the
number of peaks inside the run's search window, 3 ppm on an Orbitrap and up to 10
on a TOF, less the number by chance. Chance is the median over 34 steps 8 to 40 mDa
off. First, the peaks with no formula or with one the engine refused:

| | Db | Du | Nm | Nc | Na | Nq |
|---|---|---|---|---|---|---|
| reagent | bromide | uronium | nitrate | nitrate | nitrate | nitrate |
| class | Orbitrap | Orbitrap | TOF | TOF | TOF | Orbitrap |
| peaks read | 20,598 | 9,953 | 1,567 | 573 | 2,024 | 2,495 |
| one water up | 833 | 2,243 | 50 | 35 | 62 | 448 |
| one water down, the mirror | 976 | 2,729 | 93 | 45 | 93 | 306 |
| two waters up | 396 | 1,339 | 3 | 10 | 20 | 137 |
| two waters down | 249 | 1,557 | 8 | 17 | 44 | 118 |
| CH2 up / down | 1,556 / 2,056 | 2,672 / 2,336 | 76 / 114 | 40 / 46 | 67 / 122 | 480 / 540 |
| O up / down | 1,314 / 1,790 | 2,370 / 2,084 | 86 / 110 | 52 / 53 | 76 / 66 | 631 / 412 |

Then the peaks with no formula at all, as counted, with chance in brackets:

| | Db | Du | Nm | Nc | Na | Nq |
|---|---|---|---|---|---|---|
| peaks read | 3,811 | 1,316 | 128 | 124 | 202 | 351 |
| one water up | 1 (1) | 4 (11) | 0 (1) | 0 (0) | 3 (0) | 1 (0) |
| one water down | 4 (0) | 20 (38) | 11 (1) | 2 (0) | 1 (1) | 0 (0) |
| two waters up | 10 (0) | 4 (6) | 0 (0) | 0 (0) | 1 (0) | 2 (0) |
| two waters down | 0 (0) | 89 (42) | 3 (2) | 2 (0) | 1 (0) | 0 (0) |

- **Peaks with no formula are too few to hold a hydrate series:** a step of water up
  finds ten at most on any set.
- **No reagent shows hydrates clearly above the mirror.** One water up finds fewer
  peaks than one water down on bromide and uronium, and about as many over the four
  nitrate sets (595 against 537).
- **Most steps find far more than chance, and water is not the largest.** Formulas
  of one sample differ by whole groups, and CH2 and O, which no cluster adds, find
  as many or more.
- **Nq leans up, for oxygen as for water:** 1.5 times the mirror for both. Db's two
  waters lean up by 1.6, with 38 different ions over chance against 29, where its
  one water leans down.
- **What this cannot see.** A hydrate that the engine read as a molecule holding one
  water more is explained here, so it is not counted. A fragment that lost water sits
  on the mirror and raises it.
- **So no analyte-hydrate channel is asked for.**

### Limits set against the base peak

Three of the reagent pass's limits are a share of the spectrum's brightest peak,
its base peak: the probe that opens a secondary channel, a source ion's claim with
its anchors, and the core of a solvent ladder (`reagents.py`). The reagent ion is
usually that peak. A scan that starts above it asks less, so a fainter trace
passes. And where a scan can show no probe of a channel, the profile decides
whether the channel opens all the same. The science review of 2027-01-01 asked how
often each happens and what rests on it (MAS-1980).

**In one sentence:** on the bench's sets neither point matters in practice, one
bromide file of 80 and no unseen channel, while on narrow uronium scans outside
them the first decides a channel that carries thousands of rows, rightly but on
the wrong peak.

Read with `bench.py base-peak` on develop's baseline card of 2026-12-31
(c58b11cbb). Sets A to G1 are from the agents' testbed, for reagents and windows
the bench lacks. An older engine (0.5.0) made their runs, so their row counts are
that engine's. Uw and Un, and Lw and Ln, are wide and narrow scans of one
instrument each. No iodide file was there to read.

**Where the scans start.** The sets where a file starts above its reagent ion:

| set | reagent | files above | scans start at | brightest peak |
|---|---|---|---|---|
| Db | bromide | 80 of 80 | 83 to 87 | Br3- |
| Du | uronium | 81 of 81 | 122 | an analyte, C10H17O2+ in 75 |
| B | uronium | 4 of 6 | 123 | an analyte, C9H20NO+ |
| Un | uronium | 55 of 55 | 125 | an analyte, C23H47N2O7+ in 51 |
| C | 15N nitrate | 5 of 5 | 131 | an analyte, C11H14O4- |
| Ln | 15N nitrate | 55 of 55 | 130 | an analyte, C11H19O7- in 45 |
| D | bromide | 6 of 6 | 83 to 87 | Br3- |
| P4 | charge transfer, positive | 6 of 6 | 210 to 212 | unexplained in 5 |

The bench's nitrate sets (Nm, Nc, Na, Nq) all hold theirs, as do A, C2, E, F1, F2,
Uw, Lw and P1. P2, P3, P5 and G1 end below it.

**Full scans cut above each anchor, where the answer is known.** 172 files of 13
sets, each cut 2.5 Da above its anchor and read again with the engine's own
functions:

- **The lower limit opens a channel that the whole scan leaves shut on two sets.**
  Cut above Br-, F1 opens formate in 6 of 6 files and dibromide in 1. Cut above the
  nitrate ion, C2 opens formate in 7 of 7, though no nitrate scan read here starts
  there. On the other eleven sets it opens none.
- **Those two sets differ.** C2's probes stand 2.0 to 2.8 times above the file's
  faint peaks, their 5th percentile, which looks like noise. F1's stand 45 to 124
  times above them. Its formate and dibromide may be there, only under 0.01 % of
  Br-.
- **A channel opened unseen is often one that the whole scan leaves shut.** Of the 91
  nitrate files cut above the dimer, where the narrow scans start, 23 open such a
  carbonate or formate: Nm 6, Nc 5, Na 4, C2 7, F2 1. Nq and Lw open only what
  their whole scans show.
- **Uronium loses its ammonium.** Cut above the dimer, all 65 files close the
  channel that their whole scan shows.
- **80 source ions are claimed on the cuts alone**, all gone again at the whole
  scan's heights, against 662 that the whole scans claim above the same cuts. Lw has
  50 of them, Uw 9 and F2 9. Six sit on a peak that the run reads as an analyte.
  Both totals are per cut: an ion above two anchors of a file counts twice.
- **The lower limit never moves the mass correction.** Losing the anchors does: by
  up to 4.94 ppm in a window of 10 on Nm, and 2.48 ppm in a window of 3 on Nq.

**What the files that start above would have been asked.** The full-scan limit is
estimated from each set of the same reagent that holds the ion, as how much taller
its base peak is than the brightest peak above the start. *Under* counts the files
whose probe misses that limit:

| set, channel | files that open it | probe, % of base peak | full-scan limit, % | under | committed rows in those, assigned + candidate |
|---|---|---|---|---|---|
| Db, dibromide | 80 of 80 | 1.44 | 0.018 to 0.093 | 0 | 0 |
| D, dibromide | 6 of 6 | 1.45 | 0.018 to 0.093 | 0 | 0 |
| Db, formate | 1 of 80 | 0.0165 | 0.018 to 0.093 | 1 | 23 + 77 of 504 |
| Du, ammonium | 80 of 81 | 0.096 | 0.53 to 3.5 | 80 | none: its mode declares the channel |
| B, ammonium | 4 of 4 | 0.16 to 0.17 | 0.53 to 3.5 | 4 | 822 + 789 |
| Un, ammonium | 49 of 55 | 0.11 | 0.53 to 3.5 | 49 | 3,099 + 2,813 |

- **How good the estimate is.** Files of one set agree within a factor of 2.5
  from the 10th to the 90th percentile. Two sources of one reagent differ by 2 to
  7 times. On one instrument the narrow scan is up to 3 times brighter or fainter
  than the same part of the full one. For Db no full scan of its own source exists: E and F1
  are other instruments, both TOF. Every count above is the same at each
  estimate, so the spread changes none of them.
- **Db's one formate is at the noise:** its probe is 0.7 times the file's faint
  peaks. It misses the smaller estimate by 10 %.
- **The uronium probe is not ammonium.** It is the peak at m/z 138.099, 6.3 to
  6.9 ppm from urea's ammonium dimer on B and Un. The run reads it as another ion's
  13C line in 75 of Du's 80 files, all 4 of B's and 40 of Un's 49.
- **The channel is right all the same.** All 65 full uronium scans show ammonium,
  on the monomer's ion at m/z 78.066 and within 1.3 ppm.
- **Source ions:** 3 to 35 of Db's 243 claims and 48 to 55 of Un's 55 sit under a
  full scan's limit, as do up to 3 of D's 18.

**Channels opened unseen.** On the bench's card, none: Db's carbonate cannot be
seen in any file, and bromide leaves it off. Outside it, leaving out the channels
that a mode declares:

| set, channel | files | committed rows through it, assigned + candidate | of | full scans that show it |
|---|---|---|---|---|
| C, formate | 5 of 5 | 12 + 56 | 1,001 | C2 0 of 7, Lw 55 of 55 |
| Ln, carbonate | 55 of 55 | 1,593 + 4,570 | 39,240 | C2 7 of 7, Lw 55 of 55 |
| Ln, formate | 55 of 55 | 176 + 57 | 39,240 | C2 0 of 7, Lw 55 of 55 |
| P1, protonation | 7 of 7 | 38 + 56 | 409 | none could |
| P2, P4, P5, protonation | 18 of 18 | 201 + 396 | 1,829 | none could |
| P2 to P5, hydride loss | 24 of 24 | 147 + 408 | 3,570 | P1 7 of 7 |
| P2 to P5, methyl loss | 24 of 24 | 57 + 413 | 3,570 | P1 7 of 7 |

- **The same instrument answers for C and Ln.** C2 is C's and shows no formate. Lw
  is Ln's and shows both channels in every file.
- **No scan shows a probe of protonation** on a charge-transfer source, full or
  not, so nothing read here says whether that channel is right.

**A limit read off the noise would not settle it.** The command also reads every
file with a probe asked for 10 times its faint peaks, in place of a share of the base
peak. That is between the two groups above: Db's formate and the uronium 13C lines
stand 7.2 times above them or less, and the probes that full scans open on 22 times
or more.

- **It shuts the probes at the noise, and right channels with them.** Db's one
  formate goes. So does ammonium in all 53 narrow files of B and Un that open it,
  where the channel is right. Du's 80 lose their probe too, but its mode declares the
  channel.
- **It opens channels that today's limit keeps shut, in scans that hold the reagent
  ion:** F1's formate in 6 of 6 files and its dibromide in 2, F2's carbonate in 1, and
  Nc's formate in 1, which is on the bench's card. Nothing read here says whether
  these are right.
- **It does not part the channels that the cut alone opens.** C2's formate stays shut
  at 10 times. F1's probes stand as far above the noise as those of channels that full
  scans open.

No constant changes here. The choice is MAS-2001.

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
| The instrument class: R(200) at least 50,000 from the width model, or a TOF batch with a fitted axis; else `NA` (§1.2) | each run records R(200) of its file's width model and the class it gives in its measurement model record (`instrument_class`: `orbitrap`, `tof`, or none without a width model, with the file's type beside it); a run is assessed on its own only on an Orbitrap-class file. The batch's level stage records the batch's class at its samples' median R(200), and whether it is assessed: Orbitrap class, or TOF class with a fitted axis (`tof_facts`, `mascope_tools.composition.tof_test_set`); a batch none of whose samples' runs recorded a class yet reads `class_unrecorded`, not `no_width_model` | recorded: MAS-1709. The class reads the width alone, as the contract does: an Orbitrap file under 50,000 is TOF-class and not assessed |
| The TOF window: the axis's centre(m) ± 3 sigma(m), widened by the pair's position uncertainty over its files; `tof_off_window`; the span flags; a self-calibrated stretch's leave-one-out sigma (§1.3) | each TOF file's calibration is fitted on its collection's lines and applied to its m/z, so the batch's level stage records the residual axis, as the contract reads an applied one: pooled from the files' calibration records (`quality.points`), one row per calibrant ion kept in half of the fitted files, its centre their median residual, constant, its sigma their scaled MAD, at least 2 ppm and growing 0.03 ppm per Da past the span, the span from the lowest to the highest such ion, 3 ions at least. Each batch peak that reads a formula records its window at its pooled m/z (its members' median, as the calibrated window pools it), sigma widened by its members' position uncertainty about it, its mono ion's z in the unwidened window, `tof_off_window`, `tof_below_span` and `tof_above_span` (`provenance.tof_test_set`) | recorded: MAS-1709. Mascope fits no self-calibrated TOF axis, so the stretch is recorded as none and `tof_extrapolated` never holds; a file whose record predates the calibrant points gives no axis |
| TOF lines: only 34S, 37Cl and 81Br lines, at 0.03 of the anchor; a fact only from 37Cl or 81Br at 0.25; 0.15 FWHM (§1.3) | each TOF batch peak's record lists its ion's nominal lines from M+1 to M+6 with the shares the heavy and the halogen isotopes carry, whether each is testable or can be a fact by these rules, and its position tolerance at the batch's R(200). Whether a line is in band over the files is MAS-1699's; REQ's TOF halogen lines are MAS-1701's | recorded: MAS-1709 |
| TOF silicon: no Si without a siloxane-step chain of 3 *Assigned* Si readings; an Si reading off it at most 5a (§1.3) | each TOF batch peak reading Si records the siloxane-step chain of Assigned Si readings it sits on, whether it evidences the family, and `tof_silicon` where it does not; the pass records the batch's chains. "Assigned" is decision MAS-1710's 1C: a member committing the reading at evidence 0.75 or above (the evidence and plausibility its run stored, as the lowconf fact reads them) that no 5b setter names (the plausibility floor, `oxygen_lattice`, `carbon_free`, `oxygen_free_cluster`, the mass gate's z past 6, a CF2 ladder MAS-1708 records as refuted), each asked as `formula_shape.exempt` asks it, the z and the ladder of a list-named row too | recorded: MAS-1709 |
| TOF split: the HNO3 twins join the decompositions, an acid-cluster row is ion-only (§1.3) | each TOF batch peak's record reads its ion through the twin of each base channel in the batch's grid (`[M+HNO3+NO3]-` beside `[M+NO3]-`, `[M+HNO3+Br]-` beside `[M+Br]-`), judged in its members' split space, and marks a reading through an acid-cluster channel (`acid_cluster`) | recorded: MAS-1709. MAS-1634 reads the twins into the split, and keeps a TOF's X + reagent isobar over any rule but a valence test |
| The reagent carried over: NO3- in 90 % of a bromide TOF batch's spectra and 3 nitrate clusters put `[M+NO3]-` among the competitors' channels (§1.3) | the pass of a bromide TOF batch records the probe (`carryover`): the share of its samples holding a peak at NO3- inside the axis's window, the nitrate clusters of the reference's nitrate core held by half of them, and `carried` | recorded: MAS-1709; the batch's samples stand for its spectra |
| The TOF positive facts: the route fact and the same air (§1.3) | `provenance.route_fact` per batch peak, read on every instrument (step 4 below); no batch reads another | the route fact recorded: MAS-1704; the same air missing: MAS-944 |
| The context window disclosed where it alone keeps readings out (`window_outside`, §1.3) | none | not an input: a tag on a TOF pair at 4b or above, computed after its level; the readings it names are never competitors and never tested (`source.window_disclosure`). The windows themselves are the level space's (step 1, MAS-1698) |
| The reagent halogen, from the declared analyte channels (§3.4) | the run's `resolved_profile` | derivable |
| The run's inputs (§3.3): the reagent profile, the context and its flags, the polarity, the active lists and how each was activated, the width model, each file's height gate and calibration, the time series, the merged ledger, the protected neutrals, the batch checks, `amine_r_min` | `resolved_profile` (profile, context, `ratio_windows`, `context_priors`), the mode, every active `reference_source` row, matched on every run, `LineGate` per sample, `measurement_model`, the batch's track and peaks, `batch_checks` | derivable; the amine gate's inputs are recorded (MAS-1703, step 2), with `amine_r_min` and the gate's other thresholds the constants of `mascope_tools.composition.amine_gate`; the calibration is recorded (MAS-1697); every list is always on, so the activation record is the run's list set |

### Step 0, sort out (§3.2, §4)

| input | Mascope today | status |
|---|---|---|
| The reagent bucket: a neutral made only of the reagent's own molecules, on a reagent adduct | reagent rows commit no formula: a fixed, cited library of the reagent's ions (`reagents.REAGENT_CLUSTERS`), role `reagent` | differs: a committed row whose neutral is reagent molecules only, outside that library, is levelled today; derivable from its formula and mechanism |
| `iso_veto`, rules C, REQ and HIGH: the carbon count from 13C, a required line absent, a line too high, along the stamped series | "Read batch checks" records each committed monoisotopic batch peak's `carbon_count` (rule C, Orbitrap: the counts by area and by height with their se, the batch's bias, the verdict at the veto bar; the bias from the batch's testable readings of a neutral free of F, S, Si, Cl, P, I and Br, a halide adduct's included, those at the scan's edge left out), `required_line` (REQ: 81Br and 37Cl at 0.25 of the parent or more, 34S, 29Si and 30Si where the ion has no halogen; on a TOF the halogen lines alone, a sample whose unseen line has a taller neighbour within one FWHM, or lines within half a FWHM summing to 0.6 of it, blended and untested, testable over 10 tested samples and as many as the blended) and `line_too_high` (HIGH), and lists the vetoing ones under `iso_veto` (`batch_vetoes`, in the batch checks record under `vetoes`, which the served record leaves out). The batch's samples stand for the series' spectra; a line is detectable at the run's `detect_snr`, the reference's 3x the height gate; REQ reads the one-heavy-atom lines, not a Br2 ion's M+4 | recorded: MAS-1701 |
| `iso_veto`, SAT: the line is another merged ion's isotopologue at its ratio | step 4.2f strips such a batch peak (`merged_isotopologue_of`, median 0.4 to 1.4 over 3 spectra); `iso_veto` names it `SAT`, with the reading it displaced (`batch_vetoes.handed_vetoes`), served while the strip stands (`batch_vetoes.standing_vetoes`) | recorded under the contract's name; 4.2f's own bar: MAS-1701 |
| `iso_veto`, WD: a withdrawn reading that is another trace's isotope line | a batch peak stamped as another's 37Cl or 81Br line whose own ion holds no such halogen (`batch_vetoes.stamped_as`, which `batch_level` reads at 5b); `iso_veto` names it `WD` with the stamping run, served while that stamp stands | recorded under the contract's name, 37Cl and 81Br lines only: MAS-1701 |
| `label_veto` (rule K): a 14N line in excess, a 14N line without its 15N partner, the 13C shadow, a 15N reading without its 14N twin; the alien set | each 14N nitrate reading of a labelled batch records `label_line`: `excess` (its median 14N/15N over the batch's cluster ratio above 2; the cluster ratio per sample is the median 14N/15N of the CHO neutrals committed on `[M+^NO3]-`, the pair under test and any shadow left out, each reference holding both lines in 3 samples or more where the reference asks 100 spectra, and its impurity twin detectable in as many where the reference asks a 15N line of 1000 counts), `absent` (its partner in at most 0.2 of 10 samples or more), `shadow` (Orbitrap, 50 samples or more) and `alien`; a labelled reading whose twin 4.2g read `absent` records `no_twin`; both listed under `label_veto`. The excess reads over 3 samples holding both, the reference's cluster statistics over 50 spectra | recorded: MAS-1701 |
| The committed reading contradicted by its own lines, tests (a), (b), (c) (§5.3) | an absent line in one sample (`tier_reasons.REASON_ABSENT_LINE`), 5b today, as before. Beside it, tests (a), (b) and (c) of the committed reading and `contradicted`, over its one sample on each row (`peak_facts.isotope_lines.source`) and over a batch peak's samples in its level record (`pair_facts.isotope_lines`): step 1's rows | recorded: MAS-1699 |
| A `below_assignability` setter of implausible chemistry; a below flag no setter explains | the plausibility floor (`formula_shape.PLAUSIBILITY_FLOOR`), 5b today; the shape rules cap the tier at candidate (`odd_electron`, `oxygen_free_cluster`, `polyhalide_cluster`, `oxygen_lattice`, `carbon_free`, `nox_skeleton`); `below_assignability` comes from the evidence band and the mass gate past z 6 | decision: MAS-1710 |
| Nothing enumerable: no ion composition, or a neutral outside the enumerable space | a formula that does not parse; a committed neutral no widening of the level space admits records `widened.admitted: false` in its competitors (`level_competitors.space_of_row`), one that fails a count test (a half-integer DBE, Senior's cap, the oxygen cap), that no list names and whose ion no other channel reads a plausible neutral off | recorded: MAS-1698 |
| The lowconf ceiling: engine confidence Low or Suspect in every file | MAS-1710 (2A) reads the evidence in its place: a pair under 0.80 in every sample, and the samples at or above it that lift it (`fluorine_facts.lowconf_fact`), pooled per batch peak on its level record (`pair_facts.lowconf`). 0.80 is the score at which peaky's grade turns from Low to Good (`PassConfig.tau_good`), stated once (`fluorine_facts.LOWCONF_EVIDENCE`): the level's own bar, no band of the tier's (MAS-1937; it was 0.45 before). The level reads each sample's evidence against it, never a stored verdict | recorded: MAS-1708; the bar: MAS-1634 |
| The fluorine ceiling: unconfirmed fluorine, its CF2 ladder, `f_ladder_lift`; a refuted ladder is a setter | each fluorine row's `peak_facts.fluorine` (the count, the 34S, 37Cl or 81Br line of its own that confirms it, `unconfirmed` at F 4 or more without one) and `peak_facts.cf2_ladder` (the members at ±1 to ±3 CF2 and which are committed, what refutes it: its 13C line, gated on an Orbitrap at a predicted S/N of 10, or the 14N twin of its 15N alias; an untested alias; `lifts` and `full`), recorded after the tiering pass (`fluorine_facts`); pooled per batch peak (`pair_facts.fluorine`, with `f_ladder_lift`). The level and the setters read both through one rule (`fluorine_facts.read_fluorine`), as peaky's `cleanup.demote_unconfirmed_fluorine` and its tiers do: a count is refused where it is unconfirmed and the neutral is no perfluorocarboxylic acid CnHF(2n-1)O2; only a refused count's refuted ladder is a setter; a ladder that lifts and is not full is the ceiling for a refused count, and for a neutral of 1 to 3 fluorines and two hydrogens or more that has no isotope line of its own. On a TOF only a 13C line that reads too few carbons refutes, as no M+1 model is fitted | recorded: MAS-1708 |
| `ion_only`: an ion-only channel, an acid cluster, a record-made row (§3.2, §8) | the mechanism's notation (an electron transfer adds no reagent unit, `identification_level.reagent_unit`); rows no stage elected (`hand_level`, `known_species.listed_species_row`) | derivable; the acid cluster recorded (MAS-1709) |
| `lead`, `tied`, O ≥ 11 on a mass-saturated window; `label_untie`, `upair`, `lead_lift` | none | not an input: tags, or facts no step of the scale reads. A lead a list rescued withholds 3c (step 3), and no list rescues one in the final run |

### Step 1, the ion (§5)

| input | Mascope today | status |
|---|---|---|
| The calibration core (§5.1, `tiers.core_point`): M0 rows of engine confidence High or Good, pure organic (no F, Cl, Br, Si or S, at most one N), isotope-backed, at most 15 ppm off; a file calibrates on 20 of them (`CAL_MIN_N`), the median and the scaled MAD of the errors within 2 ppm of it, sigma at least 0.15 ppm | two fits, and a run scores and caps at one (`measurement_model`). v1, after Stage A's match: the target library's matched lines (`mass_accuracy.mass_accuracy_anchors`). v2, the mass gate's refit (`mass_gate.fit_run_mass_accuracy`): the committed M0 rows an isotopologue tracks (`corroboration_of`), with the source's own monoisotopic lines. Each fits on 8 anchors (`MASS_ACCURACY_MIN_ANCHORS`), the median and the scaled MAD of every error, sigma at least 0.05 ppm; neither reads a tier. The run takes v2 where v1 was not measured, or where v2 moves the centre or the width by more than 0.25 of v1's width (`measurement_model.refit_adopts`), and records the model it judged at. Beside them, the level's own core (MAS-1697, `calibrated_window.py`): v2's anchors, the committed M0 rows an isotopologue tracks and the source's monoisotopic lines under the calibrant cap, at the contract's minimum of 20, the median and the scaled MAD of the errors within 2 ppm of their median, sigma at least 0.15 ppm; recorded in the run's `measurement_model` record under `calibrated_window` (the anchors, whether the sample calibrated alone, mu and sigma), and on each anchoring row | recorded (MAS-1697), on the core decision MAS-1710 names (4A): v2's anchors stand for peaky's High or Good core, so it keeps halogen, Si and S readings, more than one N and the source's lines, and has no 15 ppm guard |
| The calibrated window: each file's mu ± 3 sigma; the run window read off the files that calibrated alone; an uncalibrated file of a batch takes its own centre and the run sigma (§5.1) | `measurement_model` per sample, at the fit the run adopted: `mu_ppm`, `sigma_ppm`, and `width_ppm`, sigma in quadrature with `PRED_SIGMA_PPM` 0.5; v2's centre may follow a mass trend fitted over every committed M0 row (`mass_accuracy.fit_mass_trend`), where the contract's window is constant per file. The level's window is recorded apart from it (`calibrated_window.py`): a sample that calibrated alone, mu ± 3 sigma, constant, sigma not widened; each committed row's z in it and whether it sits inside (`provenance.calibrated_window`). The batch's level stage reads every sample's record (`batch_window.py`) and states the windows per ionization mode, over that mode's samples alone, since an analysis batch holds both polarities and its batch peaks are kept per mode (`calibrated_window.batch_windows_by_mode`): it records each mode's run window, the median of the windows of the samples that calibrated alone (of the lent ones where none did), and each short sample's window: its own anchors' median, else the run centre, and the run sigma, where the pool fell short. Each batch peak that reads a formula records its pooled m/z's (its members' median) position in its own mode's run window, and each member's in its sample's window (`provenance.calibrated_window`); the pass's record keeps one window set per mode, each with its mode's id, as it keeps the level spaces, and its step message names each mode's run window | recorded (MAS-1697), per mode (MAS-1736); nothing reads it before MAS-1634; on a TOF the window is the axis's (MAS-1709, the run and the source) |
| The batch-pooled core (§5.1; peaky's MERGE.md §3 step 1a; `calpool`): a file short of 20 core rows is lent a window when the batch pools at least 15 distinct carbon-bearing ions, each isotope-backed in at least 2 files, over at least 0.25 of the committed m/z range; on an Orbitrap only. The lent window is centred on the median of the file's own *Assigned* M0 rows (at least 15), else on the batch's centre; its sigma is the run sigma, else the pooled sigma. A source has no window, and no level, only when the pool falls short too | the batch's level stage pools each ionization mode's samples' carbon-bearing committed anchors apart from the other mode's, the source's lines left out, on an Orbitrap batch only (`calibrated_window.pool_core`): one row per ion, the tallest, an ion only where it anchors in at least 2 samples; it calibrates on 15 ions over 0.25 of the committed m/z range. A short sample is lent its own mode's run sigma, else that mode's pooled sigma, about the median of its own anchors where it has 15, else its mode's centre; a mode with no sample alone and a pool short too has no window, whatever the other mode has. The pass records the pool's ions, the samples behind each, its span, whether it calibrates and why not, each lent window with where its width and centre come from, and `no_window` where no sample calibrated alone and the pool fell short | recorded (MAS-1697), on decision MAS-1710's 4A: the sample's anchors stand for its *Assigned* M0 rows; peaky's reagent-identity and reagent-mass exclusions are the source's lines, which the reagent pre-pass claims |
| A calibration file lent across runs (`--tier-calibration`, MERGE.md §3 step 1b) | none | not an input at the defaults: a run names the file by hand |
| **The calibrated window against the `mass` exclusion** (MAS-1681) | `mass` puts a rival out when its fit is under the winner's by the tie margin (`rival_set.ties_by_fit`, `arbitration.tie_gap`: 10 %, floor 0.005). The mass gate writes the winner's z against `width_ppm` (`provenance.mass_z`) and caps the tier past 3 (`mass_gate.OFF_CALIBRATION_Z`); no level reads it | differs: in peaky every ion of the space inside mu ± 3 sigma of the measured mass is a competitor, whatever its fit, so a decoy shifted off the true ion keeps that ion as a competitor until a line or a series excludes it. The window (MAS-1697) and every ion of the level space in it (MAS-1698, `peak_facts.competitors`, no fit read) are recorded beside the `mass` exclusion, which stays the disposition's |
| The edge carry of a batch lock model (§5.1.1) | no lock model; `recalibration.py` refits the confidence curve | not an input: the contract's "a batch without a mass axis" |
| The level space: the context profile with its H/C, O/C, N/C and DBE/C windows (a reading outside them is no competitor: `levels/space.py`, the context filter; a committed neutral the space drops is levelled in the space widened to admit its class, `Space.relaxed`, its caps and windows raised to include it and a context-filter failure of its own kind admitted, `accept_kinds`, so same-kind rivals count), the contaminant families 2 files hold real evidence for (an *Assigned* row, or the file's own diagnostic line; `fluorinated` a CF2 chain of 3), no cross-family mixtures, the curated formulas, the shadow space, an unconfirmed heteroatom, the context's flags (§5.2) | the profile's `element_ranges` narrowed by the context (`profiles.resolve_element_ranges`); the context's windows weigh a reading (`heuristic_filter.context_window_plausibility`) and keep none out unless a context sets `context_windows_gate`, which no shipped one does (MAS-979), so every rival the run scored counts, whether the committed reading is inside the windows or not; Si, P, F, Cl, Br and I only through a list or the halogen-twin re-search (`halogen_twins.py`); the NOx skeleton is a tier cap (`nox_skeleton`). Beside them, the level space (MAS-1698, `mascope_tools.composition.level_space`, recorded by `level_competitors`): the run's resolved grid with the context's windows as a filter, on the NOx skeleton where the run reads one; a family per heteroatom the grid can lack (S, Si, F, Cl, Br, each named by the contract's family that brings it), opened in a sample by every committed reading that carries it, whatever its route, since Mascope has no contaminant pass; real evidence as decision MAS-1710's 1C reads *Assigned* (evidence at or above 0.75 and no 5b setter: the plausibility floor, `oxygen_lattice`, `carbon_free`, `oxygen_free_cluster`, the mass gate past z 6, a CF2 ladder its own lines refute, MAS-1708's `peak_facts.cf2_ladder`), or the sample's own committed 34S, 29Si / 30Si, 37Cl or 81Br line of an element its channel adds none of, or for fluorine a CF2 chain of 3 such neutrals; 2 samples of a batch's ionization mode, each mode's batch peaks levelled in their own mode's space (an analysis batch holds both polarities; a sample alone, its own); a bromide reagent's bromine always open; on a positive run chlorine and bromine open no space (the contract's families of them there are isotope-gated); the shadow; the curated formulas (the run's lists) by mass, passing every profile and the windows; `Space.relaxed` as `LevelSpace.widened`, levelled in the shadow first where it admits the reading; an unconfirmed heteroatom as `unconfirmed` | recorded: MAS-1698. Differs: Mascope's contexts declare no family, so a family the contract's context keeps without evidence (siloxanes on a uronium run) needs evidence here unless the grid holds its element; the TOF rules (silicon on its siloxane chain, the halogen lines alone diagnostic, the small-acid band) are MAS-1709's |
| The competitors: every ion of the space inside the window, at the pooled m/z and each file's; the engine's alternatives; isotope-line competitors; the alias rule (§5.2) | the ions the run scored on the peak (`rival_set.RIVAL_SET`, 10 named); a list row's `grid_rivals`; a search winner's only with `stage_b_confidence` (`MEASURED_SHORTLIST`, off by MAS-1681); the nearest `ISOTOPE_CANDIDATE_LIMIT` (64) ions inside `INSTRUMENT_MZ_PRECISION_PPM`; a rival read as another ion's line (`monoisotopic: False`). Beside them, each committed monoisotopic row of a sample that calibrated alone records `peak_facts.competitors` (MAS-1698): every ion of its space whose error at the row's m/z lies in mu ± 3 sigma, over the profile's channels and its own, enumerated with no fit (the finder's grid over each profile of the space alone, band by band, and the curated formulas by mass), each with its sources (`window`, `curated`, `alternative`: a tied rival always, an untied one inside the window, `isotope_line`: another committed reading's found line predicted at half the peak's height or more, or a rival read as another ion's line); one entry per ion, the committed ion's other readings left out; `not_counted` (only the shadow proposes it), `kept_out` (only the windows, with the windows it fails), the space the row was levelled in. A batch peak records the same in its window record (`batch_window`): its ionization mode's space (`level_competitors.batch_level_spaces`; an analysis batch holds both polarities, and its batch peaks are per mode), its families voted over every sample of that mode (one that recorded none among them, so only a mode of one sample is a one-file source; a fold keeps its record with its model), with every curated formula those samples' runs read, probed over that mode's profile channels and the peak's own at its pooled m/z in the run window and at each member's in that member's window, with its members' alternatives, curated ions and isotope lines | recorded: MAS-1698 |
| Rule 2 (`hc0_step1`, off by default, on in the final run) and the run's HC0 table (§5.2, §7.0) | no HC0 table | not an input: the final run requires the table, but an in-run table opens no row, since its gate passes on no run of this release; openings come only from a relevel handed a stamped table |
| The isotope line model: testable at 3x the height gate (5x for 15N, 18O and composites) and, for a contradiction, S/N 10; in band at 0.5 to 2x, with the run's efficiency per element; the scan's edge; artifacts; the labelled reagent's 14N line (§5.3) | `line_reading.LineGate` per sample: a line is asked at the file's `detect_snr`; found at any height in the match window, up to 1.4x (`LINE_HEIGHT_AT_MOST`) in the wider one; untestable on an artifact, past the range, under a taller neighbour, or on another neutral's line. The tier reads that record, as before. Beside it, each committed row of the level stage records `peak_facts.isotope_lines` (MAS-1699, `isotope_line_facts` over `mascope_tools.composition.line_tests`): the sample's height gate (the 1st percentile of its peaks' heights, the contract's gate at its default multiple), the row's height and S/N, and per line of its envelope as the file resolves it, predicted to the contract's depth (1e-5 of the reading's own line), that is predicted at half the gate or more (the labelled reagent's 14N line at any height) and testable there at the gate or found: the substitutions and elements, the share, what the file holds (`free`, `occupied` by another reading's own line, a reagent's or another reading's isotope line, `shadowed` by artifacts alone or by a peak at half the line's height within 1.5 widths, 1 for a 37Cl line, `absent`, `offscan` within 0.5 Da of the scan's edge), seen / predicted, testable or why not, the outcome and in band at 0.5 to 2x under the run's efficiency; the peak at its 13C slot and, on a labelled-nitrate run, its 15N twin's place; and the same reading of each competitor the row's record lists, the shadow's included. The run's efficiency per element (the median seen / predicted of the committed rows' single-element lines free in half the files they are testable in, a file off the scan, occupied or shadowed left out, from 3 rows, clipped to [0.25, 1]) is in its level space record; a batch's, per ionization mode, in its level stage's outcome | recorded: MAS-1699. Differs: the position window is the run's match window about the line where the row's own peak places it, as the contract places it, not the contract's height-dependent window; a merged line is read at its centroid against its merged share at both band edges (no main-component share); the reach to a line displaced toward a taller neighbour and the ringing zone are not read; the scan's edge is the sample's recorded range, else its first and last peaks; on a TOF a merged line's main member stands for the share 34S, 37Cl or 81Br carry, which MAS-1709's record of a TOF batch peak's lines reads itself, and the position window is the match window, not 0.15 FWHM; no reading is refuted while the files are read |
| Tests (a), (b), (c) and (k) over at least 3 testable files (§5.3) | (a) per sample, an absent line only, as before. Beside it (MAS-1699): per committed row over its one sample (`nmin` 1) and per batch peak over its samples, one member a sample, its brightest (`nmin` 3, 1 where the mode's batch peaks' members span one sample, a sample whose run recorded no lines among them), with the testable files counted: (a) per line; (b) both ways between the reading and each competitor of the row's record or the batch peak's window record (MAS-1698), the shadow's readings included, a reading its own (a) or (c) refutes vouching for nothing; (c) against rule C's count where "Read batch checks" read one by area over 8 spectra (MAS-1701), else the files' own 13C slots read by height and divided by rule C's bias by height, a file that gives no S/N kept; none on a TOF, of an ion-only pair, at the scan's edge, or of a 14N nitrate cluster on a labelled run where rule C read no count of it (the row's `c13_exempt`, the count's `why`); (k) of a competitor every reading of which is a 14N nitrate cluster, at the file's twin ratio; each competitor's outcome and `excluded`, the reading's `contradicted` | recorded: MAS-1699. Differs: a batch competitor is tested on its own lines in the samples whose row listed it, and a row lists 25 of each kind; a single file's carbon count has no se; (b) does not set aside an in-band line whose place, pooled over the files, lies nearer another committed, unrefuted reading's own line than the prediction (`lines._line_is_neighbour`): in one sample such a peak mostly reads `occupied`, but over a batch a peak that is another reading's own line in some samples and no reading's in others counts as in band; the committed reading's own label refutations are rule K's (MAS-1701); an isotope-line competitor's own height test is derivable from its `predicted_share_of_peak` (MAS-1698) |
| Matched elements: a line in band in half of at least 3 testable files, of an element the neutral carries (§5.3, §8) | a committed line that tracks its owner (`tier_reasons.follows_its_owner`) excludes a rival lacking its element, on the ion's counts, the adduct's atoms included, as before. Beside it, `matched` in the tests' record (MAS-1699): the elements of the lines in band in half of their files testable at the gate, a 13C-only line's miss on an Orbitrap counted only at S/N 10, split into the neutral's and the adduct's (an element the neutral does not carry), with the lines that gave them | recorded: MAS-1699; C as the vote reads it, which the 13C gate and the series line test replace on an Orbitrap, both recorded beside it (MAS-1700) |
| The series line test (M10): lines read along the batch's series at predicted S/N 10, judged by the run's band per label and S/N bin; the 13C carbon range (§5.3.1) | step 4.2c's stamps (15N, 18O, 34S, 29Si, 30Si, 37Cl, 81Br: within `HOLD_WIDTHS` 2 of the sample's 13C band, 80 % of at least 3 samples), as before; 13C is not stamped. Beside them (MAS-1700, `series_line_facts`): on an Orbitrap, per batch peak that reads a formula, its files are every member of it, whatever the member's run committed; per line in scope (13C, 13C2, 34S, 37Cl, 81Br, 29Si, 30Si, 18O, 15N and their composites, not the labelled reagent's 14N line), the files at predicted S/N 10 pooled, R and `R_main`, the highest predicted S/N, the band that judged it and in band or not; the elements and lines in band, C from the 13C line alone, split into the neutral's and the adduct's; for the 13C line in band, the carbon range and whether it is exactly the formula's count (`pair_facts.series_lines`). Per ionization mode, the bands per line and S/N bin over the readings no batch veto refutes, each with its points, and the band a bin short of 15 points falls back to (`series_lines` in the level stage's outcome). The window is the sample's match window about the line's merged centroid, as MAS-1699 reads a line; a sample whose run recorded none reads at the median of the others'. A batch peak none of whose members' peaks gives an S/N reads none (`why: no_snr`), leaving C to the 13C gate | recorded: MAS-1700 |
| The series exclusion: an anchored CH2 or CF2 chain on the same adduct excludes a competitor whose shifted ion is committed at no anchor (§5.4) | the level stage records each batch peak's chains in its window record, under `series_chains` (`series_facts`, the rule in `mascope_tools.composition.series_chain`, beside `competitors`): per ionization mode, over the batch peaks that read a formula, its CH2 and CF2 chains on its own channel, each member with its k, its batch peak, "two routes" off its standing route fact (MAS-1704) and whether its pooled m/z sits k units away within 3 sigma of the run window times sqrt(2); an anchor is such a member at its spacing, a chain of 2 anchored; the best unit (anchors, then members seen through two routes, then length, then CH2); and, where a chain is anchored, the series test of each listed competitor: excluded or not under the best unit's anchors and their k, each k of an anchored chain at which its shift is a committed ion, an isotope line untested. The step's outcome counts them under `series_chains`. `provenance.series` stays as it was | recorded: MAS-1705. The anchors are every member the internal pass could read as one: which members it does (a member at 5a anchors nothing there), the rejected pairs a chain runs over, and the fixed point with the ladder are MAS-1634's, read again from the members and the k recorded. A scratch comparison against peaky's `homologue_facts` and `series_exclusions` on 1,500 random batches agreed on every chain, anchor, best unit and exclusion |
| Another source's partner (`--corroborate`): a route another Orbitrap run reads anchors the series exclusion, and is a tag otherwise (§10.3) | none: no run names a partner, so no chain member is anchored by one (`series_chain.ANCHOR_TWO_ROUTES` is the one kind) | not an input at the defaults: a run names its partners by hand. A ladder anchors no member: it is what an anchored chain makes of its pair (peaky's `routes.py`) |

### Step 2, the split (§6)

| input | Mascope today | status |
|---|---|---|
| The grid, minus the locked side channels: formate, acetate, CO3-, O2-, O3-, NH4+ but a uronium run's own, Na+, chloride (§6.1) | each committed monoisotopic row records the decompositions of its ion (`peak_facts.split`, `split_facts.record_splits`, `mascope_tools.composition.decompositions`) over the grid: the profile's own channels as peaky lists them (`decompositions.PROFILE_CHANNELS`: `[M-H]-` or `[M+H]+` beside the reagent's cluster, whether or not the run committed through it; not Mascope's `detection` fingerprint), every channel the run committed through, `[M+NH4]+` beside `[M+H]+` and the row's own, less the ion-only channels and the locked ones, whose plausible readings are listed apart under `locked`, each named. A batch peak records its consensus ion's over the channels its members' runs read in, pooled, in its level record (`split_facts`). The engine's own channels are unchanged: the profile's `secondary_adducts` and `reagents.SECONDARY_CHANNELS`, nothing locked | recorded: MAS-1702. NH4+ is unlocked on a uronium run as the contract says, where peaky's code unlocks it on any positive run. Iodide's `[M-H+I2]-` is not in the grid: Mascope's notation cannot write a channel that adds and removes a proton |
| A plausible decomposition: counts, DBE under Senior's rule and the O cap, inside the element space, no labelled atom (§6.2) | each reading records `plausible` and the first test it fails (`fails`: `negative_count`, `empty`, `labelled_atom`, `dbe_negative`, `odd_electron`, `senior_cap`, `oxygen_cap`, `element_space`); the element space is the run's resolved grid. The finder's `same_ion` alternatives and `identification_level.held_units` are as they were | recorded: MAS-1702; the level space itself is MAS-1698's, and MAS-1634 asks the elements and the windows again in it |
| The context window and the reagent-isobar rule (`window_isobar`, `window_only`, §6.3) | a plausible reading outside the context's windows records the ones it is outside (`outside`) and, other than the committed reading, `window: window_isobar` with its reagent molecule (HNO3, H^NO3, HBr, urea) or `window: window_only`. The engine's windows still only weigh | recorded: MAS-1702. The TOF acid twins (§1.3) are recorded by MAS-1709. MAS-1634 reads a committed neutral outside the windows as not plausible: its split is open |
| The 15N label's pin: no `label_veto`, not alien, a neutral that carries no label itself (§6.4) | a row's split record holds `label`: whether its channel, its ion and its neutral carry the labelled atom; the veto and the alien set are the batch peak's (MAS-1701). The engine pins 4a on a labelled channel or ion as before (`cross_channel.carries_label`), and the batch on a twin read `present` (`batch_level`) | recorded: MAS-1701, MAS-1702; MAS-1634 joins the row's label to its batch peak's vetoes |
| The PAm N-free rule (§6.4) | no propylamine profile | not an input |
| The amine gate and the NH4 admissibility rule (§6.5) | on a uronium run each committed monoisotopic row records, for every `[M+NH4]+` reading of its split (the plausible ones, those only the grid's elements refuse and the committed one), what the two rules read (`peak_facts.amine`, `amine_facts.record_amine_facts`, `mascope_tools.composition.amine_gate`): Si in Y; its C and O and its class (`weak`: at most 1 O or at most 4 C; else `multifunctional`); the amine Y + NH3 and the valence test it fails, if any; who protects Y (`protected`: a target library's row, a reference list that names it, a person's row, each with its channel); Y's uronium parents, `[M+H]+` and the urea cluster, each ion with its m/z, whether it is in the scan and the readings the run commits it under (`present_as`); and beside a committed `[M+H]+` whether Y is `admissible`. A run is one sample: it records no trace. A batch peak records the same over every sample's monoisotopic rows and the batch ledger, in its level record (`amine_facts`), and each reading's `tracking`: its own trace against each parent's (the batch peak within 8 ppm of the parent's ion), in two-hour bins of acquisition time, r of the log heights from 12 shared bins, the count, and whether the parent is shaped (cv at least 0.30). The engine itself is unchanged: the uronium `[M+NH4]+` channel opens on the reagent's probes and needs no partner, the same-ion election takes it, then `ambiguous_nitrogen` | recorded: MAS-1703. Peaky protects by its pass's methods (a list rescue, `known:`, `certified:`); Mascope names its own kinds, and the level counts a person's row and a listed neutral the grid refuses (MAS-1634). The rule's verdicts (kept, re-read, dropped) are the level's |
| Only one decomposition, k decompositions, the neutral not plausible (§6.4) | the readings of `peak_facts.split`, the committed one marked, and `ion_only` on an ion-only channel; the tier still reads `cross_channel` (`ambiguous_nitrogen` / `ambiguous_adduct`, or `same_ion_settled` by a second channel, by the stronger partner or by a radical reading), and today's level `held_units` | derivable: MAS-1634 counts the readings plausible in the level's space; the contract pins by neither a second channel nor brightness |
| The urea-cluster partner rule (`cluster_partner`, §7.0; off by default, on in the hand-over's final run): a urea cluster whose split is open only against its covalent X + urea reading Y is pinned as the cluster, where (a) its `[M+H]+` partner reads 4b or better without this pair, (b) the two co-vary beyond the common trend at r 0.9 or more over 30 spectra or more, (c) the cluster passes its own tests, (d) no third decomposition is left, and (e) Y has no evidence of its own: no committed Y `[M+H]+`, and no committed row of Y on another adduct that co-varies with the cluster at (b)'s r, bar and spectra | no such rule. The route record keeps each positive Orbitrap pair's r beyond the common trend and its spectra, an N neutral's included (`route_facts`), but only for two routes of one neutral (`route_fact.read_partition` pairs a reading with its own formula's other route): no r between the cluster and a row of Y | derivable: MAS-1634 reads the partner's level without the pair (a), the route record (b, MAS-1704), the cluster's tests (c, MAS-1699, MAS-1701), the decompositions (d, MAS-1702, MAS-1703) and the committed rows of Y (e). For (e)'s r it computes the r of the cluster and each committed row of Y on another adduct itself, at (b)'s bar and spectra, from the traces the route record reads (`route_facts.partition_traces`) with the route record's own r (`route_fact.common_trend_residuals`, `route_r`). No record keeps that r |

### Step 3, names, structures and MS2 (§7)

| input | Mascope today | status |
|---|---|---|
| The name universe: the compounds per neutral formula by structure key across declared sources, each with a role (lift, count, record, names) and a licence; R2; a showable name from a lifting source; evaluable where every source covers the formula; the version and the roles on the run (§7.0, §2.1.2) | `provenance.peak_facts.name_universe` on each committed monoisotopic row (`name_universe`, `mascope_reference.universe`): `n`, `n_counted`, `r2_from`, `lift`, `name`, `name_from`, `compounds` (key, name, sources; 40 listed, `compounds_total` all), `lists`, `coverage_gap`, `evaluable` or `not_evaluated`, and the sentence; the run's `name_universe`: the rules' version, the roles' sha256, the reference data's version and each source's, `complete`, `absent`. The roles are `mascope_reference/universe_roles.toml`, decision MAS-1711's, with each source's licence and where it was read. The 32 sources only peaky carries are required. 31 load universe-only (MAS-1714: the 28 CompTox lists `comptox-<list>` and CPDat by DTXSID, resolved against the DSSTox export; peaky's registry from a bundle's members table, each entry with its scope; Kang 2024 from peaky's snapshot): a load's row has the kind `universe`, and nothing but the universe reads it. MCM v3.3.1 has no adapter until Decision MAS-1731 settles its terms, so until then no formula is evaluated | recorded (MAS-1706); sources loadable (MAS-1714) |
| **The 25-name cap** (MAS-1267) | `DEFAULT_MAX_IDENTITIES` fills in `query._STABLE_ORDER` (formula, source name, native id), so a structure database whose name sorts first can push a curated list's name out of `reference_identities`; the universe counts every record, apart from those 25 | recorded (MAS-1706): the count is uncapped |
| The rescue guard: a lead a list rescued (`reflist_dim`) takes no 3c (§7.3) | a list hit kept against stronger search rivals (`list_election.LIST_PRIOR_WEIGHT`, `grid_rivals.held_against`); a batch's listed species (`batch_known_species`) | not an input in the final run: its list roles are preset `off` with `rescue` false, in the batch's settings and the pool's alike, so no list rescues a lead and the guard withholds no 3c. Mascope's prior keeps a list's reading; it does not rescue a dim one |
| `series_name_hold` (on): a member of a CH2 series of 4 takes no 3c (§7.0) | `series_chains.ch2_size` on each batch peak's window record: its contiguous CH2 chain on its own channel, itself included, anchored or not (step 1) | recorded: MAS-1705; MAS-1634 drops the rejected pairs from the chain and holds the name at `series_chain.NAME_HOLD_MIN_MEMBERS` (4) |
| Citable, versioned lists, and the mode and ion-form flag (§7.1, §7.3) | `reference_source.version` and `citations` (a DOI or an ISBN on every shipped list), not copied onto the identity | derivable; the flag is a tag |
| 2c: one structure by enumeration (§7.2) | each committed monoisotopic row's `peak_facts.formula_structures`: the count under the contract's rules (`mascope_tools.composition.formula_structures`, `ENUM_RULES` 1), with no count and the reason past 6 non-terminal atoms, 50 structures, or an element or a label the rules do not cover. No level reads a cited list's one-structure mark any more | recorded (MAS-1707) |
| MS2: the arbitration's winner, the reagent's release, a class loss above its mass decoys (§7.4) | `mascope_tools/composition/ms2`: sub-formula readings per parent, no arbitration, no release test, no decoys, nothing on the rows | missing: MAS-942 with MAS-391; it blocks nothing, since a source without MS2 facts levels on MS1 alone |
| Reviews: a review lifts or lowers the reported level, on the level map's evidence sets (§7.5, §1.0.1) | claims: level 1 by a person (`claims.REVIEW_LEVEL`), on evidence categories, no citations | differs: MAS-1634, task 4 |

### Step 4, the positive facts (§8)

| input | Mascope today | status |
|---|---|---|
| An own in-band isotope line of an element the neutral carries | see matched elements, step 1 | recorded: MAS-1699 |
| On an Orbitrap batch, the series line test's facts; on one file, the 13C gate | the series line test: step 1. The 13C gate per sample (MAS-1700): each committed row's 13C line, predicted at S/N 10, in the run's own 13C band (median ± 5 robust sd from 15 points, the 0.5 to 99.5 % range joined with ± 4 robust sd from 100) or, short of 15 points, in the fixed 0.5 to 2x band, in half its tested files (`peak_facts.isotope_lines.c13_gate`); the band in the run's level space record (`isotope_lines.c13_band`). A one-sample batch reads its member's. Nothing refutes a reading while a sample is read, so every committed row is a point of the band. None on a TOF | recorded: MAS-1700 |
| Rule C's batch 13C fact | `carbon_count.fact`: the reading agrees and both counts lie within max(1, 0.10 nC) of the ion's carbons, over 8 samples or more at a predicted 13C S/N of 10; `carbon_range`, every count both readings admit | recorded: MAS-1701 |
| The 15N label | see step 2 | recorded: MAS-1701, MAS-1702 |
| The route fact: two routes co-varying above the run's bar, calibrated on formula neighbours | "Read co-variation" records `provenance.route_fact` per batch peak (`route_facts`, the rule in `mascope_tools.composition.route_fact`): each route pair the peak sits on, its r with each spectrum's median log height over the committed M0s removed, over 20 shared spectra or more, the run's bar and whether the r clears it, the files both route ions are committed in together ("two routes", `two_routes`, a tag), the exclusions (an N or Br neutral, a committed formate alias, a labelled-nitrate profile, a negative cluster other than nitrate or bromide, whose pair is recorded uncalibrated for its routes and "two routes", an ion another committed neutral shares, a positive TOF) and `fact`; the run's summary keeps each bar under `route_fact`, with its CHO neutrals, their formula-neighbour decoys and the shares at each r. A committed M0's trace is its members' heights in the samples whose member commits the batch peak's reading. The formate alias is any committed neutral, without the level space's plausibility (MAS-1698). `provenance.co_variation` stays as it was, for display (decision 35) | recorded: MAS-1704 |
| The same air, on a TOF | none | missing: MAS-944 |
| The MS2 reagent release | none | missing: MAS-942 |
| NH4 tracking | none | not an input: a tag since scale 0.12.1 |
| 4a needs a positive fact; 4b is the neutral by exclusion; 4c the ion only | Mascope's 4a needs only a pinned split | differs: the letters above |
| The fact families (§2.1.1): *ion* (an own line: 13C, 34S, 37Cl, 81Br, Si, 18O, 15N, 2H) and *split* (the 15N label, a route, the same air, the MS2 release; *other adduct* defined and not built); the family changes words only | the level record's `facts`, each named with the record it was read from; no family | derivable from the facts above |

### The level options, at their defaults and in the final run (§7.0, §11)

The hand-over's final run names all 17 options in its settings (MAS-1630,
MAS-1696), and sets five of them otherwise than the code's defaults (read by
MAS-1639, 2026-12-17). MAS-1634 takes the final run's values.

| option | default | final run | what it reads | Mascope |
|---|---|---|---|---|
| `rule` | `universe` | `universe` | the name universe | recorded (MAS-1706) |
| `tof_3c_base` | `4a` | `4a` | a positive fact on a TOF | MAS-1709 and the facts above |
| `inpass_listed` | `active` | `active` | each list's role: a named hit of a lifting source | recorded: each source's role (MAS-1706) |
| `row_open`, `hc0_g6`, `hc0_routes`, `hc0_rownull`, `hc0_vk`, `hc0_step1` | `on`, `require`, `off`, `a_class`, `off`, `off` | `on`, `require`, `on`, `a_class`, `on`, `on` | the run's HC0 table | not an input: the final run requires the table, and an in-run table opens no row, since its gate passes on no run of this release |
| `own_line_open`, `br_own_line_open` | `on`, `on` | `on`, `on` | a row's own in-band 37Cl or 81Br line on a urea or EasyIC Orbitrap run | recorded (MAS-1698, `peak_facts.own_line_open`): the elements, the line, the count verified, or why it stayed shut; each element on its own line, the contract's joint test of a bromine ion on its merged lines not built. MAS-1634 opens the element in that row's split alone, and asks a batch peak's lines over its files (`level_competitors.pooled_own_line_open`), the series line test's where it was read; a listed formula is in the space and is asked nothing |
| `series_name_hold` | `on` | `on` | a CH2 series' size | recorded: MAS-1705; read by MAS-1634 |
| `label_alone_4b` | `off` | `on` | the 15N label as the only 4a fact: such a row reads 4b, so the rule reads every other 4a fact of the row | derivable: the label is recorded (MAS-1701, MAS-1702); the row's other 4a facts are step 4's rows above: rule C and the routes recorded (MAS-1701, MAS-1704), own lines and the series line test recorded (MAS-1699, MAS-1700), the same air and the MS2 release missing (MAS-944, MAS-942) |
| `cluster_partner`, `_min_r`, `_min_points`, `_r` | `off`, 0.9, 30, `cm` | `on`, 0.9, 30, `cm` | the urea cluster's `[M+H]+` partner, and the covalent reading's own evidence (step 2) | derivable: MAS-1634, which computes condition (e)'s r itself (step 2) |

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
| 5a "rivals not measured" | the competitors are enumerated, never left unmeasured | recorded: each row's competitors are enumerated (MAS-1698); its `alternatives_measured` says whether the engine's shortlist joined them |
| A second channel excludes a rival and pins the split | a second route is a 4a fact above the run's bar; it pins nothing and excludes nothing | reads `provenance.route_fact` (MAS-1704) |
| The stronger partner settles the split | brightness is no fact | no rule |
| 3b from the channel's ionization class (`IonizationClass`, empty on every shipped profile) | 3b is an MS2 class loss on a 4a | no rule |
| 2b on a cited list's one-structure mark | 2b by review only; 2c by enumeration | MAS-1707 |
| A rival held back by plausibility or a prior stays open; the context's windows only weigh (MAS-979) | a prior excludes nothing either, but a rival outside the context's H/C, O/C, N/C or DBE/C window is no competitor while the committed reading is inside them: the level space drops it (§5.2). A committed reading the space drops too is levelled in the space widened to admit its class (`Space.relaxed`), where a rival that fails the same kind of window counts | differs, 5a against 4, for a committed reading inside the windows and a rival outside them; each competitor's window verdict and the widened space are recorded (MAS-1698) |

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
| MAS-1698 | the level space, its context windows, and the competitors inside the calibrated window; recorded | 5a against 4 |
| MAS-1699 | a reading's lines over its files: tests (a), (b), (c), (k), matched elements; recorded | 5b, 5a against 4, 4a |
| MAS-1700 | the series line test, the run's bands, the 13C carbon range, the 13C gate; recorded | 4a on an Orbitrap batch |
| MAS-1701 | the batch's vetoes (rules C, REQ, HIGH, the label twin's) and rule C's fact; recorded | 5b, 4a |
| MAS-1702 | the split's decompositions over the contract's grid | 4c against 4b |
| MAS-1703 | the amine gate and the NH4 admissibility rule; recorded | 4c against 4b on a uronium run |
| MAS-1704 | the route fact and the run's bar; recorded | 4a |
| MAS-1705 | the CH2 and CF2 chains: the series exclusion, the name hold; recorded | 5a against 4, 3c |
| MAS-1706 | the name universe | 3c |
| MAS-1707 | a formula's structures by enumeration | 2c |
| MAS-1708 | unconfirmed fluorine and its CF2 ladder | the 5a ceiling |
| MAS-1709 | the instrument class and the TOF test set; recorded | `NA`, and every letter on a TOF |
| MAS-1710 | Decision: what the level reads where the contract reads peaky's tier or confidence | the calibration core and a lent window's centre, the space, the lowconf ceiling, the 5b setters |
| MAS-1711 | Decision: each reference source's role in the name universe, and whether it takes in the sources only peaky carries | 3c |
| MAS-1714 | the sources only peaky carries, loaded universe-only | 3c on the full universe |
| MAS-1731 | Decision: whether Mascope may load MCM v3.3.1's species list | 3c on the full universe |

Each blocks MAS-1634, but MAS-1714 and MAS-1731, which block the parity gate
(MAS-1118): until the universe holds every source it requires, the gap rule
leaves 3c *not evaluated*. The facts that follow MAS-1634 keep their own issues: the
MS2 facts (MAS-942, with MAS-391) and the same air (MAS-944).

## The hand-over's rules, binned (2026-12-17)

Every rule, review item and ask of peaky's hand-over, each given one bin
(MAS-1639, step 10.10 of the quality plan). The input:

- the release's rules page: 167 rules in twelve stages, and 41 review items;
- the release's asks of Mascope: A1 to A8 with A2a, B1 to B5, C1 to C3, 17 in
  all;
- the asks' section 6: 21 things the reference built on the data side that
  could move into Mascope;
- the addendum of 2026-12-15: 12 open items;
- the rules page's design items, the 12 it left open at the freeze.

Each is read against develop at `1d2d96247` (release 1.18.0). A row numbers
its item as the rules page does: stage and rule, and `T` for the tier's 23
ordered rules. It says the rule in Mascope's words and names what it rests on.
Module paths are as in the fact map: under `peak_assignments/` unless a library
(`mascope_tools`, `mascope_signal`, `mascope_thermo`) or another backend path
is named.

The bins are 5.1's (MAS-66), as the quality plan's review of 2026-12-11 started
them ("How each behaviour is binned so far"):

| bin | meaning | the row names |
|---|---|---|
| parity | Mascope does this job in a form of its own; verify only | the code on develop, and where its form differs |
| rider | it belongs to a planned step | the issue: *written* where the rider is now in its brief (Backlog or Todo), *listed* where that issue is being built or is done, *in its brief* where the brief already carries it |
| new step | a step of its own | its issue, or *candidate* with the measurement it lacks. A step that would change an assignment needs one (decision 42); milestone 6 is filled from the card |
| not ours | the reference's own machinery or choice, or a question a standing decision already settles | the decision, or why |
| ask | a data-side gap the reference worked around, recorded for the owner to decide | the ask that carries it, binned in its own table |

The tier is the engine's own choice (decision 39), so a tier rule of the
reference that Mascope lacks is *not ours*: the level reads the facts, never a
tier, and a missing disposition rule is a gap only where the card shows one.

### The counts

| input | parity | rider | new step | not ours | ask | the fact map | total |
|---|---|---|---|---|---|---|---|
| rules, stages 1 to 10 and 12 | 93 | 10 | 8 | 24 | 4 | | 139 |
| rules, stage 11 | | | | | | 28 | 28 |
| review items | 13 | 8 | 2 | 18 | | | 41 |
| asks | 8 | 6 | 1 | 1 | 1 | | 17 |
| section 6 of the asks | 11 | 4 | | 2 | 4 | | 21 |
| the addendum's open items | 1 | 2 | 1 | 7 | 1 | | 12 |
| the rules page's design items | 2 | 4 | 3 | 2 | 1 | | 12 |

Every *new step* here but one is a candidate: it would change an assignment,
and none came with a measurement on Mascope's sets, so none is filed (decision
42); each row names the measurement it lacks. The one filed is 12.8 with review
item 25, MAS-1732 (milestone 6): it marks rows and changes no assignment.

The map lacked one input of a level rule: condition (e) of the urea
cluster-partner rule, an r between the cluster and a row of another neutral,
which the route record does not keep. It is derivable, and step 2's row now
lists it (stage 11 below). No fact the level needs is missing beyond the
issues the map names. The riders this wrote are listed at the end.

### Stage 1, peak width and mass axis

| # | rule | bin | rests on |
|---|---|---|---|
| 1.1 | A peak-width curve from isolated peaks gives the instrument class and every later "resolved" test | parity | `mascope_signal.instrument_func.fit.fit_instrument_functions`, per file and stream at ingest; a TOF file without one borrows a neighbour's (`instrument_configs/lender.py`, 1.18.0). The class comes from the file type; R(200) as a stored fact is MAS-1709 |
| 1.2 | The width curve checked before file selection uses it | not ours | the reference's file selection; Mascope reads every sample |
| 1.3 | An Orbitrap batch axis from its own recurring lines (locks), no calibrant list | rider | MAS-72, in its brief and written (the release's bars) |
| 1.4 | The lock model applied, held or refused by its held-out error | rider | MAS-72, written |
| 1.5 | The axis refit inside the calibration's own bands | rider | MAS-72, in its brief: the band steps against the axis fingerprint (`mascope_thermo.axis_fingerprint.compute_axis_fingerprint`, measured and served, no m/z moved) |
| 1.6 | An offset or a smooth trend from reference ions | parity | the calibration node, per file on the mode's calibrant collection (`api/controllers/calibration/lib/calibration_mz_fit.py`, `OrbiCalibrationHandler`, `offset_report`) |
| 1.7 | A TOF axis per batch from reference ions, with its width; no axis, no level | parity | `TofCalibrationHandler`, per file, with transfer and the quality bar (1.17.0). The level's TOF window is MAS-1709 |
| 1.8 | A TOF axis extended by the batch's own single-composition lines | ask | section 6, the TOF axis row |
| 1.9 | A pool of several batches gets no axis correction | not ours | the reference's pools; a Mascope batch stands alone |
| 1.10 | A file's scoring centre from the server's own matches | parity | `mascope_tools.composition.mass_accuracy.SampleMassAccuracy` (8 anchors), `reagent_line_offset`; the refit in `mass_gate.fit_run_mass_accuracy` |
| 1.11 | The merge and stamp windows from one ion's scatter across files | parity | the fold window from the file's resolving power, half a FWHM plus 2 ppm (`batch_peak_terms.resolution_adaptive_tol_ppm`) |
| 1.12 | The "same line" window, at least 6 ppm or 1.5 mDa | parity | `batch_peak_terms.AnchorSet.find`, `fold_in_sample` |
| 1.13 | The TOF axis past the last reference ion (both gate forms out) | rider | MAS-1638, in its brief: Mascope's TOF model extrapolates and flags it (`calibration_mz_fit.extrapolation_issues`); the assignment reads the span there |

### Stage 2, choose files

| # | rule | bin | rests on |
|---|---|---|---|
| 2.1 | A set cover of files on line presence | not ours | Mascope reads every sample; the reference chose files because it could not read every file from the server |
| 2.2 | Which S/N is in force per file, and "bright" at S/N 5 | parity | one S/N per instrument class, set at detection (`mascope_signal.peak.tof_signal_to_noise`, the Orbitrap detector's own) |
| 2.3 | Plume episodes add files | ask | section 6, the time-slice row |
| 2.4 | The coverage rule lists lines not yet held | not ours | file selection |
| 2.5 | Residual files read around unheld lines | not ours | file selection; Mascope searches each unexplained batch peak on its brightest member (`batch_search_plan.choose_representatives`) |
| 2.6 | The evidence top-up adds files where a line is untestable | not ours | file selection; every sample is already read |

### Stage 3, peaks that may be searched

| # | rule | bin | rests on |
|---|---|---|---|
| 3.1 | The noise edge, the 1 % height quantile | parity | the detector's weak flag (`mascope_signal.peak.tof_weak_peaks`); weak peaks never reach the assignment |
| 3.2 | The height path: a multiple of the edge, derived from the batch's non-recurring share | rider | MAS-886, written. Today a user's absolute floor, default none (`row_sources.untargeted_targets`) |
| 3.3 | The brightness path at S/N 5 | parity | with no floor every peak is searched, brightest first up to the run's cap (`row_sources.untargeted_targets`) |
| 3.4 | The recurrence path, held at candidate unless corroborated | parity | `batch_search_plan.occurrence_split`, `batch_persistence.hold_persistence_only`: the same split, 0.25 to 0.75, off below 10 |
| 3.5 | Where the admission gate does not act | parity | the floor acts on the untargeted stage only (`stage_propose`) |

### Stage 4, pre-labels and known species

| # | rule | bin | rests on |
|---|---|---|---|
| 4.1 | An Orbitrap side lobe beside a much brighter line is an artifact | parity | satellites flagged at detection (`mascope_signal.peak._flag_satellite_peaks`, `mascope_tools.alignment.utils.flag_satellite_peaks`), claimed by `artifact_pass.claim_artifact_peaks`; by ppm and height ratio, not by line widths |
| 4.2 | The reagent's own ions set aside within 12 ppm of a library | parity | `mascope_tools.composition.reagents.REAGENT_CLUSTERS`, `reagent_pass.claim_reagent_peaks`: a library for every reagent profile, nitrate included, matched on the reagent-corrected axis at the profile's window |
| 4.3 | A known species committed on mass, with a family's own line or channel | parity | per sample Stage A (`stage_a_pass`); per batch `batch_known_species.decide_batch_known_species`. A listed species is written at candidate (`known_species.LISTED_CLAIM_TIER`) |
| 4.4 | A positive source's solvent clusters | parity | `reagents.solvent_ladders`, `reagent_pass.claim_ladder_peaks`: reagent rows, not analytes |

### Stage 5, candidate formulas

| # | rule | bin | rests on |
|---|---|---|---|
| 5.1 | The first grid, CHO and CHON, with a carbon cap from 13C | parity | the profile's grid narrowed by the context (`profiles.ResolvedProfile.search_config`, `mascope_tools.composition.grid.build_neutral_grid`); S in the grid; no carbon cap from 13C |
| 5.2 | Valence: a whole DBE, an oxygen cap | parity | Senior's rule (`heuristic_filter.rule_senior`). Radicals are kept and capped (`shape_caps.odd_electron_reason`); the oxygen cap is the split's plausibility test (MAS-1702) |
| 5.3 | The context drops a formula outside its caps and windows | parity | `profiles.ChemistryContext`, `heuristic_filter.context_window_plausibility`: caps gate, windows weigh (MAS-979). The level space's drop is MAS-1698's |
| 5.4 | Series growth from committed anchors | parity | `batch_series.plan_series`, `series.walk_series`, per batch with a decoy bar |
| 5.5 | The context's declared compound families | parity | left out on purpose: a family comes from a cited list, matched within the context's ceiling (`profiles.KNOWN_WINDOW_CEILING`) |
| 5.6 | A CF2, siloxane or SO3 repeat opens those formulas on the chain | new step | candidate. `series.ladder_evidence` finds CF2 and siloxane ladders and opens nothing. It lacks a count of the unexplained peaks that fit the next member of such a chain outside the grid, and of how many of them the reference commits. The level's side is MAS-1698 and MAS-1708 |
| 5.7 | Chlorine opened by the ion's own 37Cl line where the context budgets none | rider | MAS-1283, written. The halogen re-read (`halogen_twins.find_twins`) runs only where the context's cap is above 0 or a list names the halogen, so never on a uronium run. The level's side, `own_line_open`, is MAS-1698's |
| 5.8 | Reduced sulfur as `[M-H]-` on a nitrate run, held by its own 34S line | new step | candidate: no nitrate profile searches `[M-H]-`, and one truth line moved in the release. It lacks a count, on the nitrate sets, of the unexplained or candidate peaks that fit an S-bearing `[M-H]-` reading with its own 34S line in band, and of how many of them the reference reads so |
| 5.9 | Mixed Br and Cl clusters from the batch's halogen-pattern table | new step | candidate, with 10.7: no such table. It lacks a count, on the bromide sets, of the unexplained peaks that fit a mixed Br and Cl cluster with its two-atom pattern in band, and of how many of them the reference reads so |
| 5.10 | Halide clusters of committed neutrals and their homologues | parity | the cluster channels are searched in the same grid (`reagents.SECONDARY_CHANNELS`), capped unless corroborated (`second_channel.cap_second_channel`) |
| 5.11 | Br and Cl isotope doublets, one or two atoms | parity | `halogen_twins.find_twins`, `reread_twins`: one atom, 2 ppm. Two-atom patterns are the design item below |
| 5.12 | Residual series in a 4 ppm window | parity | the one batch walk (`batch_series.plan_series`) |
| 5.13 | The same neutral completed on another channel | parity | every channel in one search per peak (`stage_propose`); `cross_channel.channels_by_neutral` records the second channel |
| 5.14 | A neutral certified on two channels opens P, S and Cl past the caps | new step | candidate: nothing opens an element by channel count, and how an element opens is MAS-1283's design. It lacks a count of the neutrals committed on two channels whose P, S or Cl reading past the context's cap has its own line in band, and of how many of them the reference commits |
| 5.15 | Ladder gap-fill | parity | the batch walk proposes the members a chain predicts (`series.walk_series`) |
| 5.16 | A minor channel needs a main channel | parity | `second_channel.cap_second_channel`, `partner_gate.apply_partner_gates`: capped at candidate, not refused |

### Stage 6, score and choose

| # | rule | bin | rests on |
|---|---|---|---|
| 6.1 | The line match window, 5 ppm Orbitrap, 15 ppm TOF | parity | `profiles.INSTRUMENT_MATCH_TOLERANCE_PPM`, the same values |
| 6.2 | The mass term and its width | parity | `mass_accuracy.fit_mass_accuracy`, `heuristic_filter.score_pattern_v2`: the same floor, fallbacks and widening |
| 6.3 | The predicted pattern, lines above 1 %, none merged | parity | `line_model.predict_resolved_isotopes`: depth set per peak; lines merged at the file's resolving power |
| 6.4 | A line matched within 40 %, 13C and 18O lowered to a response band | parity | `line_model.within_intensity_window` (40 %) and the per-file response curve on 13C lines for every line (`envelope_tolerance.fit_response_curve`, 3.5b). Mascope reads heights on an Orbitrap and areas on a TOF, the reverse of the reference |
| 6.5 | The charge for an absent line from predicted S/N 3 | parity | `score_pattern_v2`: 0.3 from S/N 3, or from the file's own `detect_snr` |
| 6.6 | The score and its bars 0.90 to 0.50 | parity | the same score form; two bands on fit times plausibility, 0.75 and 0.45 (`second_channel.tier_for_evidence`) |
| 6.7 | Sub-lines the instrument cannot separate merged | parity | `line_model.merge_unresolved_lines` on every class that records a resolving power, TOF included |
| 6.8 | An absent line only where it could be separated (out) | parity | the tier's absent-line rule leaves a line under a taller neighbour untested (`line_reading.read_line`, `UNTESTABLE_NEIGHBOUR`); MAS-1324 is the open case |
| 6.9 | A TOF minor line under a far taller peak is excused; heavy lines never | parity | `line_reading.under_list_floor`; the Br and Cl M+2 line is always asked on a TOF (`line_facts.M2_HALOGENS`) |
| 6.10 | One winner per peak, with priors per atom and a tie at 0.05 | parity | `mascope_tools.composition.arbitration.arbitrate_candidates` on fit times plausibility, the tie relative (`tie_gap`); the reference's penalties are caps after the choice in Mascope |
| 6.11 | The commit gates: the pass's bar, the mass error, a heavy element's own line | parity | every elected winner is committed and tiered; the mass gate caps (`mass_gate.cap_mass_gate`); the Br and Cl line is a cap (`absent_line`) |
| 6.12 | A confidence label from score, error and lines | parity | the evidence bands (`second_channel.tier_for_evidence`); what stands for the label at the level is decision MAS-1710's |
| 6.13 | The file's calibration, restarts on a moved trend | parity | v1 and v2 (`mascope_tools.composition.measurement_model.refit_adopts`, `mass_accuracy.fit_mass_trend`); rows re-scored, not re-elected (`judging_loop.rescore_rows`) |
| 6.14 | A winner's matched lines become its isotope children | parity | `engine.invert_matches_to_peak_assignments` |
| 6.15 | An audit after calibration, with a carbon clamp | parity | the mass gate after the refit caps (`mass_gate.cap_mass_gate`); the carbon count is the batch's rule C (`mascope_tools.composition.batch_vetoes.judge_carbon_count`, MAS-1701) |
| 6.16 | A line attaches only to a parent holding the winner's own ion | parity | always on: an isotopologue row is written only beside its ion's M0 (`engine.invert_matches_to_peak_assignments`), one owner per peak (`shared_lines.line_owners`) |
| 6.17 | Exact ties keep a stable order | parity | ties broken by the data, then the formula key (`arbitration.arbitrate_candidates`, `engine.invert_matches_to_peak_assignments`) |
| 6.18 | A TOF reagent halogen line under a taller neighbour is not charged | parity | `line_reading.read_line` (`UNTESTABLE_NEIGHBOUR`) for any line on any instrument, in the absent-line rule |
| 6.19 | A detection-weighted charge (off) | parity | off in Mascope too (`scan_presence.absent_line_detectable` is not read by the score); MAS-832 is the quality plan's open step, and the release's decoy reading is a reason against it |
| 6.20 | An abundance tolerance that follows the line's S/N (out) | parity | Mascope's own, on (`line_model.height_deviation`, 3.5b); the quality plan does not reopen it |

### Stage 7, repair and re-read

| # | rule | bin | rests on |
|---|---|---|---|
| 7.1 | A halogen pattern's line recovers a formula | parity | `halogen_twins.reread_twins`, one atom; the replaced reading leads the alternatives |
| 7.2 | Leftover isotope lines become children | parity | per sample `envelope_rules.find_envelope_claims`; per batch the strip and the stamps (`batch_merged_isotopologues`, `batch_isotopologues`) |
| 7.3 | Ringing beside very bright lines | parity | the satellite flag (`mascope_tools.alignment.utils.flag_satellite_peaks`); MAS-572 is the open case beside a reagent ion |
| 7.4 | A siloxane ladder commits its members | parity | cyclic and linear siloxanes come from cited lists; the batch walk finds siloxane ladders (`series.CONTAMINANT_UNITS`) |
| 7.5 | 15N-labelled products rescued on a shifted grid | new step | candidate: a labelled neutral is refused (`cross_channel.carries_label`). It lacks a count, on the labelled sets, of the unexplained peaks that fit a labelled neutral whose 14N twin is committed, and of how many of them the reference reads so |
| 7.6 | An off-calibration winner gives way to an alternative near the centre | new step | candidate: the winner is kept and capped past z 3 (`mass_gate.OFF_CALIBRATION_Z`). It lacks a count of the winners capped past z 3 that have an alternative near the centre, and of how many of those the reference reads otherwise |
| 7.7 | The element-evidence gate clears a commit | parity | an absent line that should show caps the row (`absent_line.absent_line_reason`) |
| 7.8 | Reagent lines after the passes | parity | the reagent pass runs before them (`reagent_pass.claim_reagent_peaks`), fragments after (`claim_fragments`) |
| 7.9 | A TOF nitric-acid cluster read as the same ion | rider | MAS-1709, listed: the acid twin joins the decompositions |

### Stage 8, tier

| # | rule | bin | rests on |
|---|---|---|---|
| 8.1 | The tier's calibration window | parity | the level's own, `calibrated_window.sample_window`, `pool_core` (MAS-1697), on the core decision MAS-1710 took |
| 8.2 | A count of rival formulas in the window | parity | the tie density (`tiering.density_reason`); the level's competitors are MAS-1698's |
| 8.3 | Peak overlap | parity | `peak_separation` |
| 8.4 | Corroboration | parity | `row_evidence.is_corroborated`, `peak_facts.follows_its_owner`; each cap names its own escapes |
| T1 | A TOF peak under 3x the noise edge | not ours | the reference's disposition (decision 39) |
| T2 | A solvent cluster with no covalent reading | parity | a reagent row (`reagent_pass`) |
| T3 | A certificate scored under 0.50 | not ours | no certificate pass (5.14) |
| T4 | A known species | parity | written at candidate (`known_species.LISTED_CLAIM_TIER`) |
| T5 | A solvent cluster with a same-ion covalent reading | parity | the displacement margin (`reagents.match_ion_ladders`) |
| T6 | Confidence Low or Suspect | parity | the evidence band (`tiering.band_reason`) |
| T7 | A Br, Cl or S count refuted by its absent line | parity | `absent_line.absent_line_reason`, every element |
| T8 | An element opened by its own line, line not seen | parity | the re-read must claim its twin (`halogen_twins.reread_twins`) |
| T9 | Admitted by recurrence only | parity | `batch_persistence.hold_persistence_only` |
| T10 | More than 11 oxygens | not ours | the reference's disposition (decision 39), and no level reads it (11.5: more than 11 oxygens alone rejects nothing). Mascope's oxygen cap tests a shape, not a count: `oxygen_lattice`, O/C above 1.3 with at least 5 O (`formula_shape.OXYGEN_LATTICE_RATIO`, `OXYGEN_LATTICE_MIN`), so C20H30O12 meets T10 and not the cap, and C4H2O6 the reverse |
| T11 | Br and Cl in one neutral | not ours | no grid holds both (MAS-1280) |
| T12 | Partly fluorinated without a line or a full CF2 ladder | not ours | the disposition; the level's fluorine ceiling is MAS-1708 |
| T13 | Silicon | not ours | silicon only from a cited list; the TOF silicon fact is MAS-1709 |
| T14 | Phosphorus or iodine | not ours | only from a cited list |
| T15 | A Br, Cl or S line untestable | parity | `REASON_UNREAD_LINE`, `tiering.no_line_read_reason`, `shape_caps.context_prior_reason` |
| T16 | A blended or unresolvable peak | parity | `tiering.unresolved_peak_reason` |
| T17 | Three or more N in every reading, on mass alone | not ours | the reference's disposition (decision 39). Mascope's odd-nitrogen prior asks something else: 2 or more N with fewer than 2 O per N, on the committed reading alone (`profiles.priors_met`), and the uronium context does not carry it |
| T18 | A tie within 0.05 | parity | `tiering.density_reason`, spared by a second channel or a series |
| T19 | Alternatives within 0.10 | parity | `tiering.density_reason` |
| T20 | An air-ion channel that is not a main channel | parity | `second_channel.cap_second_channel` |
| T21 | The mass error past 2.6 sigma | parity | `mass_gate.OFF_CALIBRATION_Z` (3) |
| T22 | Three or more rival formulas in the window | parity | `tiering.density_reason`; the level's side is MAS-1698 |
| T23 | None of the above: assigned | parity | `tiering.standing_reasons` |
| 8.6 | Chemistry demotes after the tier | parity | the shape caps (`shape_caps`); which set a level is decision MAS-1710's |
| 8.7 | A formula outside the element budget kept as a lead | not ours | a lead record of the reference's; no level reads it |
| 8.8 | Re-reads after the tier | parity | Mascope's re-reads run in the judging loop, before the caps (`judging_loop`, `envelope_rules.find_envelope_claims`, the same-ion election) |
| 8.9 | The TOF M+2 test | parity | `line_facts.M2_HALOGENS`; a taller neighbour leaves it untested |
| 8.10 | An isotope guard writes level facts into the tier | not ours | the disposition never reads the level (rule 1 of "The three parts"; `tooling/structure.py check`) |

### Stage 9, merge across files

| # | rule | bin | rests on |
|---|---|---|---|
| 9.1 | Which rows of a file count | not ours | file roles; Mascope leaves out only an ineligible sample (`sample_inputs.ineligible_reason`) |
| 9.2 | Each file's offset for grouping | parity | `batch_peaks_controller.fold_sample_into_batch_peaks` |
| 9.3 | Grouping into ions | parity | `batch_peak_terms.fold_in_sample` |
| 9.4 | Resolved neighbours split | parity | one member per sample per batch peak, the nearer kept (`batch_peak_terms.fold_in_sample`); MAS-881 measures what the fold drops |
| 9.5 | A file's evidence class for the vote | not ours | the vote class (decision 39) |
| 9.6 | The vote for the ion | not ours | the reference's vote; Mascope's consensus is its own (`batch_peaks.vote_consensus`), and MAS-825 measures one against the other |
| 9.7 | The vote for the reading | not ours | as 9.6 |
| 9.8 | The merged row's tier | not ours | the disposition; Mascope's batch peak rolls its own up (`batch_peaks._rollup_tier`) |
| 9.9 | A known species locks the merged reading | parity | `batch_known_species.decide_batch_known_species` |
| 9.10 | Reagent rows removed at the merge | parity | claimed and kept as reagent rows (`reagent_pass`, `batch_peaks`) |
| 9.11 | An ammonium adduct or an amine, by time correlation | rider | MAS-1703, listed |
| 9.12 | Re-centred on the trace | parity | the members' median places the lines (`batch_isotopologues.trace_centre`) |
| 9.13 | One label per trace | not ours | the reference's trace labels; the fold keeps one member per sample |
| 9.14 | The stamp | parity | `batch_isotopologues.stamp_batch_isotopologues`, member roles |
| 9.15 | A low-file reading on a brighter ion's heavy line is held | parity | per sample the envelope claim (`envelope_rules.find_envelope_claims`); per batch the strip (`batch_merged_isotopologues`) |
| 9.16 | A partner run's neutral raises the vote only on a formula-specific fact | not ours | the vote; a partner source is MAS-944's and MAS-1705's where a run names one |

### Stage 10, lines that are not analytes

| # | rule | bin | rests on |
|---|---|---|---|
| 10.1 | A merged row that is another's isotope line, pooled | parity | step 4.2f (`batch_merged_isotopologues.strip_batch_isotopologue_rows`), the same bars, always on; `SAT` (MAS-1701) |
| 10.2 | An isotope-line withdrawal over the stamped series | parity | `WD` for a 37Cl or 81Br stamp (`batch_vetoes.stamped_as`, MAS-1701) |
| 10.3 | The batch isotope checks | parity | `batch_vetoes.read_vetoes` (MAS-1701), read by MAS-1634 |
| 10.4 | The halogen line lock | parity | `mascope_tools.composition.batch_checks.read_halogen_lock`; no level reads it in the contract either |
| 10.5 | The label twins on a 15N run | parity | `batch_checks.read_twin` with the batch's measured impurity (MAS-1701) |
| 10.6 | The reagent's water ladders | parity | `batch_water_ladder.measure_batch_water_ladders`, the same bars |
| 10.7 | The batch halogen-pattern table | new step | candidate, with 5.9, and on 5.9's count: in the final run it opens nothing at the level, since its gate passes on no run of this release |
| 10.8 | Origin labels on stamped lines | ask | section 6, the line-shape row |
| 10.9 | A side-lobe channel flagged | parity | the satellite flag (`flag_satellite_peaks`, `artifact_pass`) |

### Stage 11, the evidence level

| # | rule | bin | rests on |
|---|---|---|---|
| 11.1 to 11.28 | The level's own rules | the fact map | decision 40 takes them from peaky; "The fact map" above maps every input |

The map lacks no rule, but it lacked one input of one: condition (e) of the
urea cluster-partner rule, now in step 2's row. The final run's settings, read
for this, change what three of its rows said; they are corrected above (the
level options, step 1's rule 2 and step 2's cluster-partner rule):

- **The urea cluster-partner rule** (11.24) is on in the final run, where the map
  read "nothing at the default". Its inputs are recorded or derivable:
  - (a) the partner's level without this pair, which MAS-1634 derives;
  - (b) the pair's r beyond the common trend, and its spectra, which the route
    record keeps for every positive Orbitrap pair, an N neutral's included
    (MAS-1704);
  - (c) the cluster's own tests (MAS-1699, MAS-1701);
  - (d) no third decomposition (MAS-1702, MAS-1703);
  - (e) no evidence of the covalent reading Y = M + urea: no committed Y
    `[M+H]+`, and no committed row of Y on another adduct co-varying with the
    cluster at (b)'s bar. That r is between two neutrals, which the route
    record never pairs, so MAS-1634 computes it from the traces the route
    record reads, with the route record's own r.

  A rider in MAS-1634 says so.
- **The label rule** (11.23) is on as well. A row whose only 4a fact is the label
  reads 4b, so the rule reads every other 4a fact of the row. The label is
  recorded (MAS-1701, MAS-1702); the other facts are as recorded as step 4's
  rows: rule C, the routes, own lines (MAS-1699) and the series line test
  (MAS-1700) are, the same air (MAS-944) and the MS2 release (MAS-942) are not
  yet.
- **The halogen-pattern options** are on, and the table is required. Still nothing
  opens: the table's gate passes on no run of this release, so an in-run table
  opens no row. The map's reason, "with no table", is not the final run's.

### Stage 12, final row and record

| # | rule | bin | rests on |
|---|---|---|---|
| 12.1 | The evidence table | parity | the level record per row and batch peak (`identification_level.apply_levels`, `batch_level.read_batch_levels`), served by the export (`batch_export`); its columns in the contract's letters are MAS-1634's |
| 12.2 | A merged isotope guard | not ours | the disposition never reads the level (8.10) |
| 12.3 | An episode judged on its own spectra | ask | section 6, the time-slice row |
| 12.4 | The merged table | parity | the batch ledger (`batch_peaks_records.get_batch_peak_ledger`, `batch_export.export_batch_ledger`) |
| 12.5 | The record of unassigned lines | rider | MAS-1651, listed |
| 12.6 | Re-levelling without a run | rider | MAS-1634, written: a re-level reads every fact the run read, a partner source's included |
| 12.7 | The evidence table written again with the final tier | parity | the consensus and the batch level sit on one row (`batch_peaks.compute_consensus`) |
| 12.8 | Two final rows with one identity marked | new step | MAS-1732, milestone 6, with review item 25: nothing marks two batch peaks with one search reading. A known species has its own form: where the fold splits its trace, one batch peak claims it and the others are held as its twins (`batch_known_species.settle_twins`, `HELD_TWIN`). The step marks rows and changes no assignment; its first task is the count. Built: each batch peak of a reading another carries names its principal, the gap and its kind (`batch_shared_readings`, `shared_reading` on the batch ledger and in its export) |
| 12.9 | A review lifts or lowers the reported level | parity | `claims.claim_level`, `verification`; against the level map's evidence sets: MAS-1634, task 4 |

### The review list

| # | item | bin | rests on |
|---|---|---|---|
| 1 | Three element budgets judge one formula | rider | MAS-1698, listed: the level space, widened for a committed neutral it drops, is the one budget the level reads |
| 2 | Two of the fixes are switches off unless set | not ours | the reference's run settings, which its settings file settles |
| 3 | Bromine cannot reach its level in urea mode | rider | MAS-1283, written, with 5.7 |
| 4 | One isotope line feeds a dozen decisions, three in a circle | not ours | decision MAS-1710: the level's window rests on v2's isotope-tracked anchors |
| 5 | A 13C line spares caps about Si, P, I and rivals | parity | Mascope's caps name their escapes (`row_evidence`): the sulfur and nitrogen priors ask a 34S or 15N line, never a 13C one |
| 6 | A refused winner's lines attach to another formula | parity | one owner per line (`shared_lines.line_owners`, 6.16) |
| 7 | 3c can rest on no measured fact | not ours | decision 40: a change is peaky's to make in the shared scale (MAS-66) |
| 8 | No minimum presence between commit and level | rider | MAS-1634, written: the final run's label rule |
| 9 | Tier, vote class and level are three verdicts | not ours | decision 39 |
| 10 | More files can lower a level | not ours | decision 40: the contract's competitors are the union of windows; the pooled scope is out in the release |
| 11 | The trace label and the vote use two orders | not ours | the reference's trace labels, fixed in the release |
| 12 | Early locks are never looked at again | parity | the mass gate and the caps reach list hits and known species too (`mass_gate.cap_mass_gate`, decision 3 of the quality plan); a listed species is written at candidate (`known_species.LISTED_CLAIM_TIER`) |
| 13 | The isotope score is not monotone and ignores the width | parity | the response curve and the fitted tolerance (`envelope_tolerance.fit_response_curve`, 3.5b), lines at the file's resolving power (`line_model.merge_unresolved_lines`), a line under a taller neighbour untested (`line_reading.read_line`); a detection curve is MAS-832 |
| 14 | The evidence table is written before the last changes | not ours | the reference's write order, fixed in the release |
| 15 | Chemistry demotes reach 5b by matching free text | parity | the level reads recorded facts, never a tier's text (`peak_facts`, MAS-1650); the setters are decision MAS-1710's |
| 16 | Results that depend on the order of rows | not ours | the reference's orderings; Mascope's ties are 6.17's |
| 17 | The halogen recovery destroys a formula on a weak test | parity | the replaced reading stays first among the alternatives (`halogen_twins.reread_twins`) |
| 18 | The doublet search loosens its mass gate and mixes Br, Cl2, BrCl | parity | one atom at 2 ppm, under the run's mass gate (`halogen_twins`) |
| 19 | Several calibrations judge "on calibration" | not ours | decision MAS-1710: the level's window (MAS-1697) is kept apart from the mass gate's width |
| 20 | The pooled isotope-line gate: decided off, on in code | parity | step 4.2f, on, with the same bars (`batch_merged_isotopologues.strip_batch_isotopologue_rows`, 10.1) |
| 21 | No nitrate reagent library, a 12 ppm window, silent removals | parity | a library for every reagent profile, claims at the profile's window, claimed rows kept (`reagents.REAGENT_CLUSTERS`); MAS-1369 records their share of signal |
| 22 | One physical test, many windows | not ours | the reference's constants |
| 23 | Later passes re-decide peaks without the earlier competitors | parity | one search per peak; a list hit meets the search with its compound among the candidates (`list_election`) |
| 24 | Re-reads after the tier keep the old neutral's tier | parity | the re-reads come before the caps (`judging_loop`, 8.8) |
| 25 | Two identical final rows for one reading | new step | MAS-1732, with 12.8 |
| 26 | An identified ion with no labelled peaks | not ours | the reference's stamp; a batch peak keeps its members |
| 27 | The top-up feeds the vote and depends on the machine | not ours | file selection |
| 28 | File selection counts different things | not ours | file selection |
| 29 | The mass axis has no second method | rider | MAS-1638, in its brief (the TOF span); the Orbitrap locks are MAS-72 |
| 30 | Ammonium or protonated N, decided in three places | rider | MAS-1703, listed |
| 31 | The known-species list proposes and certifies | not ours | decision MAS-1711, each source's role in the name universe |
| 32 | A peak with one possible formula is refused by the bar | parity | no bar refuses an elected winner; it is committed and tiered (`second_channel.tier_for_evidence`) |
| 33 | No channel for radicals | new step | candidate: MAS-1464 measures it first |
| 34 | Levels computed twice; a relevel does not reproduce the run | rider | MAS-1634, written (12.6); the universe's version is recorded (MAS-1706) |
| 35 | TOF commits graded with Orbitrap mass bands | parity | the mass gate reads each sample's own width (`mass_gate`), no fixed ppm bands |
| 36 | Collected and read by nothing | not ours | the reference's code |
| 37 | Work done more than once | not ours | the reference's code |
| 38 | Four records of unassigned signal | rider | MAS-1651, listed: one record, one closed list of reasons |
| 39 | Documents say something else than the code | not ours | the reference's documents |
| 40 | Thresholds with no stated origin | not ours | the reference's constants |
| 41 | The edges of the release's fixes | rider | MAS-1705, written: the name hold counts a chain anchored or not |

### The asks

| ask | what | bin | rests on |
|---|---|---|---|
| A1 | A TOF axis over the whole range, with its uncertainty | rider | MAS-1638, in its brief. Shipped in 1.17.0: the model, the coverage flag, the drift-tolerant search, the transfer, the quality bar; 1.18.0 lends a neighbour's width. Not served: an uncertainty as a function of m/z |
| A2 | The TOF picker against a noise model and a baseline | rider | MAS-1685, written; MAS-922 (flank peaks) |
| A2a | Baseline noise read as peaks past m/z 850 | rider | MAS-1685, written. 1.17.0 flags such a peak weak and keeps it out of assignment (`mascope_signal.peak.tof_weak_peaks`) |
| A3 | What the fit knows handed over, and stable peak ids | rider | MAS-1685, written: every peak gets a new id at each detection today |
| A4 | A TOF ion's isotope lines fitted as tied components | new step | candidate. It lacks a count, on the TOF sets, of the committed rows whose isotope lines read off band or go untested under a neighbour, and of how many of them a fit with the lines tied would read in band |
| A5 | A file's whole profile in one call, saying which spectrum it is | ask | `GET /samples/spectra` serves averaged spectra (`samples_controller.get_samples_spectra`), without the scan count, the axis or the noise constants |
| A6 | A TOF peak's time series flagged where a neighbour shares it | rider | MAS-1685, written: decision MAS-1682 leaves an absorbed neighbour to detection |
| A7 | A TOF regression file before the picker changes | rider | MAS-1685, written; CI holds TOF calibration specimens (MAS-191, MAS-936) |
| A8 | Procedure: peak shape per campaign, an Orbitrap on the same air, reagents apart, the context declared | not ours | how the data are taken; Mascope records the width per file and the context per batch or dataset |
| B1 | Heavy lines read low near the noise | parity | the per-file response curve and the presence correction (`envelope_tolerance.fit_response_curve`, `scan_presence.presence_corrected`) |
| B2 | One 15N purity for both reagents | parity | the purity per ionization setup (`IonizationMode.label_purity`) and the impurity the batch measures (`batch_checks.impurity_factor`) |
| B3 | Line-shape satellites and side bands | parity | Orbitrap satellites at detection (`flag_satellite_peaks`); the wider form is section 6's |
| B4 | Heights summed, not averaged, without a unit | parity | the batch peak-list route's `average` says what it gives (`batch_peaks_routes.get_batch_peak_lists_route`) |
| B5 | Stitched and composite files | parity | the stitch map by rule (`mascope_signal.stitch.stitch_map`), the first scan per experiment (`mascope_thermo.first_scan.is_outlier`); #2662 is open |
| C1 | One export per batch for offline work | parity | the ledger export and the dataset package (`batch_export`, `deposit.build_package`); a bundle of peaks and series per batch is not one |
| C2 | Fast routes | parity | one Parquet table of peaks per 100 samples (`get_batch_peak_lists_route`, the SDK's `batch_peaks.peak_lists`) |
| C3 | A place for the reference's result | parity | the batch import (`batch_import.run_batch_import`): identity, the engine's tier, claim and level, evidence. Rows without a formula and review records are not carried |

### Section 6 of the asks

| entry | what | bin | rests on |
|---|---|---|---|
| calibration 1 | An Orbitrap axis from its own locks | rider | MAS-72, in its brief |
| calibration 2 | The band steps taken out before the lock | rider | MAS-72, in its brief; the fingerprint measures them (`compute_axis_fingerprint`) |
| calibration 3 | The batch's smooth axis error as a written model | parity | `mass_accuracy.fit_mass_trend` in the run's measurement model; `offset_report` |
| calibration 4 | A mass check of the batch, with a verdict | parity | a verdict per file at ingest (`calibration_mz_fit.calibration_quality_issues`) and the calibration trend |
| calibration 5 | The TOF axis's centre and spread by m/z, extended by the batch's own ladder | rider | MAS-1709, listed: the TOF window as a fact |
| calibration 6 | Offsets and windows from measured scatter | parity | `SampleMassAccuracy`; the TOF search window follows the sample's width (`profiles.fitted_window_ppm`) |
| traces 1 | One m/z-sorted index over a batch's peaks | parity | `batch_peak_terms.AnchorSet`; the bulk peak lists |
| traces 2 | An ion's m/z per spectrum from its own series | parity | `batch_isotopologues.trace_centre` |
| traces 3 | The stamped time series and its peak budget | ask | no per-scan stamping; member roles per sample |
| traces 4 | Long files cut into time slices; episodes | ask | one averaged spectrum per sample, a sample a time window at most |
| traces 5 | The peak width and the instrument class from the profile | parity | `fit_instrument_functions`; the class by R(200) is MAS-1709 |
| non-analytes 1 | Reagent and source ions, ladders, lines, the 14N twins | parity | `reagents`, `reagent_pass`, `batch_water_ladder`, `batch_checks.read_twin` |
| non-analytes 2 | Satellites, FT side bands and harmonics by a ratio test | ask | Orbitrap satellites only (`flag_satellite_peaks`); MAS-572 is open |
| non-analytes 3 | A merged row that is another line's isotope line | parity | `strip_batch_isotopologue_rows`, `stamp_batch_isotopologues` |
| non-analytes 4 | A plume's solvent clusters from the physics of association | ask | fixed library ladders (`reagents.solvent_ladders`) |
| scoring 1 | The pattern compared with merged sub-lines | parity | `line_model.merge_unresolved_lines` |
| scoring 2 | A per-peak S/N from counting statistics | parity | one S/N per class (`tof_signal_to_noise`, the Orbitrap's own) |
| scoring 3 | Every reagent of a mixed-mode file | parity | `chemistry_detection`; a sample is bound to one mode, its other channels come from its profile |
| coverage 1 | Which files are read | not ours | Mascope reads every sample |
| coverage 2 | One row per unexplained trace, with the reason | rider | MAS-1651, listed |
| coverage 3 | Waiting out a lost connection, replaying a run | not ours | they exist only for a run that holds the server for hours (C1) |

### The addendum's open items

| item | bin | rests on |
|---|---|---|
| Merge the reference's isotope-evidence pull request | rider | MAS-66, written: the next release's review starts with what came after the freeze |
| 17 runs of the validation extension | not ours | the reference's runs |
| Score the sealed sets once, totals first | not ours | the reference's owner scores its own frozen code; the bench's blind sets are MAS-1632 and MAS-1653 |
| Ringing beside an overloaded reagent ion, marked in the record | parity | the satellite flag (`flag_satellite_peaks`, 7.3); MAS-572 is the open case |
| One mass centre per scan window of a two-window file | not ours | the reference's switch, off; Mascope calibrates per stream (`calibration_mz_fit`) |
| Series units for lines without a reading | not ours | off, and refuted as a general claim |
| Isotope checks on runs of one or few spectra | not ours | the reference's switch, off |
| A KeyError reading the halogen-pattern table | not ours | the reference's bug |
| The labelled nitric-acid cluster channel's ion one nitrate short | not ours | the reference's bug; Mascope's notation reads both labelled groups (`mascope_tools.composition.mechanism_notation.parse_mechanism`), and no profile opens the channel |
| The second-fact route for F, P, I and Si | rider | MAS-66, written; it writes no level, and the CF2 ladder for the level is MAS-1708 |
| The TOF batch features and a tier on the run's own line error | ask | A2, through MAS-1685; a TOF tier rule is the reference's disposition |
| A bromide ratio bias on one TOF | new step | candidate. It lacks the 81Br over 79Br ratio of the bromide TOF set's committed Br rows against the predicted, by m/z, as MAS-723 measured it on an Orbitrap |

### The rules page's design items

The rules page lists 12 design items at the freeze; one of them, the relevel
against a partner source, was built before it. The seven things built and left
out are rules 1.13, 6.8, 6.19, 6.20, 10.1, 11.27 and 11.28 above.

| item | bin | rests on |
|---|---|---|
| The same-air bar's knife edge | rider | MAS-944, written |
| A relevel against a partner source, built before the freeze | rider | MAS-1634, written (12.6) |
| Fluorine at the level and outside the perfluoro acids | rider | MAS-1708, listed: the level's fluorine facts. The search side is a candidate with 5.6 |
| An own-line test for a halogen pattern whose M+2 outweighs M0 | new step | candidate: Mascope reads one atom's twin (`halogen_twins`). It lacks a count, on the bromide sets, of the peaks whose M+2 line outweighs M0, and of how many of them the reference reads as a two-atom pattern |
| Weak and blended TOF peaks | ask | A2, through MAS-1685 |
| Radicals on TOF chamber data | new step | candidate, as review item 33: MAS-1464 measures it first |
| Linear siloxanes past L5 | new step | candidate: the cited linear list ends at L5, the cyclic one reaches D8. It lacks a count, on the uronium sets, of the unexplained peaks that fit a linear siloxane past L5 with its own 29Si and 30Si lines in band |
| No ledger row says a line was absent | parity | each row records its absent and unread lines (`provenance.peak_facts`) |
| The competitor list is incomplete | rider | MAS-1698, listed |
| Naming debt | not ours | the reference's names |
| The sub-line merge with the owner test on a TOF | parity | both always on in Mascope (`line_model.merge_unresolved_lines`, `engine.invert_matches_to_peak_assignments`) |
| Automatic rules for 1, 2a, 2b, 3a, 3d | not ours | decision 40: a review alone reaches them; a later release is MAS-66's |

### The candidates the brief named

| candidate | where it is binned |
|---|---|
| Chlorine and bromine opened from the ion's own line on urea and charge transfer | 5.7 and review item 3: a rider in MAS-1283 |
| The isotope line's owner test, and its height | 6.16 is parity. Counting a line from half its predicted height up held 9 of 37 wrong rows and cost no right one (MAS-1547). The level's side is MAS-1699, whose brief reads the band. The engine's side is a rider in MAS-1532 |
| The unassigned record, with a reason per bright trace | 12.5: MAS-1651 |
| The urea cluster-partner rule | stage 11: a rider in MAS-1634 |
| The alias rule | 11.21 is in the fact map's competitors (MAS-1698); the reagent-alias rule stays MAS-1283's |
| The series name hold | 11.17 is in the fact map (MAS-1705); review item 41 is a rider in it |
| Siloxanes past L5, and fluorine | the design items: a candidate, and MAS-1708 |

### Riders written

Each went into its issue's brief on 2026-12-17 as a dated rider paragraph:

- **MAS-72:** the hand-over's lock model and its bars (1.3, 1.4).
- **MAS-886:** the reference's height floor, derived from the batch (3.2).
- **MAS-1283:** chlorine and bromine opened from a row's own lines on urea and
  charge transfer, with the release's measurement (5.7, review item 3).
- **MAS-1532:** a line counted from half its predicted height up (MAS-1547).
- **MAS-1634:** the final run's options that differ from the code's defaults,
  condition (e)'s r of the cluster-partner rule, which it computes itself, the
  label rule's reading of every other 4a fact, the rescue guard that the final
  run never meets, and a re-level that reads every fact the run read (stage 11,
  12.6, review items 8 and 34).
- **MAS-1685:** asks A2, A2a, A3, A6 and A7.
- **MAS-1705:** the name hold counts a chain anchored or not (review item 41).
- **MAS-944:** the same-air bar's knife edge.
- **MAS-66:** what came after the freeze, in the addendum.
- **MAS-1655:** the quality plan's open issues this binning rests on: MAS-72,
  MAS-572, MAS-825, MAS-832, MAS-881, MAS-886, MAS-1283, MAS-1324, MAS-1369,
  MAS-1464, MAS-1532.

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
| | the reference's level read once and kept by run, not once a card: MAS-1741 | |
| | the hand-over's truth sets, a blind set for the gate only: MAS-1632, which waits for peaky's side, MAS-1653 | 10.4 |
| | the search winners' rivals measured, kept off by default: MAS-946, decision MAS-1681 | 4.15b |
| | the card's targets, decision 44: MAS-1654 | |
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
| | the mass scatter of committed rows against the width they were scored at, measured: MAS-1889, decision MAS-1985 | |
| | Br-(HF) on a bromide source, and unexplained peaks a water above a committed ion, looked for and not found ("Br-(HF) and hydrates, looked for"): MAS-1896 | |
| | channels and source ions let through by limits set against the base peak, where a scan starts above the reagent ion, measured ("Limits set against the base peak"): MAS-1980, decision MAS-2001 | |
| | two batch peaks with one consensus reading counted, then each marked with its principal (`shared_reading`): MAS-1732 | 12.8, item 25 |
| | the fit score measured three ways on real and decoy rows ("The fit score three ways"): MAS-1888; the score kept, decision 47: MAS-1956; the method page and `fit_score.md` say what it does not do: MAS-1965 | |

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
44. **The card's targets on the level** (taken 2026-12-20 by the plan owner,
    MAS-1654). Four readings can fail a PR: a decoy arm's rows at 4 or above,
    at most 1 % of its committed rows on an Orbitrap set; G6 on the level, at
    most 5 rows a set; G7 on the level, 0 on every set; and G5 on the level, 0
    on an Orbitrap set. Every other reading on the level is a reading. The reasons and the measurements are in
    "The card's targets". It answers decision 31 for the Orbitrap arms. The
    values are read again on MAS-1634's card, which also gives the TOF arms
    theirs. Decision 45 sets the decoy arms again.
45. **The low-confidence bar, the decoy targets and G6** (taken 2027-01-01 by
    the plan owner, MAS-1937, from MAS-1634's first card). The rules stay
    peaky's.
    - **The bar is 0.80.** The lowconf ceiling reads the evidence against the
      score at which peaky's own grade turns from Low to Good, not against
      0.45, Mascope's candidate band (amends MAS-1710, 2A). Seven bars from
      0.45 to 0.90 were read on the control rows where both engines commit the
      same ion. 0.80 leaves the fewest on the other side of the reference's
      ceiling on Db (2,307 at 0.45, 1,680 at 0.80) and on Du (11,657 and
      10,000). On Nq 0.45 agrees better (375 and 580).
    - **A decoy arm is held at no worse than MAS-1634's end card**, its share of
      rows at 4 or above on each Orbitrap set, in place of decision 44's 1 %.
    - **G6 on the level keeps its target of 5.** The miss is accepted in that
      step and traced in MAS-1949. G5, G7 and G15 on the level stay at 0.
46. **A radical only the search names reads 5a at most** (taken 2027-01-02 by
    the plan owner, MAS-1987; amends MAS-1710, 3A). Level 4c at most stands for
    a radical a reference list or the target library names, and for one whose
    ion is a closed shell. Read on three bromide and three uronium samples of the
    demo, each with its three decoy arms: of the arms' 1,622 rows at 4 or above
    942 were such radicals, and of the real runs' 3,248 rows there 47, none of
    which the reference explains as the same ion.
47. **The fit score stays as it is** (taken 2027-01-01 by the plan owner,
    MAS-1956). The docs say what it does not do (MAS-1965); 45 and 46 are
    MAS-1634's. The reasons:
    - It separates real rows from decoy rows best, on 12 of 15 set and arm
      pairs, and the scorer between the three does not win either ("The fit
      score three ways").
    - The reference scores with the same function and the same charge for an
      absent line, and the level's 0.80 bar is its grade on this score.
    - The level reads isotope lines by tests of its own (MAS-1634).

    The confirmed rows favour it, since the reference that confirms them uses it;
    the 12 of 15 does not rest on the reference. It is looked at again if MAS-1949
    traces wrong winners at level 4 to how it weighs the isotope lines, or if
    MAS-832 builds a softer charge for an absent line.
