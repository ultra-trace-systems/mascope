`ULTRA TRACE MASCOPE - DESIGN DOC - ASSIGNMENT LEVELS`

# Assignment levels: one statement of confidence, apart from the engine's own choice

- **Status:** building
- **As of:** 2026-12-16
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
and `rivals`, the test that put each one out. The tier rules cite the fact; the
level reads it. A row from before has no such record, and its facts are read off
its tier reasons in one place (`peak_facts.fact_of`). The facts have modules of
their own (`peak_facts`, `line_reading`, `line_facts`, `peak_separation`,
`rival_tests`), which import neither side. The level's modules and the
disposition's import the facts and never each other, and `tooling/structure.py
check` fails a PR that crosses the line. A run records its summary of levels
beside the tiering record, under `identification_level` in its config; a run from
before keeps it inside the tiering record, where readers still find it. No level,
tier, role or formula moved.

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
