`ULTRA TRACE MASCOPE - DESIGN DOC - PEAK-CENTRIC ASSIGNMENT PARADIGM`

# Peak-Centric Assignment: Design & Implementation Plan

- **Status:** built
- **As of:** 2026-11-22
- **Tracked in:** closed; the phase 4 leftovers are MAS-61 and MAS-229, the "fold targeted in" of phase 5 is MAS-80 (its path is §5.4, decided under MAS-162)
- **What:** The shift from target-anchored matching to assigning every peak, and how the engine is operated.

## Purpose

Mascope was built for **targeted analysis**: a curated list of target
compositions is matched against detected peaks in each sample. This document
plans the **paradigm shift** to **peak-centric assignment** - assigning a
chemical composition to *every* peak in each sample, first from the database of
known compositions and then via untargeted composition assignment for the
remainder.

It is an engineering design and phased plan, not a user guide. It records the
current architecture as-is, the assets already in the tree, the proposed data
model and engine, and the sequencing of work.

---

## 1. Current pipeline (targeted, as-is)

The system is anchored on **targets**, not peaks. The target model is a strict
downward tree ([models.py](../../server/backend/src/mascope_backend/db/models.py)):

```
TargetCollection            named list, attached to a SampleBatch (junction table)
  -> TargetCompound         neutral formula (+ CAS)
    -> TargetIon            compound + IonizationMechanism -> ion formula
      -> TargetIsotope      one isotopologue: mz, relative_abundance, resolution
```

Target ions and isotopes are generated from a compound's neutral formula in
[target_ions_compute.py](../../server/backend/src/mascope_backend/api/controllers/target/lib/compute/target_ions_compute.py)
(IsoSpec isotopologue prediction).

The matching engine
([compute/isotopes.py](../../libraries/match/src/mascope_match/compute/isotopes.py))
runs **target-first**. For each target isotope it loads sample peaks within
+/- 0.5 Da, assigns the nearest peak under per-ion constraints (a peak is unique
within an ion, m/z ordering within an ion is preserved, the higher-abundance
isotope wins a contested peak), and scores each isotope:

```
match_score = abundance_term * mz_term
abundance_term = 1 - min(1, |match_abundance_error|)
mz_term        = max(0, 1 - |match_mz_error_ppm| / 100)
```

Per-isotope results are written as `MatchIsotope` rows, then aggregated up into
`MatchIon` / `MatchCompound` / `MatchCollection` / `MatchSample`
([match_aggregate.py](../../server/backend/src/mascope_backend/api/controllers/match/lib/match_aggregate.py)),
each carrying a `match_category` (0 no / 1 possible / 2 probable; default
thresholds 0.7 / 0.8). Orchestration is `rematch_sample`, a background task in
[match_controller.py](../../server/backend/src/mascope_backend/api/controllers/match/match_controller.py).

### Two facts that dominate the redesign

1. **Measured peaks do not live in the database.** They are stored per-sample in
   zarr/parquet files and read via `mascope_file.io` / `mascope_signal.compute`
   (see [samples_peaks.py](../../server/backend/src/mascope_backend/api/controllers/samples/lib/samples_peaks.py)).
   A peak is identified by `sample_peak_id`, a stable string id within a file.
   `MatchIsotope` **denormalizes** the peak's mz/intensity/tof onto its own row
   and keys back to the peak only by `sample_peak_id`. There is no `sample_peak`
   table.

2. **A peak with no nearby target is never examined.** The target list is the
   driver, so everything not on a list is invisible. This is precisely what the
   paradigm shift inverts.

---

## 2. Assets already in the tree

The untargeted chemistry is largely already implemented inside Mascope; the gap
is persistence, arbitration, and productization - not the science.

