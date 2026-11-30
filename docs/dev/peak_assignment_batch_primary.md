# Batch-Primary Peak Assignment: the Batch Ledger as the Durable Object — Design Note

- **Status:** built
- **As of:** 2026-11-14
- **Tracked in:** closed; decisions 10.4 and 10.5 are carried inside MAS-321 and MAS-322 ([Assignment quality plan](https://linear.app/ultra-trace/project/assignment-quality-plan-553f4854192c) milestone 4)
- **Supersedes:** `peak_assignment_batch.md` (section 12), `peak_assignment_copy.md` and `peak_assignment_continuity.md` (sections 6.3 and 6.4); all three retired 2026-10-22
- **What:** The batch ledger as the durable assignment object; samples fold in at ingest.

*Ingest-time assignment writes a per-sample ledger for every processed sample, and the
batch ledger (section 12: the batch-peak design this note inverted) is derived from it
afterwards. This note proposes inverting that: the batch ledger becomes the object that is
written and kept, samples fold into it at ingest without a per-sample ledger row, and the
per-sample run becomes an opt-in deep dive. It is motivated by disk, argued from
measurements, and justified by the product shape it produces.*

> **Status: implemented (2026-09-03, extended 2026-09-04)** on `epic/batch-primary-assignment`, one PR per
> step, each merged into the epic when green; the epic is reviewed into `develop` as a
> whole. Tier 1 ([#2029](https://github.com/ultra-trace-systems/mascope/pull/2029)) and
> tier 2 ([#2037](https://github.com/ultra-trace-systems/mascope/pull/2037)) of the
> disk-footprint work shipped first on `develop`. The sections below are the design as
> agreed, with a status blockquote where a step changed a detail of it; the steps:
>
> | Step | What shipped | PR |
> |---|---|---|
> | A | The batch ledger stands on its own: members carry their assignment, the recompute never joins `peak_assignment` (§4.1, §5) | [#2038](https://github.com/ultra-trace-systems/mascope/pull/2038) |
> | B | A Sample view derived from the batch ledger, served through the per-sample routes (§6.1) | [#2039](https://github.com/ultra-trace-systems/mascope/pull/2039) |
> | C | Ingest folds a sample without writing a run, behind `peak_assignment_ingest_ledger` (§5.1) | [#2040](https://github.com/ultra-trace-systems/mascope/pull/2040) |
> | D | The slim batch ledger member, ~0.27 KB per member with indexes (§4.2, §7) | [#2041](https://github.com/ultra-trace-systems/mascope/pull/2041) |
> | - | `batch` becomes the default ingest ledger | [#2042](https://github.com/ultra-trace-systems/mascope/pull/2042) |
> | E | The untargeted search once per batch peak, propagated to the members by measurement (§5.3) | [#2043](https://github.com/ultra-trace-systems/mascope/pull/2043) |
> | F | One verdict per species at the batch peak, overlaying the samples (§6.3) | [#2047](https://github.com/ultra-trace-systems/mascope/pull/2047) |
> | G | Curate a species for the whole batch from a derived row's inspector (§6.3) | [#2048](https://github.com/ultra-trace-systems/mascope/pull/2048) |
> | H | *Rebuild batch ledger* folds every sample; the assignment copy and the batch-wide run are retired (§6.4) | [#2049](https://github.com/ultra-trace-systems/mascope/pull/2049) |
> | I | The ledger in the SDK (`load_batch_ledger`, `batch_peaks`) and as a CSV export | [#2050](https://github.com/ultra-trace-systems/mascope/pull/2050) |
> | J | *Search untargeted* asks for its parameters first, in the per-sample launcher's dialog | [#2055](https://github.com/ultra-trace-systems/mascope/pull/2055) |
> | K | Batch runs: one record per batch-level operation, the outgoing run's ledger kept as a compact snapshot, a run selector at batch level (§6.5) | [#2056](https://github.com/ultra-trace-systems/mascope/pull/2056) |
> | L | An external engine's batch-level result imported as a batch run, matched by m/z and measured against every member (§6.6) | [#2057](https://github.com/ultra-trace-systems/mascope/pull/2057) |
> | M | The inspector measures a derived row's family on demand (§5.4), and every export names its file safely | [#2059](https://github.com/ultra-trace-systems/mascope/pull/2059) |
> | N | A ledger row jumps to the brightest sample with the peak focused (the chart's click-through, shared), and the sample browser shows each sample's assignment status | [#2060](https://github.com/ultra-trace-systems/mascope/pull/2060) |
> | O | The sample ledger's verdict cell records a verdict in place, scrolls the focused row into view, and plots a row's species in the batch chart (run rows carry their batch peak on read) | [#2062](https://github.com/ultra-trace-systems/mascope/pull/2062) |
> | P | Sample-ledger polish: the chart cell leads the row, the verdict cell keeps the row's height, and the auto-scroll reaches the scroller in a production build | [#2063](https://github.com/ultra-trace-systems/mascope/pull/2063) |
> | Q | Each ledger keeps its sort across the switch between them (and a reload); the batch ledger's headers explain their columns on hover; the inspector keeps its confidence and P(correct) rows (and the isotopologue table for a lone M0) for a sample served from the ledger; the sample, ion and peak tables reach their scroller the same production-safe way | [#2064](https://github.com/ultra-trace-systems/mascope/pull/2064) |
> | R | The sample browser's status badge is a column of its own after the sample name, and column reordering works (a key per column, the fixed-column offset, the table's private order cleared); a ledger-served peak's isotopologue abundances are fractions of the M0 | [#2065](https://github.com/ultra-trace-systems/mascope/pull/2065) |
> | S | The on-demand measurement reads like an isotope table: labels from the monoisotopic peak, abundances as fractions of the most abundant isotopologue, and a *main peak* note (naming the nearest prediction) instead of a false "not measured" when nothing paired with the family's main peak | [#2067](https://github.com/ultra-trace-systems/mascope/pull/2067) |
> | T | One vocabulary: the engine's M0 - the family head that carries the assignment, the reference the labels count from, the ledger owner - is the monoisotopic isotopologue rather than the most abundant one, and the inspector reads a run's abundances as fractions of the family's tallest member | [#2069](https://github.com/ultra-trace-systems/mascope/pull/2069) |
>
> Not done, by design: §5.4 (per-sample evidence on demand) and the columnar membership of
> §8 stay in reserve. Decisions marked **[settled]** were on record in earlier design docs;
> **[open]** items carried a recommendation, and the status blockquotes say how each
> resolved. Numbers are measured unless marked *estimate*.

---

## 1. The problem: ingest-time growth

With peak assignment on, every processed sample is assigned at ingest
([`auto_assign_sample_peaks`](../../server/backend/src/mascope_backend/api/new/peak_assignments/service.py),
`service.py:1666`): a Stage-A run writes one `peak_assignment` row per detected peak, and
the fold writes one `batch_peak_occurrence` per peak. Both are permanent — a sample's ingest
run is its only run until someone re-assigns it, so the nightly prune, which trims re-runs,
never reclaims it.

Measured on two ledgers on the shared dev Postgres (after `VACUUM FULL`, so these are the
true row shapes; live tables sit 10-20 % above them):

| table | ledger | bytes per row, compacted / live |
| --- | --- | --- |
| `peak_assignment` | Stage A+B, 161 samples, 213k rows, 37 % assigned | 545 / 630 |
| `peak_assignment` | Stage-A-style, 32 samples, 29k rows, 19 % assigned | 492 / 624 |
| `batch_peak_occurrence` | the same 32-sample batch, 29k rows | 398 / 601 (289 after #2029's natural key) |
| `batch_peak` | 1,699 anchors | 408 |

So **about 1 KB per detected peak per sample, live**, before #2029, and about 0.84 KB after
it. A typical sample holds 1,300-3,000 peaks (fleet medians), instrument means run
1,900-7,700, and the tail is heavy: one instrument averages ~42k peaks per sample and the
largest single sample found holds ~500k. That is 2-8 MB of database per typical sample —
about as much as, or more than, the raw data the sample brings.

Where the bytes go:

- **60-81 % of ledger rows are `unassigned` placeholders** (168 B tuple + ~195 B of index
  each), and each is folded into a second placeholder, the occurrence. Roughly three
  quarters of an ingest-time ledger records that a peak exists, which the peak file already
  records.
- **`alternatives` + `provenance` JSON are 42 % of the ledger heap** — mostly key names,
  run-constant calibration metadata repeated on every row, and every isotopologue row
  carrying its owner's alternatives verbatim.
- **Indexes were 36-50 % of both tables** (part of what #2029 trimmed).

The fleet acquires roughly 80k samples a month. At today's row shape that is
**210-350 GB of database growth a month fleet-wide**. Three high-throughput deployments
(15-30k samples a month each) would add 30-75 GB a month against 0.6-1.2 TB of free
database volume, and on one of them the database shares the operating-system volume while
the large volume holds only the filestore. #2029's `peak_assignment_on_ingest = false` is
the emergency brake for those; it keeps the feature but gives up the promise that every
sample is assigned as it arrives.

### What #2029 did and did not fix

#2029 is hygiene: redundant and mostly-NULL indexes trimmed, the occurrence keyed by
(batch peak, sample), the consensus written only when it changed, the deferred backfill
recompute scoped to the anchors the folds touched (follow-up `c105da2b2`), and the two
ingest guards. **-16 % per peak.** Tier 2 of the same assessment (a JSON diet, -10 % more)
is worth doing but changes nothing structural. Tier 3 — not materializing placeholder rows —
was called the only order-of-magnitude lever. This note is tier 3 examined properly, and
it turns out that "drop the placeholders" is the wrong way to take it (§2).

---

## 2. What the data says about the batch ledger

The batch ledger's shape decides what a batch-primary design can save. Measured 2026-09-03
on the 32-sample Stage-A-style batch above:

| | measured |
| --- | --- |
| anchors (`batch_peak`) | 1,699 |
| occurrences (`batch_peak_occurrence`) | 28,810 |
| anchors as a share of occurrences | 5.9 % |
| singleton anchors (`n_present = 1`) | 159 — 9 % of anchors, 0.6 % of occurrences |
| anchors present in 20-32 samples | 818, covering 83 % of occurrences |
| anchors with consensus tier `unassigned` | 1,232 — 73 % |
| occurrences with tier `unassigned` | 23,424 — 81 % |
| occurrence tuple, average | 190 B (formula column ~8 B, peak id 20 chars) |

Membership distribution:

| samples present | anchors | occurrences covered |
| --- | --- | --- |
| 1 | 159 | 159 |
| 2 | 226 | 452 |
| 3-4 | 162 | 534 |
| 5-9 | 151 | 1,047 |
| 10-19 | 183 | 2,618 |
| 20-32 | 818 | 24,000 |

Earlier evidence in the batch design doc agrees: on the demo golden table, 80 samples'
14,710 matched peaks fold into 268-349 anchors, and ~90 % of a batch's final anchors already
exist after 10 samples.

Three conclusions:

1. **The unique set is small.** The anchor set is about six percent of the member rows on
   this batch and grows sub-linearly with samples. Anything stored once per anchor instead
   of once per member is a 17x reduction here, and the same factor applies to compute done
   once per anchor.
2. **Membership is dense, not a noise tail.** Half the anchors recur in 20 or more of the
   32 samples and carry 83 % of the occurrences; singletons are 9 % of anchors. Membership
   is the batch overview's data — it is what a trace is drawn from — and it cannot be
   dropped. It has to be made cheap.
3. **Most recurring species are unassigned.** 73 % of anchors carry no formula, and they
   recur. The settled rule that an unassigned anchor is a first-class, drawable trace
   (§12.1) is right, and it rules out
   the naive tier 3: "no occurrences for unassigned peaks" measures -80 % of occurrences
   precisely because it deletes the trend data of most recurring species in the batch.

---

## 3. The core change

Today the fold reads the run:

```
ingest:  process -> match -> Stage A run (peak_assignment, one row per peak)
                          -> fold (one occurrence per peak; consensus on the anchor)
durable: per-sample ledger (assignment + evidence + placeholders)  +  batch ledger (derived)
```

Proposed — the assignment lives on the anchor, the sample contributes membership:

```
ingest:  process -> match -> Stage A in memory
                          -> fold: snap peaks to anchors, write slim member rows,
                                   annotate the anchor from real member spectra
durable: batch ledger (anchor = identity + annotation + curation; member = slim membership)
opt-in:  per-sample run (deep dive, import, copy) - unchanged tables, retained by the prune
```

Three principles:

- **The anchor owns the annotation.** Formula, ion formula, mechanism, candidate list,
  provenance, calibrated probability, verification and manual curation live on the batch
  peak. Today they are consensus copies of per-sample rows; they become the record.
- **Membership is slim and complete.** Every detected peak of every sample still folds in —
  the "assign all samples, omit nothing" principle stands — but a member row carries only
  what a trace point and an agreement vote need.
- **Per-sample runs are opt-in.** The full per-sample ledger — alternatives per peak,
  per-sample provenance, run config — stays exactly as it is for an explicit run, for an
  import through the SDK, and for a copy. It is retained by the existing prune. It is no
  longer written at ingest.

The scientific constraint is unchanged. The batch design doc's settled rule is that a fit
score needs a real per-sample isotope envelope and SNR, so a *synthetic consensus spectrum*
must never be scored. Nothing here scores one. Stage A still runs per sample at ingest (it
reuses the matcher that already ran for the sample and is cheap), so every member gets a
real per-sample fit and tier; what changes is that the result is stored on the anchor and
the member rather than as a ledger row. Stage B, the expensive stage, runs once per anchor
on a *real* member's spectrum (§5.3).

What it buys beyond disk:

- **Curate once per batch.** An override or a verdict on the anchor covers every sample
  the species was seen in. The copy feature exists to approximate exactly this today.
- **Identity survives peak recomputes.** Anchors are m/z identities. Per-sample rows go
  inert when a sample's peak ids change
  ([#2025](https://github.com/ultra-trace-systems/mascope/issues/2025)).
- **Untargeted assignment becomes affordable.** Stage B is off for batches today because
  its cost multiplies by the sample count; per anchor it is bounded by the unassigned
  anchor count (§5.3).
- **It is the batch design doc's own logic, one step further.** Identity is m/z and formula
  is annotation there already; making the anchor the owner of the annotation is the
  consequence.

---

## 4. Data model

### 4.1 `batch_peak` gains the annotation

| column | today | proposed |
| --- | --- | --- |
| `consensus_formula`, `consensus_ion_formula`, `ionization_mechanism_id`, `consensus_tier`, `best_fit_score`, `support_fraction`, `n_present`, `is_ambiguous`, `max_intensity`, `isotopologue_of` | consensus of per-sample rows | unchanged in meaning; the vote runs over member rows (§4.2) |
| `alternatives` | runner-up consensus formulas | the anchor's **candidate list**, index 0 = the winner: `[{formula, ion_formula, ionization_mechanism_id, plausibility, fit_score, source, target_compound_id?, target_ion_id?}]`. Member rows reference candidates by index |
| `provenance` | vote statistics | plus what a per-sample row carried: `score_version`, `calibration`, `evidence`, `n_candidates`, `is_tie`, `p_correct`, `reference_identities` — once per anchor, not once per member |
| `source` (new) | — | `database` / `untargeted` / `manual` for the winner, as on a ledger row |
| `representative_sample_item_id`, `representative_sample_peak_id` (new) | — | the member whose real spectrum scored the winner (§5.2); what the inspector opens |
| per-batch fold record (new, see open decision 2) | — | the equivalent of `PeakAssignmentRun.config`: engine version, tier bands, search ranges, reference-licence gate — one per batch and ionization mode, not one per sample |

Curation and verification move here too (§6.3).

### 4.2 `batch_peak_occurrence` becomes slim

> *Status:* the new member fields (`candidate`, `role`, `owner_batch_peak_id`, `p_correct`) and
> the anchor's `candidates` registry shipped as the first implementation step (migration
> `c4d2e8a1b7f3`). The slim row itself shipped as the fourth (migration `e7b1c9d4a2f6`): tier
> and role as `smallint` codes, `real` for intensity, fit and P(correct), `mz_delta_ppm` in
> place of the absolute m/z, no formula copy, and a partial index on `peak_assignment_id`.
> `p_correct` stays per member (single precision) rather than moving to the anchor: the
> derived Sample view shows a per-sample probability. Curation and verification on the
> anchor are still open. Measured on the 32-sample batch, run-linked members: tuple 165 -> 136 B,
> 303 -> 274 B per member with indexes; a member folded without a run is about 200 B.

| column | today | proposed |
| --- | --- | --- |
| `batch_peak_id`, `sample_item_id` | primary key (since #2029) | unchanged |
| `sample_peak_id` | `String(20)` | unchanged — the way back to the peak file |
| `peak_assignment_id` | FK to the ledger row, indexed | NULL for a fold-at-ingest member and set only by an explicit or imported run (§6.4); keep the column, index it partially (`WHERE ... IS NOT NULL`) |
| `sample_peak_mz` | float8 | `mz_delta_ppm` float4 — the member's offset from the anchor after the per-sample correction, which is what jitter/QC uses; the absolute m/z is `anchor.mz * (1 + delta/1e6)` |
| `intensity` | float8 | float4 — the chart y-value, drawn in single precision anyway |
| `tier` | `String(24)` | small integer code (the four tiers plus `unassigned`) |
| `fit_score` | float8 | float4 |
| `assigned_formula` | `String(256)` | `candidate` small integer — index into the anchor's candidate list; 0 = agrees with the winner, NULL = unassigned in this sample |
| `role`, `owner_batch_peak_id` (new) | on the ledger row | the family link as this member observed it, so `isotopologue_of` no longer needs the ledger |
| `level`, `level_by`, `level_evidence`, `level_lift` (2026-11-30) | on the ledger row | see the status note below |
| `p_correct` | in ledger provenance | not per member — the anchor's calibrated probability is the record (§5.2) |

> *Status (2026-11-30, MAS-1343, decided in MAS-1353):* the identification level the
> batch states of a member's reading is kept on the member (migration `a3d7f1c85b20`),
> not on per-sample assignment rows, which would bring back the per-sample ledger §1
> measures. The ingest fold and the batch pass's judging (`batch_rejudge`) both write it,
> only on a member no run's row stands behind: `level` and `level_by` (the fold or a pass)
> as `smallint` codes, and the level's two lines as text. An isotope line stores the codes
> alone and an unassigned member nothing. What stated the level, and the decision the
> member's mark names, is added to the evidence line on read. `member_levels.member_level`
> is the one reader: the sample's own run where one reads the peak, else the member row.
> The level is cleared and restored with the member's reading (`batch_peaks.mark_member`,
> `restore_marked`). It is the batch's: no tier, consensus vote or share, or batch peak
> level (`batch_level`) reads it.
> The rivals and the rest of the evidence stay §5.4's.

*Estimate:* ~0.2 KB per member live (a ~100 B tuple plus the two indexes), against 601 B
live today (398 compacted; 289 after #2029). What the consensus recompute reads from the
ledger today
([`_recompute_consensus`](../../server/backend/src/mascope_backend/api/new/peak_assignments/batch_peaks_controller.py),
`batch_peaks_controller.py:467-471`: ion formula, mechanism, provenance, role, owner) is
exactly the set that moves onto the anchor and the member, so the join disappears rather
than being re-pointed.

Two things are deliberately kept per member: the `sample_peak_id`, without which the Sample
view cannot colour a spectrum and the counterpart read cannot follow a peak across samples;
and the intensity, without which the series read would have to open every sample's peak
file.

### 4.3 What is *not* changed

`peak_assignment_run` and `peak_assignment` keep their shape. An explicit run, an import
and a copy write them as today, the read routes serve them as today, and the prune bounds
them as today. The one thing that stops is ingest writing them.

---

## 5. Engine

### 5.1 Ingest folds without a run

> *Status:* shipped as the third implementation step, behind
> `[meta] peak_assignment_ingest_ledger`, whose default flipped to `"batch"` on the epic once
> steps B-D had landed; `"sample"` restores the run-writing ingest.
> Stage A is one helper shared by the run-backed orchestrator and the run-less fold; the
> fold takes the rows in memory and writes members that link to no ledger row.

`auto_assign_sample_peaks` runs Stage A exactly as now — peaks from the file, the
known-isotope set, `compute_match_isotopes`, `apply_match_params`, `score_ions_by_fit`,
`invert_matches_to_peak_assignments` — but hands the in-memory result to the fold instead of
inserting it. The fold snaps every detected peak of the sample, assigned or not, to the
batch's anchors as today
([`fold_in_sample`](../../server/backend/src/mascope_backend/api/new/peak_assignments/batch_peaks.py)),
writes one slim member per peak, and updates the annotation of the touched anchors. No run
row, no ledger rows, no placeholders.

The per-batch advisory lock, the μ correction, the resolution-adaptive tolerance and the
idempotent re-fold stay as they are. The two #2029 guards keep their meaning:
`peak_assignment_on_ingest = false` skips the fold, and the peak ceiling skips a
pathological sample.

### 5.2 The anchor's assignment is scored on real spectra

An anchor's winner is decided as today, by the evidence-weighted vote over its members'
Stage-A results, so a formula that only one low-SNR sample supports does not become the
batch's answer. What is new is that the anchor records *which member's real spectrum* the
evidence comes from (`representative_*`): the brightest member with a complete envelope,
re-picked when a brighter one arrives. The inspector opens that spectrum; the calibrated
probability is the representative's, folded with the capped multi-sample lift the batch
design doc already specifies (§5.4 there).

Blend and degeneracy detection is unchanged: the ~10 % of anchors whose members disagree
are flagged `is_ambiguous`, and the runner-up stays in the candidate list. Because every
member still carries its own Stage-A fit and candidate index, the disagreement is visible
per member exactly as it is now. Whether it runs along the intensity or the time axis is
read since step 4.8 of the assignment quality plan (MAS-320): a clean parting of the two
leading formulas marks the anchor a probable blend (`provenance.blend`), shown, never
weighed; the split into two traces waits for the flag to prove right more often than not
(the plan note's section 4.8 holds the testbed count and reading).

### 5.3 Stage B runs once per anchor

> *Status:* shipped as the fifth implementation step (`batch_untargeted.py`, route
> `POST /api/batch-peaks/batch/{id}/search-untargeted`, the *Search untargeted* button). The
> finder gained a `targets` parameter so only the representatives are enumerated while the
> isotope pattern is scored against the whole spectrum; propagation runs the seeded chain per
> sample and leaves a member the envelope does not reach unassigned. Registry entries now
> record the `source` of the identity they hold.
>
> *Status (2026-10-22, MAS-366):* the samples' rows are merged before any is written
> (`merge_search_rows`). An anchor and its M+1 are often represented in different samples,
> and the M+1's own sample, where the parent is no target, read the line as a compound of
> its own; which reading the anchor kept followed the order the samples were searched in.
> The merge applies the finder's in-sample rule across samples: a line one sample reads as
> an isotopologue of a committed ion (its anchor stands on its own) takes that reading, its
> standalone reading is dropped, and that sample is searched again without the peak, up to
> `MAX_RESEARCH_ROUNDS` times. A claim by an ion that is itself another ion's line does not
> hold. On a 12-sample uronium Orbitrap batch 134 of 2,946 searched anchors had both
> readings, and the standalone one held the consensus on 24.

Untargeted assignment is where the compute cost is: it is off for batches today because it
multiplies by the sample count. Per anchor it is bounded by the number of unassigned
anchors — 1,232 on the 32-sample batch against ~23,400 unassigned member peaks, about 19x
less work, and the factor grows with the batch.

Implementation shape: group the unassigned anchors by their representative sample, and for
each such sample run `assign_compositions` on that sample's own peaks — the real spectrum,
with its real neighbours for the isotope envelope — restricted to the anchors it represents.
The results annotate the anchors; each member's candidate index is then refreshed by
checking its peak against the winner's predicted isotopologues, which is the seeded
re-score chain the retired assignment copy introduced (one `compute_match_isotopes` pass per sample,
[`seeded_scoring.py`](../../server/backend/src/mascope_backend/api/new/peak_assignments/seeded_scoring.py)).
Stage B stays user-triggered per batch **[settled]**; running it at ingest for *new* anchors
only becomes affordable and is an **[open]** follow-up (decision 5).

### 5.4 Per-sample evidence on demand

> **Status (2026-09-04): shipped for the inspector.** `derived_evidence.py` measures the
> assigned composition of a derived row's family against the sample on request
> (`GET /api/peak-assignments/sample/{id}/assignment/{id}/evidence`), through the M0, and
> the inspector fills the isotopologue table and the evidence grid from it - the stored
> fit stays the fit the tier was read off, the measurement's own fit is reported beside
> it, and nothing is persisted. The per-candidate fits of the alternatives stay as the
> registry shows them (each formula's evidence share in the batch).

A sample's full evidence — mass error, abundance error, per-candidate fits — is computed
rather than stored for a fold-only sample: the seeded re-score chain scores the anchor's
candidate list against that sample's peak file in one pass, and the result is served to the
inspector without being persisted. A user who wants a whole ledger persisted for one sample
runs an explicit assignment, which is unchanged.

---

## 6. Read paths, curation, verification, copy, import

### 6.1 The Sample view

> *Status:* shipped as the second implementation step (`fold_view.py`). The runs listing carries
> one derived run per folded sample (engine `batch`, listed last); the ledger and detail reads
> answer for it from members plus anchors; a verdict can be recorded against a derived row,
> curation is refused with a coded 409, and the inspector withholds the controls.

The per-sample read
([`get_peak_assignments`](../../server/backend/src/mascope_backend/api/new/peak_assignments/ledger_reads.py),
`ledger_reads.py`) serves a completed run if the sample has one, else it derives the ledger
from the sample's members joined to their anchors: m/z and intensity from the member,
formula, ion formula and mechanism from the candidate the member points at, tier and fit
from the member, P(correct) and evidence from the anchor. The response shape is unchanged,
so the assignment ledger
([`PaneBrowserAssignment.vue`](../../server/frontend/src/lib/panes/PaneBrowserMatch/PaneBrowserAssignment.vue)),
the spectrum tier colouring
([`ChartSampleSpectrum/data.js`](../../server/frontend/src/lib/charts/ChartSampleSpectrum/data.js))
and the SDK's `peak_assignments.get`
([`peak_assignments.py`](../../libraries/sdk/src/mascope_sdk/resources/peak_assignments.py))
keep working. The runs endpoint lists a synthetic run for the fold (engine `batch`, open
decision 3) so the run selector can label it. The detail read
([`get_peak_assignment_detail`](../../server/backend/src/mascope_backend/api/new/peak_assignments/ledger_reads.py),
`ledger_reads.py`) serves the anchor's candidate list and provenance plus the on-demand
per-sample evidence (§5.4).

### 6.2 The batch views

The ledger, series and counterpart reads
([`batch_peaks_records.py`](../../server/backend/src/mascope_backend/api/new/peak_assignments/batch_peaks_records.py))
already read anchors and occurrences only. They change by column types, not by shape.

### 6.3 Curation and verification move to the anchor

> **Status (2026-09-03): anchor verdicts shipped in the epic.** `batch_peak_verification`
> is the continuity note's record (its section 4) as specified: claim-pinned, append-only
> with the live row marked, no foreign key to the anchor, structurally outside the
> calibration pool, with `verify`, `retract`, `verdicts` and `anchor-context` routes under
> `/api/batch-peaks`. Precedence follows that note's section 5 rather than the sentence
> below: a per-sample verdict wins where one exists - it is the exception - and the anchor
> verdict overlays every other member whose own claim is the one judged. The per-sample
> verdict filter now runs on the effective verdict. **Anchor curation shipped next:**
> a pin under the anchor's `provenance.manual` that every recompute honours
> (`compute_consensus(..., manual=)`), propagated to the members by measurement
> through the untargeted search's seeded chain, with each re-pointed member's prior
> state archived on the pin so release is a true undo. The registry made "rewriting
> the head of the candidate list" unnecessary: members address identities by index,
> so the pin names an index and nothing else moves.
>
> *Status (2026-10-22, MAS-366):* an identity whose ion has its monoisotopic line elsewhere
> is refused (`batch_peak_candidate_isotope_line`, 422), and the refusal names the batch
> peak of the same ionization mode that holds that line. The registry holds isotope lines
> too, and the propagation measured a pinned one as an M0 carrying its parent's envelope
> fit, at its parent's tier and with no family link. The check reads the ion's mass, not
> the brackets in its formula, since a labelled reagent's own ion carries its label in
> brackets as well.

Manual curation today is run-local
([`curation.py`](../../server/backend/src/mascope_backend/api/new/peak_assignments/curation.py)):
it edits one row of one run, and a later run supersedes it. On the anchor it is batch-wide:
overriding the winner rewrites the head of the candidate list, archives the displaced winner
in `provenance.manual` exactly as the row-level path does, and every member that points at
index 0 now reads the curated formula. That is what the assignment copy approximated
before it was retired (§6.4).

Verification is keyed on `(sample_item_id, sample_peak_id)` today
([`AssignmentVerification`](../../server/backend/src/mascope_backend/db/models.py)). The
continuity design (`peak_assignment_continuity.md`, retired from docs/dev on 2026-10-22; the
status note above is its record) proposed an anchor-scoped verdict that overlays per-sample verdicts; under this design the
anchor verdict is the primary one, and a per-sample verdict remains possible on an explicit
run. The calibration label pool keeps counting one label per anchor, never one per member,
for the reason that note gives.

### 6.4 Import and copy

> **Status (2026-09-03): copy retired, import unchanged.** The assignment copy and the
> batch-wide assignment run were removed in the epic - both approximated what the
> ledger now does directly - and *Compute batch peaks* became *Rebuild batch ledger*,
> which folds a sample without a run through Stage A the way ingest does.

The SDK import contract ([`sdk_peak_assignment.md`](sdk_peak_assignment.md) §8.2)
publishes a per-sample run and is untouched: an imported run folds into the batch as today,
and its members link to their ledger rows through `peak_assignment_id`. The assignment
copy this section was written around is gone (status above); the seeded re-score chain it
introduced lives on in `seeded_scoring.py`, which §5.3's propagation and §6.3's curation run.

---

### 6.5 Batch runs

> **Status (2026-09-04): shipped.** On the user's review note that the batch level
> should persist more than one run and offer a selector like the per-sample one.

A **batch run** (`batch_peak_run`) is one batch-level operation that rewrote a batch's
ledger - a rebuild, an untargeted search with its parameters, an import - or, implicitly,
the folds that built it (minted by the first fold, so the history has a first entry).
Exactly one run per batch is `is_current`: the live anchors and members are its state, and
folds, curation and verdicts edit it without creating a run, as per-sample curation edits
a row of a run. When a new run starts, the current run's state is captured into
`batch_peak_run_anchor` - one row per anchor with its consensus, the registry it resolved
its members with, and the members as parallel arrays (sample, peak, offset, intensity,
candidate index, tier, role, fit, P(correct), owner) - and the new run becomes current on
completion; a failed run never does, and the record says the live ledger holds whatever
the operation left. Snapshots are columnar because they are written once and read whole:
the run selector reads a whole ledger, the chart a whole series. They cost a small
fraction of a row per member (JSON arrays, TOAST-compressed), which is what makes keeping
several affordable; the newest `BATCH_RUN_KEEP` non-current runs are kept per batch and
the rest pruned, snapshots and all, when a run completes. A second batch-level operation
on a ledger one is still rewriting is refused on the request (409, `batch_run_in_flight`).

Reads: `GET /api/batch-peaks/batch/{id}/runs`; the ledger and series routes take
`batch_peak_run_id` and answer from the snapshot for any run but the current. In the app
the Batch peaks pane's run selector switches the ledger and the chart between runs; an
earlier run is read-only there (verdict cells withheld), and the members export and the
derived Sample view stay on the live ledger. Not done: a per-sample runs list entry per
batch run, and restoring a failed run's snapshot onto the live ledger - both possible on
this record, neither asked for.

### 6.6 Batch import

> **Status (2026-09-04): shipped.** On the user's review question whether a peaky
> run can be imported into the batch ledger.

A per-sample import (`POST /api/peak-assignments/sample/{id}/runs/import`, what `peaky
publish` uses) already reaches the batch ledger: the imported run folds in like any
other. The batch-level import is for an engine's *batch-level* result - peaky's batch
pipeline assigns a representative subset of files and merges their ledgers on m/z,
ending with one identity per m/z - and it lands as a batch run (`action = import`) via
`POST /api/batch-peaks/batch/{id}/runs/import` (`batch_import.py`). Each row is matched
to the batch peak nearest its m/z within a tolerance (default 5 ppm) and of the
polarity its mechanism implies; the identity is then measured against every member of
that anchor with the seeded scorer, exactly as Stage B propagates a search result
(`_propagate_to_sample`, over every member rather than the unassigned ones), so the
ledger carries this server's fit of the engine's formula, tiered under the ledger's own
bands, with the registry entry naming the engine as its source. The engine's own scores
are not stored: they are the client's provenance, and the run's `config` keeps whatever
record the client sends.

Deliberate limits: a curated anchor is left alone (a pin outranks an engine); an
isotopologue anchor is left alone (the rows are M0s, and a row landing on a peak this
ledger reads as another peak's isotopologue is a disagreement about the role, not an
identity); a row without a mechanism id cannot be measured; of two rows nearest the
same anchor the closer takes it. Every skipped row is counted by reason in the run's
summary. Members the in-app engine had assigned ARE re-pointed where the engine's
formula measures - the import is the engine's view, and the previous run's snapshot
keeps the in-app one; a rebuild puts it back. The route validates (reserved engine,
unknown mechanism, oversized config: 422; a run in flight: 409), opens the run and
returns it at once, and completes or fails it in the background; the SDK's
`batch_peaks.import_run()` posts and polls. The client side for peaky - reading
`merged_ledger.csv`, resolving adducts to mechanism ids as the per-sample publish does -
lives in the peaky repository.

## 7. Cost

Per detected peak per sample, live, with fleet growth at the last year's acquisition rate.
The first three rows are measured; the rest are *estimates* from the measured row shapes
(§1, §2, §4.2).

| design | KB per peak | fleet GB/month | notes |
| --- | --- | --- | --- |
| before #2029 | 1.00 | ~350 | ledger row + occurrence |
| after #2029 | 0.84 | ~290 | shipped |
| + tier 2 JSON diet | 0.74 | ~260 | worth doing regardless; API unchanged |
| **no per-sample ledger at ingest**, today's occurrence row | ~0.35 | ~120 | §5.1 alone |
| **+ slim member row**, annotation on the anchor | ~0.20 | ~70 | §4.2; the anchor's share is ~0.05 |
| + columnar membership (arrays per anchor) | ~0.02 | ~7 | reserved, §8 |
| raw data the same samples bring, for scale | | ~80-300 | |

The slim-member design puts assignment growth below raw-data growth. That is the target: a
deployment that can store its samples can store their assignments, at the volume ratio it
has today.

### 7.1 Benchmarks

*Measured 2026-11-14 (MAS-322).* The batch layer was designed against a ceiling of order
10^5 anchors and 10^7 member rows. Three benchmarks in
`server/backend/tests/system/benchmark/test_api_benchmark.py` measure it, run with
`MASCOPE_BENCH_TEST=1` against a stack whose batches hold a ledger. They skip on the demo
stack, which has none. The module docstring has the settings.

**The stack.** The agent box's dev Postgres. A copy of the bench instance's database
(`tooling/assignment_bench`, the demo manifest): the two demo Orbitrap batches of 81 and 80
samples, their ledgers as the bench built them on 2026-11-12. One backend worker of the
branch on its own instance slot. `expand_demo.sql` grows a batch by cloning its samples
with their member rows (phase 3), so a clone sits on its seed's anchors. The TOF readings
come from the testbed's ledgers, read only.

**Fold-in per arrival** (`test_fold_in_per_arrival`). The 80-sample batch, grown to each
size; each arrival is a copy of the batch's largest sample (1,291 peaks), folded as ingest
folds it (`fold_sample_into_batch_peaks` with the rows in memory). Median of three:

| batch size | s per arrival | anchors touched | members read | µs per member read |
| ---: | ---: | ---: | ---: | ---: |
| 160 | 2.0 | 1,291 | 124,499 | 16.0 |
| 563 | 5.0 | 1,291 | 429,937 | 11.7 |
| 1,046 | 8.6 | 1,291 | 795,688 | 10.9 |
| 2,569 | 18.8 | 1,291 | 1,945,508 | 9.7 |
| 5,052 | 35.1 | 1,291 | 3,819,084 | 9.2 |

**Not bounded.** The cost is O(P x N), not the O(P log A) of §12.3. The snap is cheap. The
consensus recompute that ends the fold reads every member of every anchor the arrival
joined and votes them again. At 5,000 samples an arrival costs 35 s, all of it under the
batch's fold lock. Filed as
[#3231](https://github.com/ultra-trace-systems/mascope/issues/3231);
`test_fold_in_is_bounded` holds the bound (an arrival at the largest size costs at most
twice one at the smallest) as a strict expected failure until it is fixed.

**Series read** (`test_batch_peak_series`). `POST /api/batch-peaks/records/series` for the P
anchors with the most members over the batch grown to 5,055 samples, in chunks of 100 as
the batch chart asks (it plots at most 300):

| P | requests | slowest s | largest body MB | points |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 0.24 | 0.41 | 5,055 |
| 10 | 1 | 0.48 | 3.76 | 50,550 |
| 100 | 1 | 3.13 | 37.14 | 505,500 |
| 300 | 3 | 3.15 | 37.41 | 1,516,500 |

Latency holds the 20 s budget easily. The payload does not: about 73 bytes a point, so a
full chunk over 5,000 samples is 37 MB against the 12 MB budget. Filed as
[#3232](https://github.com/ultra-trace-systems/mascope/issues/3232);
`test_batch_peak_series_payload` is its strict expected failure.

**The anchor axis** (`test_anchor_axis_growth`). An anchor's first member in acquisition
order is the sample that minted it, so the ledger itself is the growth curve:

| batch | samples | anchors | after 1 / 10 / 50 % of the samples | new per arrival, last quarter | singletons | singletons' member rows |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| demo uronium | 81 | 2,932 | 1,644 / 2,659 / 2,814 | 3.2 | 224 (8 %) | 0.2 % |
| demo bromide | 80 | 1,688 | 586 / 1,537 / 1,641 | 1.3 | 145 (9 %) | 0.2 % |
| testbed Orbitrap, 10 batches of 87-547 | | 339-8,368 | | 0.0-2.8 | 4-15 % | 0.0-0.4 % |
| testbed Orbitrap, 6 batches of 5-6 | | 321-3,021 | | 9-67 | 9-56 % | 2.3-21 % |
| testbed TOF, 4 batches of 3-6 | | 1,707-4,003 | | 246-872 | 30-50 % | 9-21 % |

The axis is nearly built after a tenth of a batch; after that a late Orbitrap arrival mints
a few anchors at most. The occupancy default (`min_n_present=2`, the series' full-batch
load and the ledger route) hides the singletons, and not all of them are noise: on the demo
batches 51 and 22 of them carry an assigned consensus, 112 and 60 a candidate one. The
batch ledger in the app asks for `min_n_present=1`, so it shows them.

*Read 2026-11-16.* The anchors per occupancy bin, as a share of the batch's anchors, and the
share of a late arrival's new anchors still singletons (members are the batch's own samples):

| batches | 1 sample | 2-4 | 5 to under half | half or more | late anchors still singletons |
| --- | ---: | ---: | ---: | ---: | ---: |
| demo, 2 batches of 80-81 | 8-9 % | 13-15 % | 21-27 % | 49-58 % | 74-88 % |
| testbed Orbitrap, 10 batches of 87-547 | 4-15 % | 4-17 % | 23-70 % | 3-62 % | 22-100 % |
| testbed Orbitrap, 6 batches of 5-6 | 9-56 % | 12-62 % | | 28-68 % | 42-100 % |
| testbed TOF, 4 batches of 3-6 | 30-50 % | 24-58 % | | 0-37 % | 91-100 % |

A floor of 5 instead of 2 would hide another 13-15 % of the demo batches' anchors and
4-17 % on the large testbed batches. "Half or more" is also at least 5 samples, so the bins
do not overlap. On a batch of ten samples or fewer the bin "5 to under half" is empty by
construction, and "half or more" means 5 samples or more: there an anchor of 2-4 members
counts under 2-4 even when it covers half the batch. The 3-sample TOF batch reads 0 % in
that column though 58 % of its anchors have 2-3 members. Most anchors a late arrival mints have no second member
yet; on the large Orbitrap batches that is a handful of anchors, so the share swings widely.

**What the readings say for the two open decisions** (§10, items 4 and 5; the calls stay
the plan owner's):

- *Singletons on the anchor (10.4).* "Saves 9 % of member rows" was the share of anchors
  that are singletons. The share of member rows they hold is 0.2 % on the demo batches and
  at most 0.4 % on every testbed Orbitrap batch of 87 samples or more. It is large only on
  small batches: 2-21 % on Orbitrap batches of 5-6 samples, 9-21 % on the TOF batches. The
  testbed copy keeps one day of each TOF batch (3-6 samples), so no TOF batch of a size
  where the saving would matter has been measured.
- *Stage B at ingest for new anchors (10.5).* The batch-triggered search costs about 0.2 s
  per anchor it searches: 124 anchors in 27 s on the 81-sample batch, 225 in 48 s on the
  80-sample one, rescoring every sample included, so an upper bound for one arrival's own
  anchors. A late Orbitrap arrival mints 0-3 anchors, so searching them at ingest adds
  under a second against the fold's 2 s at 160 samples and 35 s at 5,000. On a small TOF
  batch an arrival mints hundreds, which would be a minute or more. Most anchors a late
  arrival mints are still singletons (74-88 % on the demo batches), which the default
  floor of 2 leaves off the drawable set.

---

## 8. What NOT to do

- **Don't drop occurrences for unassigned peaks.** It is tier 3 as first written, it
  measures -80 % of occurrences, and it deletes the traces of the 73 % of recurring anchors
  that carry no formula (§2). Make membership cheap instead.
- **Don't score a synthetic consensus spectrum.** Unchanged from the batch design doc; the
  anchor's evidence comes from a real member's envelope (§5.2).
- **Don't assign a representative subset of samples.** Every sample still folds in and
  every member still carries its own Stage-A result; the change is where the annotation is
  stored, not which samples are examined.
- **Don't reach for columnar membership first.** Arrays per anchor (sample index, peak
  index, intensity, fit, tier — ~17 B per member) are the true orders-of-magnitude option,
  but they give up row-level indexing for the counterpart read and the per-sample slice,
  and turn each fold into array rewrites on ~80 % of the batch's anchors. Keep it in
  reserve for a deployment whose database volume still binds after §7's slim rows.
- **Don't expect compression or `jsonb` to help.** Measured: TOAST/lz4 never engage below
  ~2 KB tuples, and `jsonb` is +13 % on rows this small.
- **Don't replace the string ids with `bigint`.** ~13 % of the ledger, but
  `peak_assignment_id` and `batch_peak_id` are strings in the API and SDK contract.

---

## 9. Phased plan

Each phase ships on its own and is useful on its own.

1. **Tier 2 JSON diet** (small, mechanical): run-constant provenance onto the run row,
   reference identities resolved at read, positional alternatives, no owner-alternatives
   copy on isotopologue rows. -10 %, and it also shrinks what §4.1 moves onto the anchor.
2. **Read model first: derive the Sample view from members + anchors.** The per-sample read
   serves a fold-only sample; the consensus recompute stops joining the ledger (the five
   fields move); the SDK read and the UI tier counts follow. Nothing changes for a sample
   that has a run. This is the prerequisite for everything after it, and it can ship dark. *The
   consensus half - members carry the five fields, the recompute no longer joins the ledger -
   shipped as migration `c4d2e8a1b7f3`.*
3. **Ingest folds without a run** (§5.1). The big cut, ~-65 %. Behind a setting (now the
   default), so a
   deployment can go back to writing ingest runs while the derived Sample view is being
   proven. User docs and `docs/maintaining.md` follow: "every completed run folds into the
   batch peaks" becomes "every processed sample folds into the batch peaks".
4. **Slim member row + annotation on the anchor** (§4). One migration; the fold and the
   reads switch to the candidate index; curation and verification on the anchor (§6.3).
   ~-80 % overall.
5. **Stage B per anchor** (§5.3), batch-triggered.
6. **Later, only if a volume still binds:** columnar membership.

Backfill: existing per-sample runs fold as today. Once the anchor carries the annotation,
the ingest runs of already-folded samples are redundant, and a one-time reclaim can prune
them while keeping explicit runs. Production deployments predate the batch tables
entirely, so for them this is the shape ingest-time assignment arrives in, not a migration
of existing ledgers.

---

## 10. Decisions

**Settled in earlier design docs, still standing:** Stage A folds on every arrival; Stage B
is user-triggered; anchor tolerance is resolution-adaptive; an unassigned anchor is a
first-class trace; every sample is assigned, never a subset; no synthetic spectrum is
scored.

**Superseded by this note:** "assignment stays per-sample; the batch peak only
aggregates" (§12.1). The per-sample
*computation* stays; the per-sample *record* becomes opt-in.

**Open, with recommendations:**

1. **Candidate list on the anchor as JSON vs a `batch_peak_candidate` table.** JSON,
   index-addressed, as `alternatives` already is; a table only if candidates need indexing
   (search by formula across batches). *Recommend JSON.*
2. **Where the fold's configuration lives.** A per-batch fold record (engine version, tier
   bands, ranges, licence gate) rather than a `peak_assignment_run` with a NULL sample.
   *Recommend a small `batch_peak_fold` row per batch and ionization mode.*
3. **How a derived per-sample ledger identifies itself** to the run selector and the SDK:
   a synthetic run object with engine `batch`, or a run-less response. *Recommend the
   synthetic run object; every reader already handles a run.*
4. **Singletons on the anchor.** Carrying the first member's ids on the anchor and
   materializing a member row only from the second sample on saves 9 % of member rows here,
   more on noisy TOF data. *Recommend later; measure on a TOF batch first.*
   *Measured (§7.1): 0.0-0.4 % of member rows on Orbitrap batches of 80 samples or more;
   2-21 % on Orbitrap batches of 5-6 samples and 9-21 % on the TOF batches (3-6 samples);
   no large TOF batch measured yet.*
5. **Stage B at ingest for new anchors.** Affordable once per anchor; whether it should run
   unasked is a product call. *Recommend no until the batch-triggered path has been used.*
   *Measured (§7.1): about 0.2 s per anchor searched, under a second per late Orbitrap
   arrival; the fold itself costs 2-35 s per arrival over 160-5,000 samples (#3231).*

---

## 11. Related documents

- §12 below — batch peaks, the fold and the consensus this note builds on, carried over
  from `peak_assignment_batch.md` when that note was retired (2026-10-22).
- [`peak_assignment_paradigm.md`](peak_assignment_paradigm.md) — the per-sample ledger and
  the two-stage engine.
- `peak_assignment_copy.md` (retired 2026-09-03, removed from docs/dev 2026-10-22; in git
  history) — the seeded re-score chain §5.3 and §5.4 reuse, now `seeded_scoring.py`.
- `peak_assignment_continuity.md` (removed from docs/dev 2026-10-22; in git history) —
  the anchor-scoped verdicts §6.3 records as shipped. Its other half, ratio stability as
  display-only evidence on the anchor, was reconciled with the assignment quality plan's
  step 4.2 (MAS-62) by decision 35 (MAS-709): co-variation is the primary reading, and the
  ratio series is its diagnostic. It is built as that plan's step 4.11 (MAS-323), whose
  as-built section records what of the note's sections 1, 2 and 9 shipped and how; the
  column, badge and overlay are MAS-346, the ceiling-scale measurement MAS-347.
- [`sdk_peak_assignment.md`](sdk_peak_assignment.md) — the import contract that stays.
- [`maintaining.md`](../maintaining.md) — the operator view of the cost and the two ingest
  settings.

---

## 12. Foundations: batch peaks and the fold

*Carried over on 2026-10-22 from `peak_assignment_batch.md` (its sections 2, 3, 5.3 and 8),
the design note this one inverted, when that note was retired. Its phases shipped in 1.7.0
as PR [#1841](https://github.com/ultra-trace-systems/mascope/pull/1841): `BatchPeak` and
`BatchPeakOccurrence` with the append-only fold-in and the backfill, the series and
counterpart routes, the batch assignments chart and the ledger browser. What this note then
changed is recorded above (§3, §4, §5.1, §10): members carry their assignment, and ingest
folds a sample without a per-sample run, so where the text below says a per-sample Stage A
run precedes the fold, read §5.1. Blend splitting shipped as an `is_ambiguous` flag only,
and since MAS-320 a probable-blend reason beside it (§5.2);
the `sample_batch_peak_created` event was never built (the coarse `peak_assignment_reload`
is used); the occurrence no longer carries formula and tier strings (§4.2). Its items still
open - seeding anchors from a target list, splitting blends, refusing or segregating
mixed-instrument batches at fold, and the fold-in and series benchmarks - are MAS-319,
MAS-320, MAS-321 and MAS-322 in the assignment quality plan's milestone 4 (filed 2026-10-22).
MAS-321 segregates rather than refuses: a batch's anchors are partitioned by mode and by
instrument type, the type read off the intensity unit an anchor is minted in (heights on an
Orbitrap, areas on a TOF), and the ledger shows one partition at a time (§12.3).*

### 12.1 The core idea

**Identity is m/z; formula is an annotation.** A **batch peak** is a cross-sample m/z
cluster (an *anchor*). Every per-sample peak — assigned or not — belongs to exactly one batch
peak, so even unassigned m/z get a batch identity and a trend (this is the "keep all the
data, don't omit anything" requirement). The batch peak's **formula and tier** are a
**consensus of the per-sample `PeakAssignment` rows** that fall in it — never a fresh
assignment of a synthetic spectrum.

Two properties make this work and are validated below:

1. The batch peak's m/z anchors are **append-only and frozen** — a new sample can join an
   existing anchor or create a new one, but never re-draws existing anchors. This gives a
   **stable `batch_peak_id`** that genuinely replaces `target_ion_id` as the thing the chart
   draws one trace per, and it makes the aggregate correct under **incremental arrival**.
2. Assignment stays **per-sample**; the batch peak only **aggregates** it. The fit score
   needs a real per-sample isotope envelope + SNR, so a bare consensus m/z cannot be scored
   honestly — the formula must come from the members' own per-sample fits.

### 12.2 Evidence base

These numbers come from driving the **real production binning code**
([`Spectra._cluster_and_map_peaks`](../../libraries/tools/src/mascope_tools/alignment/calibration.py))
on the demo bundle's golden peak table (`.runtime/demo/1.1.0/expected/peaks.parquet`):
161 real Orbitrap samples over ~1.5 h (80 neg_Br + 81 pos_Ur), 76–373 matched peaks each,
with the target formula per peak as ground truth.

**(a) m/z alone cannot define a batch peak.** Resolution/bin-width sweep on the 80 neg_Br
samples (14,710 peaks):

| bin width | batch peaks | mixed (≥2 formulas collide) | split (1 formula fragmented) |
|---|---|---|---|
| wide (R≈30k) | 268 | 58 clusters (22%) | 14.7% of formulas |
| mid (R≈60k) | 307 | 52 (17%) | 21.4% |
| narrow (R≈240k) | 349 | 35 (10%) | 25.4% |

Widen the window and distinct formulas **collide**; narrow it and one formula **splits**
across adjacent bins. No width is clean on both — **m/z must be disambiguated by the
assigned formula.**

**(b) Greedy re-binning is unstable under streaming; append-only anchors are not.** Re-running
the greedy clusterer on time-ordered prefixes, the representative m/z of *existing* batch
peaks drifts with median 0.01–0.1 ppm but **p95–max of 23–87 ppm** — i.e. a tail of bins
jump identity when a new sample arrives (the greedy leftmost-leader window re-anchors and
cascades). Replacing it with **frozen append-only anchors** (snap-or-create, symmetric ±tol):
existing traces have **zero drift by construction**; a new sample only *adds* traces. After
10 samples ~90% of all final traces already exist and are immutable; the rest are genuinely
late-appearing species plus a noise-singleton tail.

**(c) The per-sample assignment consensus resolves (a).** With append-only anchors
(±4 ppm) + an **evidence-weighted** consensus (weight each member vote by `fit_score` × signal):
**92% of anchors get a clean dominant formula** (consensus support ≥ 0.9). Collapsing anchors
that share a consensus formula heals the split (393 raw m/z anchors → **295 clean species**);
the ~10% mixed anchors are flagged as blends/degeneracies to **split**, not averaged. The
same profile reproduces on pos_Ur (574 → 427 species). Per-sample calibration on this
Orbitrap demo is negligible (offset spread 0.12 ppm; residual jitter 2% better than raw), but
the design keeps a per-sample offset step for TOF / long runs.

**Conclusion:** batch peak = **frozen m/z anchor (identity) + evidence-weighted per-sample
consensus (formula/tier), append-only under arrival.**

### 12.3 Stage A on arrival: the append-only fold-in

Stage A runs for the batch on **every sample arrival**. On the arrival path a sample is
processed → targeted match runs (yielding μ) → per-sample Stage-A assignment runs
(`auto_assign_sample_peaks`,
[`service.py:842`](../../server/backend/src/mascope_backend/api/new/peak_assignments/service.py)).
Immediately after, fold that sample into the batch peaks:

```
for each peak p in the arriving sample:
    p_mz' = p_mz * (1 - mu_sample / 1e6)          # per-sample offset onto the batch axis
    a = nearest BatchPeak of this batch+mode+instrument type with |a.mz - p_mz'| within a.mz_tol   # binary search
    if a exists:  insert BatchPeakOccurrence(a, sample, p, join PeakAssignment)
    else:         create BatchPeak(anchor = p_mz'),  insert its first occurrence
recompute consensus for the TOUCHED batch peaks only
```

The anchors searched are the batch's in the sample's ionization mode **and instrument
type**. An Orbitrap member's intensity is a height and a TOF member's an area, so the two
cannot share a trace; a batch of both folds each type into anchors of its own, the m/z
they share included (MAS-321). The type is read off the unit the anchor was minted in
(`intensity_variable`), so the partition needs no column of its own, and a single-instrument
batch, whose anchors are all in one unit, folds exactly as before. Segregating rather than
refusing keeps every sample's peaks in the batch view; it is the alignment path's rule (one
instrument type per alignment) kept by partition. The ledger and the series name the
partition (`instrument_type`), the ledger lists one partition at a time, and the chart draws
only that partition's selection.

Cost is **O(P·log A)** per sample (P peaks, A anchors) — bounded per arrival, not the
O(N²) full re-bin the Zarr path would incur. No global re-cluster, no cache wipe. A backfill
(`backfill_sample_batch_peaks`) folds every sample with that recompute deferred, collecting the
anchors those folds touched, and recomputes each of them once at the end
(`recompute_batch_consensus`) — per-sample recomputes there are O(N·A) writes
for a result the last one determines — and any recompute writes an anchor only when its consensus
actually changed. **Touched, never the whole batch:** the ion formula, mechanism and family link come from
`PeakAssignment` alone, so recomputing an anchor whose members' assignment rows were deleted (an
import run abandoned, an external engine's quota evicted by the across-engine bound — the
occurrences survive with a NULL link) writes those columns away for good. Scoping the pass to
anchors a fold has just put live members into removes that exposure; it does not eliminate it,
since a winner backed only by dead-linked members still loses those columns on the per-arrival
path too.
The hard
"virtual lock mass present in every sample" requirement of the VLM aligner is **dropped** for
the live path (it is a single point of failure that worsens as the batch grows); the per-sample
μ replaces it, and VLM stays only as an optional offline refinement.

**Seeding [built, MAS-319, off by default].** Where a target-ion m/z list exists for the batch, seed
anchors from it, so bins are not hostage to the first sample's calibration and line up with
existing target identities; data-created anchors fill the rest. As built, the seed is placed on
evidence, at mint (`batch_peaks.fold_in_sample`'s `seed_of`,
`batch_peaks_controller.target_ion_seed_mzs`): in a batch whose `seed_batch_peaks` is on, a
peak that mints a new anchor, and whose row assigns it to a target ion's monoisotopic line
(role `M0` with a `target_ion_id`, at tier `candidate` or `assigned`, the tiers the blend
and the consensus read as an identification), mints the anchor at that ion's monoisotopic m/z, the
`HIGH` isotope rows on an Orbitrap and the `LOW` ones on a TOF, marked `batch_peak.seeded`.
A row the run refused, such as one the mass gate capped to `below_assignability` for sitting
off its calibration, is no evidence and mints at the peak. Only the ions of the batch's own
collections seed. The rule takes the rows the fold is given, so
a run's rows and the run-less ingest fold's Stage A rows seed alike. The seed is taken only where
the peak lies inside the window an anchor at the seed carries (the tolerance `tol_fn` gives the
seed's m/z) and no anchor already holds the seed, as two anchors whose windows hold one m/z
would split its trace; otherwise the anchor sits at the peak. The minting peak holds the anchor
in its own sample's contest, as beside an anchor at its own m/z.

An earlier version minted an anchor for every target ion on a partition's first fold, before
any data said the ion was there. The owner's review turned it down: an absent target's seed
stayed with no members, and every reader of `batch_peak` met it. The series walk took it as a
link at the ion's exact m/z, which the real series reaches and a decoy does not, and a peak of
another ion inside its window took the target's m/z. Seeding at mint makes no memberless
anchor, so no reader has to learn that empty anchors exist, and a seeded anchor whose last
member leaves is deleted like any other. Anchors stay frozen: turning the option on for a
ledger that exists moves no anchor, and seeds only the anchors minted from then on, by a fold
or a rebuild. An existing anchor is not re-placed at its ion's m/z: that would need a rebuild
from an empty ledger, which drops the batch's curation. The measurement is in the assignment
quality plan's status table (step 4.7).

**Backfill.** For batches assigned before this feature, a one-time fold-in walks each sample's
latest completed run in time order through the same routine. It reports as it goes, on the
`compute_batch_peaks` notification channel the launching button already listens on: pending
packets carrying `_item_index`/`_total_samples`, which the shared progress calculator turns into
a bar, and which the background-task decorator's terminal packet ends
([`service.py`](../../server/backend/src/mascope_backend/socket/notifications/service.py)). Every
sample reports up to a step count, past which the batch is sampled — the per-sample cost here is
not the assignment loop's (a sample with no completed run returns after two selects), so an
unbounded stream would be a burst of socket traffic with no work between the packets. The bar
counts samples *walked*, not samples folded: it can fill while nothing was folded at all, which
is the outcome the terminal notification exists to name.

**Serialization [settled].** The fold's read-mint-insert step is a critical section per batch,
held by a transaction-scoped Postgres advisory lock keyed on `sample_batch_id`
([`batch_peaks_controller.py`](../../server/backend/src/mascope_backend/api/new/peak_assignments/batch_peaks_controller.py)).
Anchor identity is tolerance-based, so *no unique constraint can express it* — a duplicate anchor
is not something the database can reject, and the append-only rule then makes it permanent. Two
folds that both read the anchor set before either commits therefore each mint an anchor for a
shared species, splitting one trace in two for good. Three paths reach the fold, and they do
overlap: run finalize and import publish are admitted per *sample*, so two samples of one batch
can be in flight at once, and the backfill is not admitted at all — it can overlap either of
those, or a second backfill of the same batch. Production runs parallel workers, so no
in-process gate would be enough. The lock is taken *after* the
instrument-configuration lookup, which opens sessions of its own — blocking while holding a
connection and only then needing more is the hold-and-wait that deadlocks a worker — and is
released by the fold's own commit. Different batches stay parallel. The fix also rests on
READ COMMITTED: the fold's transaction is already open when the lock is taken, so the waiting
fold only sees the winner's anchors because its post-lock read takes a fresh snapshot.

### 12.4 What not to do (rejected options, with reasons)

- **Don't reuse the `get_sample_batch_peaks` Zarr cache as the identity.** It is positional
  (no stable key), wiped+recomputed on every batch change, stores membership as lossy
  comma-joined `peak_id` strings, and its greedy clustering re-anchors under arrival. Good
  algorithm to seed/backfill from; wrong identity.
- **Don't score a summed/consensus spectrum.** `score_pattern_v2` needs real per-peak SNR (the
  alignment path's SNR is a `np.ones` placeholder) and a single-offset mass axis; the consensus
  axis is a mixture. Consensus m/z is for candidate *enumeration* only.
- **Don't use greedy or single-linkage clustering as the live identity.** Any partition
  "defined by the data seen so far" changes on every arrival. Use frozen append-only anchors.
- **Don't key the chart trace on formula.** That drops every unassigned peak — exactly the data
  the m/z-keyed design keeps.
- **Don't require a VLM in every sample.** `min_fraction=1.0` throws away the whole batch if one
  sample lacks the shared lock mass; use the per-sample μ instead.
