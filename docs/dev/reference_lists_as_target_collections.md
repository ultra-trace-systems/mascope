`ULTRA TRACE MASCOPE - DESIGN DOC - REFERENCE LISTS AS TARGET COLLECTIONS`

# Reference lists as target collections: design

- **Status:** building
- **As of:** 2026-12-01
- **Tracked in:** [Reference lists as target collections](https://linear.app/ultra-trace/project/reference-lists-as-target-collections-63b440eeab90) (Linear; decisions MAS-447 to MAS-452, all taken; phase 0 built as MAS-453 to MAS-455; phases 1 to 3 are MAS-456 to MAS-467)
- **What:** Curated reference lists usable as target collections, pinned to a version and materialized as ordinary compounds, with target management moved onto the batch.

Status: **phase 0 is built** (the reference sources API, the Reference lists
dialog and the SDK's `reference` resource: MAS-453 to MAS-455); phases 1 to
3 are not (2026-12-01). Section 3 holds the decisions this note is built on,
each with its reason; section 9 holds the six calls that were the plan
owner's to make, filed as the Decision issues MAS-447 to MAS-452 and all
taken, each recorded there. Code anchors were read on `develop` on
2026-10-23 and are named where a claim rests on them.

Re-read on 2026-10-27 against the retirement path of the targeted workflow
(`peak_assignment_paradigm.md` section 5.4, decided under MAS-162): phases 0
and 1 stand, decision 9 and phase 2 changed, and phase 3's third step became
the fold's own collection step. Section 4.6 has the reading.

## Picking this up

The feature, as a person meets it:

- **A curated list is a target collection.** The reference lists Mascope
  ships, and any list an operator loads, can be attached to a batch like a
  collection someone built by hand. Matching scores every compound of the
  list in every sample, the Batch chart plots them, and the collection tag
  carries the alarm colour.
- **Lists are visible in the app.** A page lists what is loaded: each list's
  name, version, licence, polarity, how many species, and whether it is in
  use as targets. Until phase 0 the only way to learn a list existed was
  the CLI; the Reference lists dialog is that page now (section 5.3),
  except for the use as targets, which is phase 1.
- **Attaching targets is one step.** A person ticks the collections to use,
  saves, and the results follow. Today the save flags the batch and the
  results wait for a click on a status icon.
- **Discovery promotes to monitoring.** A compound peak assignment found and a
  list named is added to a collection from the row it was found on.

The design in one paragraph. A target collection may be **backed by a
reference source**: it records the source's name and the version it was
built from, and its membership is **materialized** as ordinary target
compounds, ions and isotopes through the create path every collection uses,
so the matcher, the match tables, calibration and the SDK see nothing new.
Membership is read-only; a newer list version is an **explicit update** that
flags the attached batches for a rematch as any collection edit does. Saving
an attachment refreshes the batch's results on whichever path the deployment
runs. A read-only **Reference lists** page is where a list is seen and turned
into targets.

| Phase | Content | State |
|---|---|---|
| 0 | The reference sources API and the Reference lists page, read-only | built (MAS-453 to MAS-455) |
| 1 | List-backed collections: schema, materialization, update, SDK | open |
| 2 | A collection change re-folds the batch; reference lists grouped in the attach dialog; promote from a row | open |
| 3 | Convergence: environments suggest list collections, seeded profile collections share the mechanism, results read off assignments | open; waits on other plans |

Related designs: `public_database_integration.md` (the reference tables, and
in its phase 3 the Stage A seam this note leaves alone), the user page
`docs/user/guides/reference-lists.md` (the lists and their headers; the
authoring note it replaced is retired), `peak_assignment_paradigm.md`
(section 3.2 the same seam from the engine's side, section 5.1 targeted
analysis as a view over assignments), `sample_filters_and_metadata.md`
section 4.6 (environments selecting lists), `chemistry_profiles.md`
section 4.4 (the seam from the profile side), `ux_review_2026_10.md` (the
dialog grammar and the retirement decision). Section 11 says how this
design touches each.

---

## 1. Why

Mascope holds two curated models of a compound and they do not meet where a
person works. A **target collection** is what a person builds and attaches to
a batch, and it is the only thing the targeted matching path reads. A
**reference list** is a versioned, licensed compilation an operator loads,
and the only thing that reads it is Stage A of peak assignment, which
matches its formulas and names them on assignment rows. Thirteen lists ship
with the product, from a 573-species monoterpene HOM list to six reactive
iodine species, and none of them can be a target.

The consequences, as users report them:

- A person who wants to monitor the HOM list in a campaign batch has to
  rebuild it by hand, pasting from a spreadsheet, and loses the list's
  provenance, licence and version in the process.
- Target management takes many clicks for the one thing a person does most,
  attaching an existing collection to a batch and seeing the scores. The
  collections pane only lists; creating, editing membership and attaching are
  three modes of one 1500-line dialog reached from two different context
  menus; and a change flags the batch but does not rematch until a status
  icon is clicked.
- The lists themselves were invisible: no route listed them and no page
  showed them (section 2.4). Phase 0 closed this one.

The two models are converging in the engine already (Stage A reads both:
`public_database_integration.md` phase 3). This note converges them where
the person stands: in the collections a batch is matched against.

---

## 2. Current state

### 2.1 Two models of a compound

| | Target collection | Reference source |
|---|---|---|
| Tables | `target_collection` -> `target_compound` (shared) -> `target_ion` -> `target_isotope`, with `target_collection_in_sample_batch` and `target_compound_in_target_collection` as junctions | `reference_source` (one row per loaded version) -> `reference_compound` |
| Scope | a workspace, or global when `workspace_id` is null; a global one needs the global admin role to create ([target_collections_routes.py](../../server/backend/src/mascope_backend/api/routes/target/collections/target_collections_routes.py), the admin check on create and on a move to global) | the deployment; no workspace |
| Authored by | a person, in the dialog, the SDK or a paste | an operator, by `mascope reference seed` or `sync`; shipped lists live in [libraries/reference/src/mascope_reference/lists/](../../libraries/reference/src/mascope_reference/lists/) |
| Membership | explicit, edited row by row | the active version of the source; replaced whole by a new version |
| Ions and isotopes | persisted per compound, for every ionization mechanism, by `create_target_ions` and `generate_target_ions_from_composition` ([target_ions_compute.py](../../server/backend/src/mascope_backend/api/controllers/target/lib/compute/target_ions_compute.py)) | none persisted; Stage A expands formulas at run time |
| Identity | formula, name, CAS, and since MAS-28 InChIKey, InChI, SMILES | formula, name, InChIKey, InChI, SMILES, `source_native_id`, `xrefs` (CAS, DOI, tags), a per-record licence |
| Carries | per-ion match parameters (`target_ion.filter_params`) | a window, a radical allowance and a polarity on the source row ([scope.py](../../libraries/reference/src/mascope_reference/scope.py)) |

### 2.2 Where they meet: Stage A, one direction

Stage A of peak assignment unions two frames: the batch's target library,
read through the junctions by `_fetch_known_target_isotopes`, and the
**reference mirror**, every active source's admitted formulas expanded into
isotope rows by `_build_reference_isotopes_df` and cached per deployment
state (`_fetch_reference_known_isotopes`, `_combine_known_isotopes`, all in
[sample_inputs.py](../../server/backend/src/mascope_backend/api/new/peak_assignments/sample_inputs.py)).
The library comes from `iter_known_compositions` in
[known.py](../../libraries/reference/src/mascope_reference/known.py). A
mirror row carries `reference_identities` and no `target_compound_id`, so a
reference match becomes an assignment with a name in its **listed as**
column and nothing else: no `match_*` row, no collection score, no Batch
chart series, no alarm. Where a target and a mirror row read the same ion on
the same peak, the target wins and the mirror row is dropped as a copy
(`_reference_copies` in
[engine.py](../../server/backend/src/mascope_backend/api/new/peak_assignments/engine.py)),
which is the precedence the seam was designed with: the target library owns
the target id, reference identity is attached and never matched on
(`public_database_integration.md` phase 3, `peak_assignment_paradigm.md`
section 3.2).

### 2.3 What the matching path reads

The targeted matcher reads target isotopes through
`target_collection_in_sample_batch` alone
([target_isotopes_fetch.py](../../server/backend/src/mascope_backend/api/controllers/target/lib/fetch/target_isotopes_fetch.py)),
persists `match_isotope`, `match_ion`, `match_compound` and
`match_collection` rows keyed to the target rows, and aggregates them up to
the collection and sample scores the pane and the Batch chart draw. It runs
on `POST /api/match/compute/batch/{id}` (add new targets only) and
`/rematch/batch/{id}` (remove and recompute)
([match_routes.py](../../server/backend/src/mascope_backend/api/routes/match/match_routes.py)).
Editing a collection's membership sets its batches to `rematch`
(`update_target_collection` in
[target_collections_controller.py](../../server/backend/src/mascope_backend/api/controllers/target/collections/target_collections_controller.py),
step 6); attaching a collection to a batch does the same. Nothing here can
read a `reference_compound` row.

### 2.4 Lists in the app

Before phase 0, nothing (read on 2026-10-23). The backend read path,
[api/new/reference/service.py](../../server/backend/src/mascope_backend/api/new/reference/service.py),
served annotation (`annotate_formulas`, `known_listings`) and registered no
router, and in the UI a list appeared only as the **listed as** name on an
assignment row
([referenceListings.js](../../server/frontend/src/lib/referenceListings.js)).

Phase 0 added the two routes, `GET /api/reference/sources` and a source's
species
([api/new/reference/routes.py](../../server/backend/src/mascope_backend/api/new/reference/routes.py)),
and the Reference lists dialog (section 5.3). The lists are still loaded by
the developer CLI
([cmd/reference/main.py](../../tooling/cli/src/mascope_cli/cmd/reference/main.py))
or the backend scripts `reference_seed` and `reference_sync` inside the
container, and inspected with `mascope reference status`.

### 2.5 Target management as it is clicked

- The lower-left pane ([MatchCollectionTable.vue](../../server/frontend/src/lib/panes/PaneBrowserMatch/MatchCollectionTable.vue))
  lists the focused batch's collections with their scores and one action,
  create. Attaching an existing collection is **Edit batch targets** on the
  batch's context menu, which opens
  [DialogBatchOp.vue](../../server/frontend/src/lib/dialogs/DialogBatchOp/DialogBatchOp.vue)
  on its Targets tab ([PaneSelectTargets.vue](../../server/frontend/src/lib/dialogs/DialogBatchOp/PaneSelectTargets.vue)),
  or **Edit batches** on the collection's context menu, which opens
  [DialogTargetCollectionOp.vue](../../server/frontend/src/lib/dialogs/DialogTargetCollectionOp.vue)
  in its `update_batches` mode.
- That dialog is also create and edit: a Compounds tab with a two-pane
  selector (paste, import from another collection or *All compounds*, create
  new) and a Batches tab. It merges compounds by CAS or by formula
  (`findExistingCompound` in [chem.js](../../server/frontend/src/lib/chem.js)),
  which MAS-419 is changing to respect a differing InChIKey.
- Saving flags the batch; the person then clicks the status icon or
  **Process -> Refresh matches**. The user guide spells this out as a
  separate step ([target-collections.md](../user/guides/target-collections.md),
  "Run matching").
- A compound can be added to a collection from an ion row and from the peak
  search ([PopoverTargetCompoundAdd.vue](../../server/frontend/src/lib/dialogs/PopoverTargetCompoundAdd.vue),
  used by `MatchIonTable.vue` and `PanePeakSearch.vue`), but not from an
  assignment or batch-peak row, where the list's name is shown.

### 2.6 Work already planned beside this

- **Environments select lists** (MAS-336, MAS-342, `sample_filters_and_metadata.md`
  section 4.6): `reference_source` gains `applies_to_contexts` and
  `always_active`, and Stage A reads a list for the regimes of the batch's
  samples. It selects what Stage A reads; it does not make a list a target.
- **Seeded calibrant and diagnostic collections per chemistry profile**
  (MAS-312): system-owned collections created at start beside each seeded
  profile. The same shape as a list-backed collection: owned by the system,
  global, with a known origin.
- **Find structure** (MAS-357): a target compound's identity filled from the
  reference rows that share its formula. The reverse bridge of this note,
  one compound at a time.
- **CSV import and export of a collection** (GitHub #747, #748): a file
  format for moving a collection between instances. It is a CSV of its own
  and not the list format (P5, decided 2026-11-22); section 6 says how the
  two relate.
- **The retirement path of the targeted workflow** (MAS-162, decided
  2026-10-27; MAS-83 confirmed the freeze on 2026-11-22):
  the fold of `peak_assignment_paradigm.md` section 5.4. A target match
  becomes a Stage A ledger row, the `match_*` aggregates stop being
  written, the Targets mode and the Match tab retire, and the targeted view
  is frozen meanwhile. Section 4.6 says what that does to this design.
- **Isomers in the dialog** (MAS-419) and **the global admin requirement**
  (#1909) each touch a rule this design leans on, as did **the type
  constraint** (#1491, closed on 2026-12-01); section 10 names each.

---

## 3. Decisions

| # | Decision | Reason |
|---|---|---|
| 1 | A list reaches the targeted path **as a collection**, not by teaching the matcher to read reference rows. | The matcher, the four `match_*` tables, calibration and the SDK all key on `target_isotope` rows. A second expansion path in the matcher would duplicate Stage A's mirror and leave match rows with no target to point at. |
| 2 | A list-backed collection is **materialized**: real compound, ion and isotope rows, created by the path a pasted collection uses. | Zero changes downstream. The cost is the one-time cost of pasting the list, which the dialog already pays for a collection of any size. |
| 3 | A list-backed collection **pins the source version** it was built from. Membership is **read-only** in the app; it changes only by an explicit *Update to version X*. | A collection is what a batch was matched against. A list that changed under a batch would change results no one asked for. The pin names what the results mean, and the update flags the batches as any edit does. |
| 4 | A list-backed collection is **global** (`workspace_id` null), is **created by a global admin or the system**, and is **attached by an editor** of the batch. | A reference source is deployment-wide, so its collection is. The admin rule for global collections already exists (#1909 is the complaint about it, section 10). Attaching is the per-batch act and keeps the editor role it has. |
| 5 | Its **type is TARGETS**. Calibrant and diagnostic collections stay with MAS-312. | A list is a set of analytes. A site that wants a list as calibrants forks it (decision 7) and changes the type. |
| 6 | **Compounds stay shared.** Materialization reuses an existing compound where the identity rule says it is the same (InChIKey, else CAS, else name and formula, the MAS-419 rule), and creates the rest. | "Compounds are shared reference data" is the product's stance, and a list compound picked into a person's own collection is a feature. A second compound table for list compounds would be the two-model problem again, one level down. |
| 7 | **Fork is the existing import.** A person who wants to edit a list's membership creates a collection and imports from the list-backed one. No copy route. | The dialog's *Import existing* with a collection as source already does this. |
| 8 | **The licence gate applies.** A source outside `reference_licenses` is not offered as targets and is not materialized. | A deployment that declined to match a source in Stage A has not accepted its terms for the targeted path either. |
| 9 | **A collection change re-folds the batch.** Attaching or detaching a collection, and updating a list-backed one, re-runs Stage A over the batch's samples with the feature on; with it off the same change runs `/api/match/compute/batch/{id}`, as a refresh does today. Membership edits keep the flag only. | Attaching is the common act and is always followed by the refresh. Under the fold (section 4.6) the refresh is a re-fold, not the legacy compute, and nothing re-folds a batch when its target library changes today: an attach sets the batch to `rematch` and only *Rebuild batch ledger* reads the new library. A membership edit is often one of several. |
| 10 | **Nothing changes in Stage A.** A list-backed collection attached to a batch and the same list active in the mirror produce one reading per peak: the target row wins and the mirror copy is dropped, which is today's precedence. | Section 2.2. The seam phase 3 of `public_database_integration.md` owns stays its own. |
| 11 | **The seed does not create collections.** The Reference lists page, the SDK and the API do. | Materializing the HOM list writes tens of thousands of isotope rows a small site may never match against. Loading a list is an operator's choice already ("nothing loads them unasked"); using one as targets is a second choice. |

---

## 4. The model

### 4.1 A list-backed collection

`target_collection` gains two nullable columns:

| Column | Type | Meaning |
|---|---|---|
| `reference_source_name` | `String(64)`, indexed | the source this collection is built from; null for a collection someone built |
| `reference_source_version` | `String(128)` | the version it was materialized from |

The pair is the source row's natural key (`reference_source.name`,
`.version`), carried as text rather than as a foreign key so the pin
survives `reference sync --prune` deleting the old version row: a collection
whose version is no longer loaded still says what it was. A collection is
list-backed when `reference_source_name` is set. Its name defaults to the
list's label (from the shipped catalogue, `catalogue()` in
[seed.py](../../libraries/reference/src/mascope_reference/seed.py), when the
source is a shipped list; the source name otherwise) and its description to
the list's citation. Both are editable. Type `TARGETS`, `workspace_id` null.

No other table changes. The junction rows are ordinary; the compound rows
are ordinary.

### 4.2 Materialization

A backend service, `materialize_reference_collection(source_name, version)`,
beside the collection controller:

1. Reads the admitted records of the source version through the library's
   query path (`active_join` in
   [query.py](../../libraries/reference/src/mascope_reference/query.py) for
   the active version; the version row by name and version otherwise), under
   the licence gate (`reference_license_gate()` in
   `peak_assignments/service.py`, lifted to a shared place).
2. Maps each record to a `TargetCompoundBase`: formula, name, InChIKey,
   InChI, SMILES, CAS from `xrefs["cas"]` or `xrefs["casrn"]`. A record
   without a name gets its formula as its name, as the dialog does for a
   pasted formula column.
3. Creates the collection and its membership through
   `create_target_collection` with `target_compounds_create`, which runs
   compound dedup and `create_target_ions` for every ionization mechanism.
   A formula the generator rejects is skipped and logged, as it is for a
   pasted row (the `assert_valid_formula` guard in `target_ions_compute.py`).
4. Records `reference_source_name` and `reference_source_version`.

It runs as a background task with a notification, like a rematch: the HOM
list is 573 species times every mechanism through IsoSpec, and a request
that may take tens of seconds should not hold the dialog. The notification
names the collection and how many compounds were created, reused and
skipped.

The radicals of an opt-in list (the monoterpene RO2 list) pass through the
same generator Stage A already runs them through, so no chemistry changes.

### 4.3 Versions and updates

A list-backed collection shows the version it pins. When the source's active
version differs, the collection carries **update available** in the pane,
the dialog and the Reference lists page. *Update to version X* re-runs the
materialization as a diff against the pinned version, through
`update_target_collection`: compounds the new version adds are added,
compounds it dropped are removed from the collection (section 9, P1,
decided 2026-10-29), the pin moves, and the attached batches go to
`rematch` as they do for any membership edit. Existing runs and match rows
are what they were until the person refreshes, which is the stance the
assignment work takes for a changed environment (MAS-342).

Deactivating a source (`mascope reference deactivate`) does not touch its
collection: the collection is the batch's record of what it was matched
against. The page says the source is inactive.

### 4.4 Scope, roles and the licence gate

- Create and update: the global admin role, as for any global collection.
- Attach and detach: the editor role on the batch, as today.
- Membership edits through `PATCH /api/target/collections/{id}` that send
  `target_compound_ids` or `target_compounds_create` are refused for a
  list-backed collection with a message naming *Update to version X*. Name,
  description and batches stay editable.
- Delete: as any global collection; `delete_orphan_compounds` applies.
- A source outside the licence gate is listed on the page with its licence
  and no *Use as targets* action. A collection built before the gate was
  narrowed stays (its rows are in the deployment's own database) and the page
  says the source is now outside the gate.

### 4.5 What matching does with it

Nothing new, on either path. The legacy matcher fetches the collection's
isotopes through the junctions, matches, scores and aggregates them as any
collection's; the collection tag, the ion table, the Match tab and the Batch
chart draw them. Stage A reads the same rows through the same junctions
(`_fetch_known_target_isotopes` in
[sample_inputs.py](../../server/backend/src/mascope_backend/api/new/peak_assignments/sample_inputs.py))
and gates them with the same per-ion parameters, so a list-backed collection
is ledger rows with a `target_compound_id` exactly as a hand-built one is,
which is what makes it a collection under the fold (section 4.6). The per-ion
match parameters (`filter_params`) are editable in the Match tab's drawer as
for any ion, until the drawer moves to the inspector
([peak_assignment_frontend.md](peak_assignment_frontend.md), "Retirement
path").

### 4.6 Reading results under the fold

The targeted workflow retires by the fold
([`peak_assignment_paradigm.md`](peak_assignment_paradigm.md) section 5.4,
decided 2026-10-27 under MAS-162): once peak assignment is on by default
(MAS-80) a target match is the ledger row with `target_compound_id` set, the
`match_*` aggregates stop being written in the release after, and until then
the targeted view - the Targets mode of the lower-left browser
(`MatchCollectionTable.vue`, `MatchIonTable.vue`) and the Match tab - is
frozen: correctness fixes and quick wins, no medium work. This design was
written before that decision and said it did not wait on it. Read against
it:

- **The collection stays the unit of "what to monitor".** Attaching, the
  collection score and the alarm colour are collection-level facts. A
  list-backed collection's compounds carry target ids like any others, so
  the view over ledger rows groups them by collection as it would a
  hand-built one. Phases 0 and 1 stand as written.
- **Phase 2 moved off the Targets mode.** Its *Attach collections* action
  was a header action of `MatchCollectionTable.vue`, which is the
  Targets-mode browser, and its save called the legacy compute route; both
  are what the path retires. The attach UI stays where it is today (the
  batch's context menu and the Targets tab of `DialogBatchOp`), and phase 2
  is the backend hook decision 9 now names: a collection change re-folds
  the batch (section 5.2). *Add to collection* from an assignment row
  (section 5.4) is on the assignment side and stands.
- **Phase 3's third step is the fold's collection step, not a conditional.**
  The collection-level reading - a score per collection and sample, the
  alarm colour, the Batch chart's series - read off ledger rows grouped
  through `target_compound_in_target_collection`. It waits on MAS-80, not
  on MAS-83, and has to say what a collection score is under tiers: today
  it is `match_collection.match_score`, a roll-up of the v1 ion scores;
  under the fold it is a roll-up of evidence or of tier counts, and the
  Assignments-mode Batch chart plots a consensus tier per batch peak with
  no collection series yet
  ([data.js](../../server/frontend/src/lib/charts/ChartBatchAssignments/data.js)).
  That is the one question of this design the fold opens and nothing
  answers; it is written into the step's brief (MAS-460).
- **The measurement moves with the reader.** Phase 1's cost is the isotope
  rows per mechanism; under the fold their reader is the ingest fold and
  *Rebuild batch ledger*, so the measurement times a rebuild of the demo
  batch with the HOM collection attached, beside `compute/batch` for the
  deployments still with the feature off.

---

## 5. Target management on the batch

### 5.1 Attaching, where it is today

Attaching stays where it is: *Edit batch targets* on the batch's context
menu, which opens `PaneSelectTargets` on the Targets tab of `DialogBatchOp`,
and *Edit batches* on the collection's. A second header action on the
collections pane was planned here and is withdrawn: the pane is the
Targets-mode browser, which the retirement path freezes and then retires
(section 4.6). What phase 2 adds to `PaneSelectTargets` is the grouping:
**Reference lists** above the person's collections, each list-backed row
with a list glyph, its version and *update available* where it applies; the
type filter and search stay. The dialog's save is what re-folds (section
5.2).

The row of a list-backed collection in the pane shows the same glyph, and
its context menu ([collectionContextMenu.js](../../server/frontend/src/lib/panes/PaneBrowserMatch/stores/collectionContextMenu.js))
offers *Update to version X* when one is available; *Edit* opens the dialog
with the Compounds tab read-only (section 5.5). Both are the size of a quick
win, which is what the frozen view takes.

### 5.2 A collection change re-folds the batch

Today a change to a batch's collections sets the batch to `rematch`
(`update_sample_batch` in
[sample_batches_controller.py](../../server/backend/src/mascope_backend/api/controllers/sample/batches/sample_batches_controller.py),
step 5) and matching runs when the person clicks the status icon or
*Process -> Refresh matches*. On the assignment side nothing reacts to the
flag: the ingest fold read the target library when each sample was folded,
and the only thing that reads a changed library afterwards is *Rebuild batch
ledger* (`rebuild_batch_ledger` in
[batch_peaks_controller.py](../../server/backend/src/mascope_backend/api/new/peak_assignments/batch_peaks_controller.py)).
Decision 9 closes that gap. When the batch's collections change through
`PATCH /api/sample/batches/{id}`, and when a list-backed collection is
updated to a newer version (section 4.3), the controller re-folds the
batch's samples with the feature on - the rebuild's path, or a narrower
re-fold of Stage A alone if the phase 1 measurement says a rebuild is too
costly for an attach - as a background task with the batch's spinner and
the completion toast; a detached collection's rows leave the ledger on that
fold. With the feature off the same change runs
`POST /api/match/compute/batch/{id}`, which also removes a detached
collection's matches on its way: today's behaviour, minus the click. A
membership edit in the collection dialog keeps today's flag-only behaviour.

### 5.3 The Reference lists page

A new tab in the sidebar menu ([SidebarMenu.vue](../../server/frontend/src/lib/toolbars/ToolbarAppFilters/SidebarMenu/SidebarMenu.vue),
beside Workspaces, Notifications, Settings and About), `ReferenceListsPane.vue`,
over a new data store `stores/data/modules/reference.js`. One row per active
source: label, name, version, licence, polarity, radicals allowed, window,
species count, loaded at, and the regimes once MAS-336 records them. A row's
expander lists the species, paged, with name, formula, mass and the DOI a
species carries. Two actions:

- **Use as targets** (admin): creates the list-backed collection
  (section 4.2). Afterwards the row links to the collection and says which
  version it pins.
- **Update targets to this version** (admin): when the collection pins an
  older version.

A source outside the licence gate is shown with its licence and no action.
A person who is not an admin sees the page and the collections, and attaches
them from the Targets panel.

Built (MAS-454) as a dialog behind a **Reference lists** button in the Data
section of Settings, `lib/dialogs/DialogReferenceLists/`, instead of a sidebar
tab of its own: the owner's call on that issue.

### 5.4 Promote from an assignment row

The assignment ledger ([PaneBrowserAssignment.vue](../../server/frontend/src/lib/panes/PaneBrowserMatch/PaneBrowserAssignment.vue))
and the batch ledger ([PaneBrowserBatchPeaks.vue](../../server/frontend/src/lib/panes/PaneBrowserMatch/PaneBrowserBatchPeaks.vue))
gain a row action, **Add to collection**, that opens
`PopoverTargetCompoundAdd.vue` with the row's neutral formula and, where the
row is *listed as* a list compound, that identity's name and InChIKey. The
popover gains `name` and `inchikey` props and otherwise behaves as it does
from an ion row: it reuses an existing compound where the identity rule
matches and offers the batch's collections (not a list-backed one, whose
membership is read-only) as the destination. This is the path from
discovery to monitoring: what a run found and a list named becomes a target
in the person's own collection, with its structure.

### 5.5 The collection dialog

Two changes, both small beside the UX review's rebuild (MAS-156):

- For a list-backed collection the Compounds tab is read-only: the table of
  members, a banner naming the source and version, and a link to *Update to
  version X* when one is available. The Batches tab works as today.
- *Import existing*'s source select groups **Reference lists** above the
  person's collections, so a fork is one pick.

---

## 6. API, SDK and CLI surface

| Surface | Route or call | Phase |
|---|---|---|
| Reference sources | `GET /api/reference/sources`: the active sources with label, name, version, licence, polarity, `allow_radicals`, `known_window`, `record_count`, `ingested_at`, whether the licence gate admits it, and the id and pinned version of its collection if one exists. A new router in `api/new/reference/routes.py` (prefix `/api/reference`), registered in [api/routes/__init__.py](../../server/backend/src/mascope_backend/api/routes/__init__.py). Any signed-in user. | 0 |
| Source species | `GET /api/reference/sources/{name}/compounds?version=&page=&limit=`: the records of a version, paged. | 0 |
| Create from a list | `POST /api/target/collections/from-reference` body `{source_name, version?, target_collection_name?}`, admin, `202` with a notification. | 1 |
| Update from the list | `POST /api/target/collections/{id}/update-from-reference`, admin, `202`. | 1 |
| Membership guard | `PATCH /api/target/collections/{id}` refuses `target_compound_ids` and `target_compounds_create` on a list-backed collection. | 1 |
| Collection read | `GET /api/target/collections` and `/{id}` carry the two new columns and `reference_update_available`. | 1 |
| SDK reads | `mascope.reference.sources()` and `.compounds(source_name)` in a new `resources/reference.py`. | 0 |
| SDK writes | `mascope.collections.from_reference(source_name, version=None, name=None)` and `.update_from_reference(collection_id)` in [collections.py](../../libraries/sdk/src/mascope_sdk/resources/collections.py); the role table in [docs/user/sdk/index.md](../user/sdk/index.md) gains both rows. | 1 |
| CLI | Nothing new. `mascope reference status` cannot say whether a source is in use as targets without the library reading target tables, which crosses the ownership boundary (`libraries/reference/README.md`). The page and the SDK are the surfaces. | - |

**Relation to CSV import and export (#747, #748).** A list file (schema 2,
[peaklist.py](../../libraries/reference/src/mascope_reference/peaklist.py))
is a portable, licensed, versioned description of a published compound
list, and `mascope reference sync peaklist` loads one as a source. It is
not the format a person's collection travels in (P5, decided 2026-11-22):
its species have no InChIKey or CAS key, a list needs a licence and a
reference with a DOI or an ISBN, and a loaded list is read by Stage A with
the authority of a published one, which a target library does not have. A
collection is exported as a CSV of its own (formula, name, CAS, InChIKey,
InChI, SMILES and a reference column, under the column names of the
`custom` adapter) and imported straight into a collection through the path
a pasted collection uses; the import writes no reference source and the
collection it makes is not list-backed. Not in this plan's phases; a step
of its own after phase 1 (MAS-451).

---

## 7. Schema changes

| Table | Change | Phase |
|---|---|---|
| `target_collection` | `reference_source_name` (`String(64)`, nullable, indexed), `reference_source_version` (`String(128)`, nullable) | 1 |

One Alembic migration under
[server/backend/alembic/versions/](../../server/backend/alembic/versions/),
additive, with the parity test the suite runs over new columns. No change to
`target_compound`, the junctions, or the `reference_*` tables. MAS-336's two
columns on `reference_source` are its own migration and this design reads
them when they exist.

---

## 8. Phases

Each phase is one or two PRs and lands on its own. The file lists are what a
brief for the step names; a step's own reading may add to them.

### Phase 0 - the reference sources API and the Reference lists page

**Built** (MAS-453 to MAS-455). The page became a dialog instead of a
sidebar tab (section 5.3); the rest of this plan is kept as it was written.

**Content.** `GET /api/reference/sources` and `/{name}/compounds`; the
`reference` data store; `ReferenceListsPane.vue` as a sidebar tab, read-only
(no actions yet); the SDK `reference` resource.

**Where.**
`server/backend/src/mascope_backend/api/new/reference/routes.py` (new),
`api/new/reference/service.py` (a `sources()` reader beside the annotation
readers; the label from `mascope_reference.seed.catalogue`),
`api/routes/__init__.py`;
`libraries/reference/src/mascope_reference/query.py` if a sources listing
belongs in the library rather than the backend;
`server/frontend/src/stores/data/modules/reference.js` (new) and
`stores/data/index.js`,
`server/frontend/src/lib/toolbars/ToolbarAppFilters/SidebarMenu/ReferenceListsPane.vue`
(new), `SidebarMenu.vue`, `index.js`;
`libraries/sdk/src/mascope_sdk/resources/reference.py` (new),
`libraries/sdk/src/mascope_sdk/client.py`;
`docs/user/guides/reference-lists.md` (a section on seeing what is loaded),
`docs/maintaining.md` ("Loading reference chemistry data" links the page),
`docs/user/sdk/index.md`; a `changelog.d` fragment.

**Verify.** Backend: `server/backend/tests/integration/api/reference/`
(new): the route lists active sources only, carries the licence verdict,
pages the species, and a user outside every workspace can read it (it is
deployment data). Frontend unit: `server/frontend/tests/unit/lib/` a spec
for the pane's rows and the licence state. SDK:
`libraries/sdk/tests/test_contract.py` gains the two reads. e2e on the demo
stack (its seed loads the default lists): the page lists the HOM list with
573 species.

**Size.** S-M.

### Phase 1 - list-backed collections

**Content.** The two columns and their migration; the materialization
service and its notification; `from-reference` and `update-from-reference`;
the membership guard; *update available*; *Use as targets* and *Update
targets* on the page; the read-only Compounds tab and the grouped import
source in the dialog; *Update to version X* in the collection context menu;
the SDK writes.

**Where.**
`server/backend/src/mascope_backend/db/models.py` (`TargetCollection`),
one file under `server/backend/alembic/versions/`,
`api/models/target/collections/target_collection_pydantic_model.py`,
`api/controllers/target/collections/target_collections_controller.py`
(the guard in `update_target_collection`; the new service beside it, e.g.
`collections/lib/reference_materialize.py`),
`api/routes/target/collections/target_collections_routes.py`,
`api/new/peak_assignments/service.py` (lift `reference_license_gate` to a
shared module both paths import),
`api/new/reference/service.py` (the version row by name and version);
`server/frontend/src/lib/dialogs/DialogTargetCollectionOp.vue`,
`lib/panes/PaneBrowserMatch/MatchCollectionTable.vue`,
`MatchCollectionContextMenu.vue`, `stores/collectionContextMenu.js`,
`lib/toolbars/ToolbarAppFilters/SidebarMenu/ReferenceListsPane.vue`,
`lib/constants.js` (the glyph);
`libraries/sdk/src/mascope_sdk/resources/collections.py`;
`docs/user/guides/target-collections.md`, `docs/user/guides/reference-lists.md`
(a loaded list can be targets, and what the pin means for a re-sync),
`docs/user/concepts/index.md` ("Targeted analysis"),
`docs/user/sdk/index.md`; a `changelog.d` fragment.

**Verify.** Backend, on the LAN agent host:
`tests/integration/api/target/test_target_collection_from_reference.py`
(new): creating from the demo's HOM source materializes every admitted
species with ions for every mechanism, reuses a compound that exists under
the identity rule, skips and logs a formula the generator refuses, sets the
pin; a second create for the same source is refused; the guard refuses a
membership edit and allows a rename and a batch change; an update to a newer
version adds, removes (per P1) and moves the pin and sets the batches to
`rematch`; a source outside `reference_licenses` is refused; a non-admin is
refused. `tests/migrations/` parity. **A measurement, before the PR is
opened:** the time and the row counts for materializing the HOM list and the
contaminants list against the demo's mechanism set, the time of a *Rebuild
batch ledger* of the demo batch with the HOM collection attached (the
fold's reader of the rows, section 4.6) and the time of `compute/batch` on
the same batch for the deployments still with the feature off, recorded in
the PR. Frontend unit:
`tests/unit/lib/dialogTargetCollectionOp.spec.js` (read-only tab, grouped
import source), the pane spec (actions by role and licence). SDK:
`tests/test_writes.py`. e2e: `tests/e2e/target-collection.spec.js` creates
the collection from the page through the `api` fixture, attaches it to the
`scratch` batch, and sees its tag in the pane.

**Size.** M-L.

### Phase 2 - a collection change re-folds the batch, and promote from a row

**Content.** The backend hook of decision 9: a change to a batch's
collections, and an update of a list-backed collection, re-fold the batch
with the feature on and run `compute/batch` with it off; the grouped list
and the glyph in `PaneSelectTargets`; *Add to collection* on assignment and
batch-peak rows with the identity prefilled. No new action on the
collections pane and no new dialog (section 4.6).

**Where.**
`server/backend/src/mascope_backend/api/controllers/sample/batches/sample_batches_controller.py`
(the step that sets `rematch`),
`api/new/peak_assignments/batch_peaks_controller.py` (`rebuild_batch_ledger`,
the re-fold it reuses or narrows),
`api/controllers/target/collections/target_collections_controller.py` (the
update path of section 4.3);
`server/frontend/src/lib/dialogs/DialogBatchOp/PaneSelectTargets.vue` (the
grouped list and the glyph; reused, not forked),
`stores/data/modules/batch.js`,
`lib/panes/PaneBrowserMatch/PaneBrowserAssignment.vue`,
`PaneBrowserBatchPeaks.vue`, `lib/dialogs/PopoverTargetCompoundAdd.vue`
(`name` and `inchikey` props), `lib/referenceListings.js` (the identity a
row offers); `docs/user/guides/target-collections.md` ("Attach or detach an
existing collection" and "Run matching" become one section),
`docs/user/_help/matching.md`; a `changelog.d` fragment.

**Verify.** Backend, on the LAN agent host: attaching a collection to a
batch that has samples, feature on, re-folds it and the collection's
compounds appear as ledger rows with their `target_compound_id` without a
rebuild; detaching removes them on the next fold; the same attach with the
feature off runs the legacy compute and the `match_*` rows appear, as
today. Frontend unit: the dialog's grouping, the popover's prefill from a
listed row and from an unlisted one. e2e on the demo stack: attach a
collection from the batch's context menu and see the spinner, the
completion toast and the collection's tag without clicking the status icon;
promote a listed assignment row into a scratch collection and find the
compound in it with its InChIKey.

**Size.** M.

### Phase 3 - convergence

Three steps, each waiting on another plan and briefed when that plan is
there:

- **Environments suggest list collections** (after MAS-342). When the
  batch's environments select lists for Stage A, the Targets panel offers
  the lists' collections as suggestions. Not auto-attached (P4).
- **Seeded profile collections share the mechanism** (with MAS-312). A
  collection the system seeds beside a chemistry profile is system-owned
  and global as a list-backed one is; the two should share whatever marks
  a collection as owned by the system rather than a person, and the
  read-only treatment in the dialog.
- **Results read off assignments** (the fold's collection step; after
  MAS-80). The collection view over `peak_assignment` rows where
  `target_compound_id` is set, grouped by collection: a score per collection
  and sample, the alarm colour and the Batch chart's series, with
  list-backed collections carried unchanged. Its brief defines the
  collection score under tiers (section 4.6) and says what of
  `target_ion.filter_params` survives and where.

---

## 9. Decisions for the plan owner

Each was a call, not a task, and the phase named waited on it. All six are
taken.

- **P1. Removal on update.** When a newer list version drops a species,
  does *Update to version X* remove the compound from the collection, or
  only add? *Decided on 2026-10-29 (MAS-447):* remove, through
  `update_target_collection`, so the
  collection is the list at that version and nothing else; the match rows go
  as they do for any removal (#1492, which questioned that path, was closed
  without reworking it: section 10).
  Phase 1.
- **P2. Who creates.** Admin only, as for every global collection, or may
  an editor create a workspace-scoped copy from the page? *Decided on
  2026-10-29 (MAS-448):* admin only; a copy per workspace multiplies 573
  compounds' ions per workspace
  and leaves several pins to update. Editors attach. Phase 1.
- **P3. List compounds in the *All compounds* picker.** Materializing the
  HOM list adds hundreds of formula-named compounds to the shared pool the
  dialog's *All compounds* source lists. Hide compounds that belong only to
  list-backed collections behind a toggle, or show them? *Decided on
  2026-10-27 (MAS-449):* show them; picking a list's compound into one's
  own collection is the point of
  sharing, and the search field narrows. Revisit if the picker proves noisy.
  Phase 1.
- **P4. Environments and attachment.** When MAS-342 lands and environments
  select lists for Stage A, should the batch's Targets also follow? *Decided
  on 2026-11-22 (MAS-450):* suggest, never attach unasked, consistent with
  "re-run nothing unasked" (MAS-107). Attaching runs matching, so an
  automatic attach would be an automatic match. Phase 3, MAS-463.
- **P5. Export as a list file.** Should a collection export as a schema 2
  list file, making the list format the answer to #747 and #748? *Decided
  on 2026-11-22 (MAS-451):* no. A collection travels as a CSV of its own,
  which imports straight into a collection and carries formula, name,
  InChIKey, CAS and reference; a user's library does not travel as a
  reference list. The list format has no InChIKey or CAS key and demands a
  licence and a DOI or ISBN, and a list carries authority the engine acts
  on where a target library carries none. The leaning here was yes; no
  export at all was also set aside. A step of its own after phase 1
  (MAS-451, which closes #747 and #748). Not in these phases.
- **P6. The seed and the demo.** Should the demo (`mascope demo`,
  `seed_reference_demo.py`) create a list-backed collection so the shipped
  experience shows one? *Decided on 2026-10-27 (MAS-452):* yes, the
  contaminants list (50 species), and possibly the HOM list as well,
  depending on what the measurement in phase 1 (MAS-457) says each costs.
  Phase 1.

---

## 10. Costs and risks

- **Isotope rows.** A collection's isotopes are persisted per mechanism.
  The HOM list is 573 species; a CIMS deployment with a few dozen mechanisms
  is tens of thousands of ions and more isotopes. Stage A pays the same
  expansion in memory and caps its cache at eight frames; this persists it.
  The phase 1 measurement bounds it before the design is committed to; if it
  is too large, the fallback is to generate ions only for the mechanisms of
  the batches the collection is attached to, which is a change to
  `create_target_ions` with its own brief.
- **Matching time.** Both readers' cost scales with the attached isotopes:
  the legacy matcher's, and Stage A's on the ingest fold and *Rebuild batch
  ledger*. The same measurement records a rebuild and `compute/batch` on
  the demo batch with the HOM collection attached. The fetch already
  filters by the sample's polarity and mechanisms.
- **Compound collisions.** Under decision 6 a list compound that matches a
  person's compound by the identity rule is the same row. Editing it edits
  both collections' member. The compound dialog can say which collections a
  compound belongs to (`fetch_compound_collections_and_batches` exists);
  phase 1 should show it there. MAS-419's InChIKey rule reduces false
  merges; a list species without a structure and a user compound of the
  same formula and name still merge, which is what sharing means.
- **Removal cascade.** Updating a list that dropped species removes them
  (P1) through the existing match-removal path. #1492, which questioned
  that path's cascade deletes and its aggregates after a partial update,
  was closed as not planned on 2026-11-22, under the freeze of the legacy
  path, and the path was not reworked. Its concern was not examined before
  the close, so it stays a risk wherever a refresh still removes match
  rows, with peak assignment on or off, until the aggregates are retired
  (`peak_assignment_paradigm.md` section 5.4, step 2). `match_isotope`
  stays after that step; whether any of the concern outlives it there has
  not been looked at.
- **Roles.** #1909 complains that a system-workspace collection needs the
  global admin role. Decided on 2026-12-01 (MAS-1430): an editor of an
  instrument's workspace may create a collection scoped to that workspace,
  which the route already allows and the dialog still hides; MAS-1430
  changes the dialog. Decision 4 is untouched: a list-backed collection is
  global and made by an admin (P2).
- **The type constraint.** The batch-type constraint allows `TARGETS` on
  analysis and acquisition batches, which is what a list is attached to.
  #1491, which asked for the constraint to go, was closed on 2026-12-01: the
  case it named had shipped in v1.0.0, and the one refusal left, a
  `CALIBRANTS` collection on an acquisition batch from the collection side,
  stays. Nothing here changes.
- **The licence gate narrowed later.** A collection built under a wider
  gate stays; its rows are the deployment's own. The page says so; nothing
  deletes data.
- **Prune.** `reference sync --prune` deletes the old version's rows.
  The pin is text, so the collection still names its version; *Update*
  then diffs against the live collection rather than the pruned source.
- **The retirement path.** Section 4.6. Phases 0 to 2 add nothing to the
  Targets mode or the Match tab; the fold moves the collection view, not
  the collection, and the collection score under tiers is the one question
  it leaves this design.

---

## 11. How this touches the related designs

- **`public_database_integration.md`**: its phase 3, the Stage A seam, is
  untouched. The known set and its precedence rule are what make decision
  10 free: a list that is both a mirror source and an attached collection
  reads once per peak. The question the seam's design left open, whether
  "the target owns the id, the reference adds the name" matches how
  targeted alarms and collections should behave, is answered here: the
  collection owns the target id and the alarm; the mirror adds the name.
  Its phase 5 (productization, partly shipped) gains in phase 0 here the
  first surface for the sources themselves, beside the identities the
  ledger already shows; GitHub #2508 and MAS-373 carry the phase.
- **`docs/user/guides/reference-lists.md`**, the user page the retired
  `reference_data_authoring.md` became: gains a section saying a loaded
  list can be used as a target collection from the Reference lists page,
  and what the pin means for a re-sync.
- **`peak_assignment_paradigm.md`**: section 5.4's fold is where phase 3's
  third step lands, in the shape section 5.1 gives it, targeted analysis as
  a filtered view; a list-backed collection is a collection there.
- **`sample_filters_and_metadata.md`**: its section 4.6 selects lists for
  Stage A by environment; this design adds the suggestion step (phase 3,
  P4) and nothing to its schema. Its phase 3 columns on `reference_source`
  are shown on the Reference lists page when present.
- **`chemistry_profiles.md`**: section 4.4's `reference_tags` seam is now
  MAS-342's; unchanged by this note.
- **`ux_review_2026_10.md`**: M2 (one dialog grammar) rebuilds the dialog
  this design adds a read-only mode to; D2 (the retirement path, answered
  2026-10-27) is read in section 4.6 here, and phase 2 no longer adds a
  dialog of its own.
- **MAS-312** (seeded calibrant and diagnostic collections): the second
  user of a system-owned global collection; phase 3's second step aligns
  the two.