- **`mascope_tools.composition`** - a complete untargeted engine
  ([finder.py](../../libraries/tools/src/mascope_tools/composition/finder.py),
  [heuristic_filter.py](../../libraries/tools/src/mascope_tools/composition/heuristic_filter.py)):
  - `find_compositions(mz, config)` enumerates valence-legal neutral formulas
    within a ppm tolerance across ionization mechanisms (recursive search with
    mass pruning and DBE bounds).
  - `apply_heuristic_rules` applies valence / Senior / element-ratio /
    known-chemical-space filters.
  - `predict_isotopes` + `score_pattern_v2` do isotope-envelope scoring with the
    **same maths** the targeted matcher uses. The consolidated **fit score**
    (detectability-gated + SNR- and resolution-aware) is the scoring engine for
    both stages, and `PatternScoring` is how a caller tells it what the sample
    it is searching looks like — see
    [`fit_score.md`](../../libraries/tools/docs/fit_score.md).
  - `assign_compositions(peaks_df, config, heuristics)` already performs
    **whole-spectrum, one-row-per-peak assignment**: enumerate -> filter ->
    isotope-match -> pick best -> mark isotope children -> leave the rest `---`.

- **`api/new/cheminfo`**
  ([service.py](../../server/backend/src/mascope_backend/api/new/cheminfo/service.py))
  already exposes `find_compositions` over the API for a single m/z (on demand,
  not persisted). This is the seed of an untargeted endpoint.

- **`peaky`** (external repo `~/Documents/Repositories/peaky`, registered as
  the `peaky` skill) - the research-grade reference on top of the same
  `mascope_tools` scoring. It contributes hard-won logic the app currently lacks:
  a one-row-per-peak **ledger** with a single-owner-per-peak invariant,
  multi-pass **arbitration**, confidence **tiers**
  (Assigned / Candidate / below-assignability), mass-**degeneracy** handling,
  offset-aware **calibration**, reagent/**context** presets, **batch merge**
  across time, and GKA / Van Krevelen **reporting**. It reads peaks via the SDK
  and writes **files, not the Mascope database**.

---

## 3. The core inversion: target-anchored -> peak-anchored

Today the unit of result is a `MatchIsotope` hanging off a `TargetIsotope`. To
assign all peaks, the unit of result must become the **observed peak**, with an
assignment that may or may not reference a known target. Nothing in the current
schema can hold "this peak got formula X" when X was discovered rather than
pre-listed.

### 3.1 Proposed persistence (least-invasive)

Keep files as the source of truth for raw peaks; mirror what `MatchIsotope`
already does (denormalize peak fields, key by `sample_peak_id`). Add two tables.

**`PeakAssignmentRun`** - one row per assignment run over a sample (or batch),
storing the engine version + full config (search ranges, heuristics,
reagent/context, ppm tolerances) so runs are reproducible and comparable.
Analogous to peaky's `manifest.json`. `PeakAssignment` rows FK to a run.

**`PeakAssignment`** - one row per observed peak in that run:

| column | meaning |
| --- | --- |
| `sample_item_id`, `sample_peak_id` | peak identity (FK + within-file id) |
| `sample_peak_mz` / `_intensity` / `_tof` | denormalized peak fields (as `MatchIsotope`) |
| `role` | `M0` / `iso_child` / `reagent` / `artifact` / `unassigned` |
| `assigned_formula` | committed neutral formula |
| `ion_formula`, `ionization_mechanism_id`, `isotope_label` | adduct + M0/M+1... |
| `source` | `database` / `untargeted` / `manual` / `reagent` / `artifact` - which decision produced the row: the known-library stage, the untargeted stage, a person, or the reagent or artifact pre-pass that claimed the peak before the stages ran |
| `fit_score`, `mz_error_ppm`, `abundance_error` | evidence (`fit_score` = the fit-quality measurement, [`fit_score.md`](../../libraries/tools/docs/fit_score.md)) |
| `tier` | `assigned` / `candidate` / `below_assignability` / `unassigned` |
| `target_compound_id`, `target_ion_id` (nullable) | set when the winner came from the known library |
| `owner_peak_assignment_id` (nullable) | an `iso_child` points at its `M0` |
| `alternatives` (JSON) | runner-up formulas + scores (a manual override pushes the winner it displaced onto the head of this list, so promoting that entry back is the undo) |
| `provenance` (JSON) | per-peak config/notes; on a curated row a `manual` block recording who overrode it, when, and everything the row said before |

This yields a direct query - "every peak in sample X and its formula and
confidence" - without importing raw peak rows into Postgres. Crucially, the
nullable `target_compound_id` / `target_ion_id` is how **targeted analysis
becomes a view over peak assignments** rather than a separate subsystem: a
targeted result is just a peak assignment whose winner came from the curated
library.

`source: manual` is a peer of the two stages rather than a flag beside them: it
says which decision produced the row, and on a curated row that decision was a
person's. Being one of the values the type allows (five, with the two
pre-passes' `reagent` and `artifact`) is what makes an override filterable in
the ledger and legal in an imported run, instead of special-cased state that
every reader has to learn about separately. The override is **run-scoped** - a
later run over that sample rebuilds its ledger and supersedes it - so the
durable record of a human judgement is a verification, which is keyed on the
peak rather than on a run.

### 3.2 Two-stage engine (database-first, then untargeted)

**Stage A - database / known.** Match every peak against the union of known
isotopologues (the existing target library, optionally plus a curated "known
compositions" reference set). That reference set is
`mascope_reference.known.iter_known_compositions` (PR #1633): the active reference
mirror's unique neutral formulas with their identities, bounded by the Stage A window
([public_database_integration.md](public_database_integration.md) Phase 3). The existing matcher already produces, per known
isotope, the `sample_peak_id` it hit and the score, so Stage A is mostly *reuse
`compute_match_isotopes` + invert the result* (group by `sample_peak_id`, pick
the best-scoring owner) and write `PeakAssignment` rows with `source=database`.

**Stage B - untargeted.** For peaks Stage A left unexplained, run
`mascope_tools.assign_compositions` (or `find_compositions` +
`match_isotopic_pattern` for finer control) to enumerate candidates, filter by
chemistry/context, score the isotope envelope, and pick an owner. The winners
are then measured again as ions through the Stage A chain, and it is that fit
they are tiered on. Persist winners + `alternatives` + tier.

**Global arbitration** (the genuinely new logic). Targeted matching never needed
"who owns this peak" because targets were curated. Untargeted assignment produces
many candidates per peak and many peaks per envelope, so it needs a global
single-owner-per-peak pass with isotope children attributed to their owner - this
is peaky's ledger invariant. The arbitration pass and the **confidence tiers**
(a richer replacement for `match_category` 0/1/2) are built once and reused
across both stages.

---

## 4. Phased implementation plan

Each phase is intended to land independently and leave the system shippable.

### Phase 0 - Foundations
- Add `PeakAssignmentRun` + `PeakAssignment` tables and an Alembic migration
  ([alembic/versions](../../server/backend/alembic/versions)).
- Peak identity = `(sample_item_id, sample_peak_id)` with denormalized
  mz/intensity/tof.
- Read API/endpoint: "peaks-with-assignments per sample." No assignment logic
  yet - just the schema and the read model.

### Phase 1 - Stage A (database-first)
- Build the "known isotope" set from the existing target library.
- Run the existing matcher peak-centrically; add the inversion/arbitration-to-peak
  step; persist `source=database` assignments.
- Background task + endpoint mirroring `rematch_sample`
  ([match_controller.py](../../server/backend/src/mascope_backend/api/controllers/match/match_controller.py)).

### Phase 2 - Stage B (untargeted)
- Wire `assign_compositions` for the unassigned remainder.
- Surface heuristic / context / reagent config (reuse peaky's context presets).
- Persist candidates + tiers; arbitrate Stage A vs Stage B ownership.

### Phase 3 - Arbitration & confidence
- Global single-owner-per-peak; isotope-child attribution.
- Tiers (assigned / candidate / below-assignability / unassigned),
  alternatives, mass-degeneracy notes.
- Harvest peaky's `assignment/*` logic (arbitration, tiers, degeneracy,
  offset-aware calibration) into a backend module. The **science-based design + phased
  plan** for this layer (evidence layers, Schymanski/MSI levels, target-decoy
  calibration, references) is [`assignment_confidence.md`](assignment_confidence.md).

### Phase 4 - Batch level
- Cross-sample / time merge, homologous-series (GKA) detection, Van Krevelen,
  reporting - harvest peaky's `batch/*` and `reporting/*`.

### Phase 5 - Productization
- UI + CLI surfaces.
- Performance: a sample can carry thousands of peaks and enumeration cost is the
  scaling risk - cache, bound search ranges, reuse peaky's pruning.
- Reproducibility / versioning via `PeakAssignmentRun`.
- Fold the legacy targeted workflow in as a curated view over peak assignments.

---

## 5. Key design decisions

These are the forks that shape the work. Current recommendations are recorded so
the plan is actionable; revisit as phases land.

### 5.1 Coexist vs. replace targeted

*Decided: coexist, and enforced by a flag.*
Peak-centric assignment becomes the substrate; targeted analysis becomes a
filtered view (`target_compound_id IS NOT NULL`). Targeted alarms/collections
keep working and are not rewritten up front.

The whole feature sits behind `peak_assignment` in the
runtime `[meta]` config — **off by default**, and set to true by a deployment
that opts in (env override `MASCOPE_PEAK_ASSIGNMENT`). Backend
reads it via `peak_assignment_enabled()`
([config.py](../../server/backend/src/mascope_backend/api/new/peak_assignments/config.py)),
frontend via `runtime.meta`
([features.js](../../server/frontend/src/lib/features.js)) — one switch, both
sides. This exists because "coexist" is easy to claim and easy to lose: three
parts of the first iteration changed behaviour for users who never opened the
feature, and are now gated on it:

- assignment ran on **every sample ingest** - at first creating a run per sample
  (`auto_assign_sample_peaks`); since the batch-primary epic (1.8.0) ingest folds the
  sample into the batch ledger without a run, `peak_assignment_ingest_ledger = "batch"`
  ([peak_assignment_batch_primary.md](peak_assignment_batch_primary.md) §5.1);
- the on-demand composition search was rescored to fit/tier/plausibility,
  bypassing the `MASCOPE_MATCH_SCORE_VERSION` switch meant to keep legacy
  scoring intact (`api/new/cheminfo`);
- `rule_senior` went from a no-op placeholder to a real filter, silently
  narrowing that same search's results — now opt-in via
  `HeuristicFilterConfig.use_senior`, which Stage B sets and the legacy
  search does not.

The Sample-view rework is gated the same way, so with the flag off the UI is
the pre-feature layout (see
[peak_assignment_frontend.md](peak_assignment_frontend.md)).

**On the API, the flag gates the writes.** The read routes stay open
regardless — ledgers written while the feature was on remain inspectable after
opting out — but the write routes (assign, verify, curate,
recalibrate, import) return 403 via `require_peak_assignment_enabled`
([routes.py](../../server/backend/src/mascope_backend/api/new/peak_assignments/routes.py))
while the flag is off. The first iteration left every route open so the engine
could be exercised without opting in; the honest reading was that "nothing
changes until someone opts in" held for the UI and for ingest but not for the
API — any workspace editor could accumulate a complete per-peak ledger on a
deployment that never opted in. Tests exercise the writes by setting the
`MASCOPE_PEAK_ASSIGNMENT` env override, which removed the testability argument
for keeping them open. Operators see the posture in the `peak_assignment`
comment in `base.mascope.toml`, next to the switch itself; the retention prune
that reclaims ledger rows is a manual maintenance script either way (§7).

### 5.2 Peaky: harvest vs. depend-on vs. reimplement

*Recommend harvest.* Build
on `mascope_tools.assign_compositions` as the spine and pull peaky's
hard-won parts (arbitration, tiers, degeneracy, calibration, reagent contexts)
into the backend incrementally. Peaky stays the reference and research surface;
the app takes no runtime dependency on prototype-grade, file-oriented code.

### 5.3 Peak persistence

*Recommend keep files as source of truth* and denormalize
peak fields onto `PeakAssignment` exactly as `MatchIsotope` already does -
avoiding a heavy peak-table import.

---

### 5.4 Convergence: the fold, not a scorer flip

*Decided 2026-10-27 (decision D2 of
[`ux_review_2026_10.md`](ux_review_2026_10.md) §4.4, MAS-162): the targeted
workflow converges on the peak-centric path by the fold of §5.1 - a target
match becomes a Stage A ledger row - and not by re-scoring the legacy pipeline
in place.*

A target ion is scored twice today. The legacy matcher aggregates its
per-isotopologue `abundance_term * mz_term` into the ion's `match_score` and
cuts `match_category` off it at the 0.7/0.8 bands of
[params.py](../../libraries/match/src/mascope_match/params.py); the engine's
Stage A runs the same `compute_match_isotopes` and `apply_match_params` gating
and then scores the ion with `ion_score_v2`, the fit score
([fit_score.md](../../libraries/tools/docs/fit_score.md)), at the sample's
fitted mass width. The legacy path can already be scored with the fit -
`MASCOPE_MATCH_SCORE_VERSION=2`
([match_score_v2.py](../../server/backend/src/mascope_backend/api/controllers/match/lib/match_score_v2.py)),
with the lower bands `params.py` keeps for it - so flipping it is cheap to
switch on, and was considered as the convergence. It is not, for four reasons,
each of them work the fold deletes:

- **Stored scores stay on the v1 scale.** `match_ion`, `match_compound`,
  `match_collection` and `match_sample` persist `match_score`; nothing
  re-aggregates them but a rematch of every batch, so a flipped deployment
  mixes the two scales until it has done one.
- **Per-ion thresholds outrank the version.** `TargetIon.filter_params`
  carries the probable/possible thresholds a user set per instrument against
  v1 numbers, and `set_ions_match_category`
  ([match_aggregate.py](../../server/backend/src/mascope_backend/api/controllers/match/lib/match_aggregate.py))
  lets them win over the version-aware defaults - v1 cutoffs over v2 scores,
  silently.
- **The frontend's bands do not know the version.** `MatchParams` defaults
  to 0.7/0.8 whatever the switch says; the match-parameter drawer seeds from
  those defaults and `uiCategory` in
  [params.js](../../server/frontend/src/stores/data/modules/match/params.js)
  recomputes the category client-side from them.
- **A tier is not a re-banded category.** The tier reads evidence, `fit x
  plausibility` (`tier_for_evidence`), after the mass gate, the cross-channel
  pass and the rival rule, and records `tier_reasons`; none of that exists in
  the legacy aggregator. Giving the Match tab a tier means running Stage A and
  the tiering pass over its targets, which is the fold.

The path:

1. **Once peak assignment is on by default** (MAS-80, after the parity
   gate, MAS-1118) the targeted surfaces read the ledger: a target match is the
   ledger row with `target_compound_id IS NOT NULL`, showing `fit_score` and
   the tier. `match_category` survives as a mapping - assigned 2, candidate 1,
   otherwise 0 - wherever the SDK and the batch spreadsheet still need it. A
   level for the classic Match compounds sheet and claims on match ions wait
   for this step (MAS-361, MAS-362), as they were decided to.
2. **The aggregation stops being written.** `match_isotope` stays, as the
   Stage A frame it already is; the ion, compound, collection and sample
   aggregates and the Match tab go in the release after step 1, once the
   match-parameter drawer and *Rate Match* have a home in the assignment
   layout ([peak_assignment_frontend.md](peak_assignment_frontend.md),
   "Retirement path"). Which release that is is set when MAS-80 has one.
3. **Deployments with the flag off keep v1 unchanged.** The switch stays as
   the A/B instrument and nothing else; its default is not flipped, and the
   user docs keep describing v1 until step 2 removes it.
4. **The legacy path is frozen meanwhile**: correctness fixes only, no medium
   work on the targeted view. MAS-83 confirmed this on 2026-11-22: frozen
   now, retired by step 2. Ten of the legacy path's open GitHub issues were
   closed as not planned that day. Its four correctness bugs stay open
   (#1093, #1160, #1317, #1969), and so does the one that concerns what
   survives: matching parameters per instrument (#1191), since 2026-12-01 a
   question of MAS-1114's design step. The other, the collection type
   constraint (#1491), was closed that day: the case it named had shipped
   in v1.0.0. The removal is MAS-1115, behind MAS-80 and behind
   MAS-1114, which gives the match-parameter drawer and *Rate Match* their
   home first.

What the fold changes for a targeted user, accepted here: a curated target
whose envelope fits can sit at *candidate* when an untargeted rival lies
inside the mass width (step 2.5f of the
[assignment quality plan](assignment_quality_plan.md)), where the matcher
called it *probable*. The rival is named in the reasons, and a verification
verdict overrides the tier.

## 6. Scope summary

Most of the chemistry already exists in `mascope_tools.composition` and is
proven out in peaky. The genuinely new engineering is:

- the two new tables + migration (Phase 0),
- the peak-centric **inversion** of Stage A (Phase 1),
- the global **ownership + tier arbitration** (Phase 3).

Everything else is wiring existing engines into a persisted, queryable,
reproducible result and progressively harvesting peaky's assignment quality
logic into the backend.

## 7. Operating the engine

The design above says what a run computes. This is what running it costs and
how that is bounded - the parts that are easy to leave implicit and expensive to
discover later.

**A run's size is the sample's peak count, not its assignment count.** The
ledger is deliberately complete: unexplained peaks are persisted as `unassigned`
rows rather than omitted, so one run writes one row per observed peak. Runs are
never superseded automatically either, so re-assigning a sample n times leaves
n full ledgers. `db/admin/peak_assignments/prune_runs.py` (exposed as the
`prune_peak_assignment_runs` maintenance script) reclaims them: newest few
completed runs per sample kept, the rest and stale failures dropped, cascading
to their rows. On a provisioned deployment `mascope-assignment-prune.timer`
runs it nightly (enabled by default, policy in `/etc/mascope/prune.env`);
elsewhere it is manual - see `docs/maintaining.md`.

**Batch cost is per-sample cost times N**, which is why there is no batch-wide
run any more: the batch-wide assignment run (`peak_assignments/batch.py`) was
retired in the batch-primary epic (PR #2049, 1.8.0). A batch is assigned by
folding each sample into the batch ledger at ingest, Stage A only and without a
per-sample run, and the untargeted stage runs once per batch peak on request
(*Search untargeted*), not once per sample
([peak_assignment_batch_primary.md](peak_assignment_batch_primary.md) §5.1,
§5.3); *Rebuild batch ledger* folds every sample of a batch that predates the
ledger or was imported. Ingest still skips samples the engine cannot usefully
assign - blank ones, and ones whose m/z calibration is unverified.

**Admission control.** Background work runs on the API worker's event loop, so a
run competes with interactive requests for the same connection pool. A run holds
an admission slot for its duration, and a second run for the same sample is
refused (409, naming the run in flight) instead of being queued silently behind
a multi-minute one. The in-process
guards bound one worker; a session-level Postgres advisory-lock claim
(`admission.py`) extends the same refusal across processes, held on a
dedicated connection for the run's duration and released by Postgres itself
if the process dies. Full cancellation and resume would still need run state
in the database beyond the per-sample run rows.

**Loading the reference mirror on a server.** Stage A also matches against the
reference mirror, which is empty until someone loads it (the engine degrades to the
curated target library alone, so this is optional, not a prerequisite). Note how it
is loaded, because the obvious answer is wrong: `mascope reference ...` is
registered only when the CLI runs from a source checkout
([main.py](../../tooling/cli/src/mascope_cli/main.py) gates it on
`source_checkout()`), because it pulls the chemistry dependencies deliberately kept
out of the lightweight operator CLI. **Reinstalling the CLI on a wheel-installed
server will therefore never expose `mascope reference`** — it is a developer command
by construction, not a packaging oversight. The backend image already ships those
dependencies, so a deployment runs the identical versioned ingest inside the backend
container:

```sh
docker compose exec backend \
    python -m mascope_backend.db.scripts.reference_sync \
    custom /data/list.csv --name my-list --version 2024
```

`mascope prod db script run <script>` is the general in-container script runner, but
it forwards no arguments to the module, so it fits the argument-free scripts
(`seed_reference_demo`, `prune_peak_assignment_runs`) and not `reference_sync`. Full
walkthrough, including authoring a custom list: the user guide
[Reference compound lists](../user/guides/reference-lists.md).

**Interrupted runs.** A run is created `running` and finalized by the engine's
own success and failure paths, neither of which survives the process dying - and
`CancelledError` is a `BaseException`, so it bypasses the `except Exception`
finalizer too. `reset_running_peak_assignment_runs` reconciles those at startup; what an
operator sees of it is under "Interrupted runs" in
[maintaining.md](../maintaining.md#reclaiming-assignment-runs).
It is deliberately best-effort: it operates on a table a recent migration added,
so on a database not yet upgraded to this head it must warn and continue rather
than take the server down with it.

## 8. Where the code sits: the package's layers

The backend's `api/new/peak_assignments` package is layered, lowest first, as its
`__init__.py` docstring states (MAS-1079). A module imports only from its own
layer or a lower one, and only at its top: no module imports another of the
package inside a function, and no two modules import each other, however far
round. `tooling/structure.py check` holds the second half in CI (no import cycle,
no import of the package inside a function); the layer order itself is this list
and the docstring's, which a review reads. The same check keeps the three parts of
`assignment_levels.md` apart: the modules of the facts, of the identification level
and of the disposition (the tiering pass) are named in its `SIDES`, and a module of
the level that imports one of the disposition, one of the disposition that imports
one of the level, or one of the facts that imports either, fails it.

1. **Records and config:** `tiers`, `config`, `schemas`, `claims`, `peak_ids`,
   `profiles`, `row_terms` (a row's roles, sources and provenance keys),
   `run_config` (what a run records on its row), `listing`, `target_listing`,
   `admission`, `calibration_store`; and the batch ledger's records:
   `batch_peak_terms`, `batch_marks`, `batch_stage_records`,
   `batch_persistence` and, on top of those four and re-exporting them,
   `batch_peaks` (the consensus); `batch_blend`, `batch_lock` and
   `batch_staleness` (the stage names, their states and the marks that make
   them stale).
2. **Inputs:** `sample_inputs` (a sample's peaks, resolving power and known
   isotopes), `sample_mechanisms`, `profile_preview`.
3. **Stages:** `engine` (Stage A's inversion) and, below it and re-exported
   by it, lowest first, `row_sources` (where a row came from), `run_snapshot`
   (the sample's mass accuracy and what a run records of its scoring), and
   beside each other `second_channel` (a reading's tier and the second
   channel's rule and cap), `fit_scoring` and `list_election` (a row's rivals
   and readings, and the election on the lists' peaks); `untargeted_rows`,
   `partner_gate`; the facts, what was measured on a row's peak with no
   verdict, which the tiering pass and the identification level read and
   which import neither (MAS-1650), lowest first `peak_facts` (the record,
   its keys, and the one fallback to an older row's tier reasons), then
   `line_reading` (one line read) and `line_facts` (a row's predicted
   envelope, the lines asked of it and what they came to), then
   `peak_separation` (whether the instrument separated a row's peak),
   `rival_tests` (each rival of a row and the test that put it out),
   `calibrated_window` (a sample's calibrated window, its batch's pooled
   core and run window, and a row's or a batch peak's place in them,
   MAS-1697), `name_universe` (the compounds the reference sources know
   for a row's neutral formula, by role), `split_facts` (the
   decompositions of a row's ion, MAS-1702), `fluorine_facts` (a row's
   fluorine and CF2 ladder, and a pair's evidence over its samples),
   `amine_facts` (what the amine gate and the NH4 admissibility rule read
   of a uronium run's `[M+NH4]+` readings, MAS-1703) and
   `level_competitors` (the level space, a row's and a batch peak's
   competitors in its window, and a row's own-line opening, MAS-1698),
   `series_facts` (a batch peak's CH2 and CF2 chains, their anchors and
   the series test of its competitors, MAS-1705),
   `isotope_line_facts` (a row's isotope lines in its sample and its
   competitors', and peaky's tests a, b, c and k over a row's sample and a
   batch peak's samples, MAS-1699; a row's 13C gate, MAS-1700),
   `series_line_facts` (a batch peak's lines read along the batch's series,
   judged by the run's band per line and S/N, and its 13C carbon range,
   recorded by the level stage, MAS-1700), and
   beside them `batch_vetoes` (a batch peak's isotope vetoes and its 13C
   carbon count, read by "Read batch checks", MAS-1701), `route_facts`
   (a batch peak's two routes against the run's bar, read by "Read
   co-variation", MAS-1704) and `tof_facts` (a run's instrument class, and
   a TOF batch's axis, carry-over probe and each batch peak's TOF facts,
   recorded by the level stage, MAS-1709);
   `tiering` (the tiering pass, the engine's disposition) and, below it and
   re-exported by it, lowest first, `tier_reasons` (the reasons' names and
   how one cites a fact), then beside each other `shape_caps` (the
   formula-shape caps), `envelope_rules` (the neighbour and claim rules) and
   `absent_line` (the absent-line rule); `mass_gate`,
   `envelope_claims`, `envelope_fit`,
   `cross_channel`, `identification_level`, `reagent_pass`, `artifact_pass`, `prepasses`,
   `stage_a_pass`, `halogen_twins`, `decoy`, `seeded_scoring`,
   `alternatives_scoring`, `derived_evidence`, `fold_view`, `known_species`;
   and `model_readers`, the recorded measurement model's reader, which sits with
   the stages because where no run recorded a model it reads the reagent lines'
   offset again through the reagent pass.
4. **The pipeline:** `pipeline` (the stage list's runner, and its score,
   refit, judge, cap, level and persist stages) and, below it and re-exported
   by it, lowest first, `run_context` (the stages, the paths, the batch's
   declared inputs and the pass every stage fills), then beside each other
   `stage_resolve` (the resolve and claim stages) and `stage_elect` (the elect
   stage), `stage_a_reads` (Stage A's assignments and the neighbour reads a
   thin file's envelope is pooled from, which run the resolve and claim stages
   on each neighbour) and `stage_propose` (the propose stage); `judging_loop`,
   and what a run reads of its batch: `batch_decisions`, `batch_lines`.
5. **The batch:** the ledger's fold and runs (`batch_peaks_controller`,
   `batch_runs`, `batch_fold`), its stages (`batch_water_ladder`,
   `batch_known_species`, `batch_untargeted` (the untargeted search) and,
   below it and re-exported by it, lowest first, `batch_search_plan` (which
   anchors are searched, the readings and their merge across samples) and
   `batch_propagation` (a decision measured on the anchor's other members,
   which *Detect series*, a pin and an import run too),
   `batch_merged_isotopologues`, `batch_isotopologues`, `batch_series`,
   `batch_coherence`, `continuity`, `batch_checks`, `batch_rejudge`,
   `batch_window`, the batch's calibrated windows, a fact the level stage
   records before it states the levels, as it does `tof_facts`' record) and their orchestrator, `batch_stages`,
   which imports every stage and is imported by none of them: what the stages
   share with it sits in `batch_staleness`, below both. Beside them,
   `batch_groups` (the rows a reading spans), which no stage reads and
   `batch_series` re-exports.
6. **Entry points:** the run's lifecycle (`service`), curation (`curation`,
   `batch_curation`, `batch_peak_verification`), imports (`import_service`,
   `import_validation`, `batch_import`) and an instrument's recalibration
   (`recalibration`).
7. **Reads for the API, and the routes:** `ledger_reads`, `verification`,
   `verification_queue`, `batch_assignment_status`, `batch_peaks_records`,
   `batch_export`, `sample_status`, `visualization`, `routes`,
   `batch_peaks_routes`.

Where a lower layer has to reach an upper one it is handed the callable rather
than importing it: the stage list ends in a keep stage its caller passes in
(`service.keep_run` for a run, `batch_fold.keep_fold` for the ingest fold), and
the batch's rebuild walk, which folds a sample with no run through the stage
list, lives with the fold in `batch_fold`.
