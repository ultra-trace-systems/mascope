`ULTRA TRACE MASCOPE - DESIGN DOC - CHEMISTRY PROFILES FOR PEAK ASSIGNMENT`

# Reagent-Ion Chemistry Profiles & Chemistry Context: Design & Plan

- **Status:** building
- **As of:** 2026-11-13
- **Tracked in:** [Assignment quality plan](https://linear.app/ultra-trace/project/assignment-quality-plan-553f4854192c) (Linear: MAS-59, MAS-61, MAS-63, MAS-65; MAS-328 the mismatched-context harm bound; MAS-342 is where 4.4's `reference_tags` activation lives)
- **What:** Reagent-ion chemistry profiles and chemistry contexts as the unit a run searches under.

## Purpose

The peak-centric engine currently treats every spectrum as generic small-molecule
chemistry: one universal element grid, one universal plausibility model, one
hand-typed adduct panel. But a CIMS measurement is not generic — the **reagent
ion system** (Br⁻, NO₃⁻, I⁻, uronium, …) determines which adducts exist, which
elements are reachable, and which bright peaks are reagent clusters rather than
analytes; and the **sampled matrix** (ambient air, chamber, indoor air, water, …)
determines which formulas are plausible at all. Today none of that knowledge
reaches the engine, so it wastes candidate space on impossible chemistry and
cannot use the strong priors an analyst applies instinctively.

This document designs **chemistry profiles**: first-class, versioned objects
that carry reagent-system and matrix knowledge into every stage of assignment.
It is the concrete plan for the confidence architecture's L3 evidence layer
("ionization/reagent priors",
[assignment_confidence.md](assignment_confidence.md) §2), the chemistry half of
the acquisition-method redesign
(the `IonizationSetup` row of the target model in
[ingest_routing_and_splitting.md](ingest_routing_and_splitting.md) phase 8, carried
there from the retired `ionization_method_config.md` §4.3), and the
"reuse peaky's context presets" item of the paradigm plan
([peak_assignment_paradigm.md](peak_assignment_paradigm.md) Phase 2). The
profile system itself is a **harvest of peaky**
([github.com/ultra-trace-systems/peaky](https://github.com/ultra-trace-systems/peaky)),
whose two-axis profile model has been proven on real Br⁻/uronium/NO₃⁻/I⁻
campaigns; per the settled decision in the paradigm doc (§5.2), we port the
logic and data, not the runtime.

---

## 1. Current state

### 1.1 The channels chemistry flows through today

| Channel | Home | Limitation |
|---|---|---|
| Adduct panel | `IonizationMode.ionization_mechanism_ids` → notation strings ([models.py](../../server/backend/src/mascope_backend/db/models.py)) | Free-text, filename-token routed, zero seeded rows — a fresh instance cannot ingest until someone hand-types `[M+H]+`. No priors, no reagent semantics. |
| Element grid (Stage B) | `PeakAssignmentConfig.formula_ranges`, default `DEFAULT_FORMULA_RANGE = "C0-100 H0-100 O0-100 N0-100"` ([cheminfo/config.py](../../server/backend/src/mascope_backend/api/new/cheminfo/config.py)) | One generic box for all chemistry. No S/halogens by default, yet 100 O — neither CIMS-correct nor cheap. Per-run string, nothing supplies a chemistry-aware default. |
| Chemical plausibility | `formula_plausibility` ([heuristic_filter.py](../../libraries/tools/src/mascope_tools/composition/heuristic_filter.py)) — Seven Golden Rules, universal Kind & Fiehn bands | Matrix-agnostic by design. Ambient-air HOM chemistry, indoor siloxanes, and PFAS all get the same bands. |
| Known-compound set (Stage A) | curated targets + reference mirror via `iter_known_compositions` ([known.py](../../libraries/reference/src/mascope_reference/known.py)) | The mirror window is hardcoded: `DEFAULT_ELEMENTS = {C,H,N,O,S}`, `DEFAULT_MAX_CARBON = 40`, `DEFAULT_MAX_MASS = 700`. Every active source applies to every run — no notion of "this list is for monoterpene oxidation studies". |
| Calibration + adduct weights | `assignment_calibration` keyed `(instrument, score_version)` ([calibration_store.py](../../server/backend/src/mascope_backend/api/new/peak_assignments/calibration_store.py)) | Its own docstring says a curve is valid "per instrument, per reagent chemistry", but the key cannot express the reagent chemistry (the retired `ionization_method_config.md` §2.3 and §8.2, in git history). |
| Labelled reagents | `CUSTOM_ELEMENTS` ([custom_elements.py](../../libraries/tools/src/mascope_tools/composition/custom_elements.py)) — `^N` only, purity 0.98 as a module constant | Isotope-labelled reagent chemistry (¹⁵N-nitrate) is code, not configuration. |

### 1.2 The seams already reserved for this work

The codebase has been leaving hooks exactly where profiles land:

- **`role='reagent'` is declared and never written.** The model and
  `AssignmentRole` vocabulary reserve it;
  [engine.py](../../server/backend/src/mascope_backend/api/new/peak_assignments/engine.py)
  explicitly defers it ("a dedicated reagent role is a later phase"). In a CIMS
  spectrum the reagent clusters are the *brightest* peaks; today they are
  assigned as analytes or left unexplained.
- **`rule_known_chemical_space` returns all-True** with a TODO ("requires
  access to some chemical database") — the reference mirror now exists but is
  wired only as a Stage A match source, not as a Stage B prior.
- **`resolve_ionization_modes_by_peaks` is a `NotImplementedError` stub**
  ([ionization/modes/util.py](../../server/backend/src/mascope_backend/api/new/ionization/modes/util.py))
  — data-driven routing needs exactly the reagent fingerprints a profile
  carries.
- **Per-adduct corroboration weights are hand-fit provisional data**
  (`PROVISIONAL_ORBITRAP`,
  [calibration.py](../../libraries/tools/src/mascope_tools/composition/calibration.py)):
  `{"[M+Br]-": 1.63, "[M+NH4]+": 0.49, "[M+CH4N2O+H]+": 0.49, …}` — measured per
  reagent chemistry, stored per instrument.
- **`acquisition_params` are captured on ingest and consumed by nothing**
  (Phase 0 item 1 of the ionization redesign, PR #1723) — the observed-physics
  half of routing is already in `.props`, waiting for a consumer.

### 1.3 What peaky has proven

peaky's chemistry knowledge factors into **two orthogonal axes**, both frozen
dataclasses (`peaky/chem/profiles.py`, `peaky/chem/contexts.py`):

- **`ReagentProfile`** — the measurement chemistry. Five built-ins (BR, UR,
  NO3, NO3_15N, IODIDE), each: polarity, analyte adduct channels, an element
  grid (`"C0-40 H0-80 N0-3 O0-18 S0-2 Cl0-2 Br0-2"` for BR), a reagent-ion
  regex, a detection adduct for auto-selection, a default context, and for
  labelled reagents an isotope + purity (98% ¹⁵N).
- **`ContextProfile`** — the matrix prior. Nine built-ins (ambient-air,
  chamber, indoor-air, object-headspace, combustion, water, food, uronium,
  none), each: Van Krevelen windows (ambient: H/C 0.7–2.75, O/C 0–1.5,
  N/C 0–0.4, DBE/C 0–0.75, computed on `Heff = H+F+Cl+Br+I`, `Ceff = C+Si`),
  heteroatom caps (max N/S/P/F/Si/Cl/Br/I), minimum-carbon scaffolds
  (`min_C_for = {"Br": 5, "Cl": 5, "F": 3}`), an explicit carbon-free
  inorganic allowlist (HNO₃, H₂SO₄, HOBr, IO₃⁻ …), and the contaminant
  families that may be opened (organosulfate, siloxane/PDMS, glycol/PEG,
  phthalate, fluorinated, …) — each family an *additive element budget*, e.g.
  `pdms: {Si: (4,12), O: (3,14), C: (8,26), H: (18,78)}`.

Around the axes sits supporting machinery, all of it relevant here: a
reagent-cluster library builder (Rₙ⁻ series, hydrates, oxides, isotopologues)
that labels and locks reagent peaks; curated reference peaklists as
self-describing JSON with provenance (an 830-species α-pinene HOM list gated to
oxidation contexts; a 59-species always-active instrument-contaminant list); a
per-heteroatom complexity prior waived when the element's diagnostic isotope
(³⁷Cl, ⁸¹Br, ³⁴S, ²⁹/³⁰Si) is confirmed — never waived for the reagent element;
decoy-controlled homolog-series detection that must beat random-offset decoys
(≥12 links, ≥3× enrichment) before a contaminant family opens; and
certified-neutral discovery (two independent ion channels back-calculating to
one neutral certify a core mass before an expanded element box is searched).

The load-bearing observation for porting: **the profile axes and most of the
chemistry are pure** (`peaky/chem/*` imports nothing beyond stdlib/pandas, has
its own tests, and the element-range strings use the same grammar as
`element_count_ranges`), while the pass pipeline is coupled to peaky's ledger
frame. So we port the *knowledge* (axes, presets, cluster grammar, series
units, peaklists) and the *ideas* (locking, waivers, decoy gates), and leave
the pass orchestration behind — Mascope already has its own arbitration, tiers,
calibration, and verification loop.

---

## 2. The design: two orthogonal profile axes

A **chemistry profile** is the pair (reagent profile, chemistry context). They
stay separate objects because they answer different questions, attach at
different scopes, and change at different cadences:

| | **ReagentProfile** | **ChemistryContext** |
|---|---|---|
| Answers | "How was this measured?" | "What was sampled?" |
| Owns | polarity, adduct channels (+ priors), reagent-ion cluster grammar, detection fingerprint, isotope labelling/purity, element grid | ratio windows, heteroatom caps, min-C scaffolds, inorganic allowlist, contaminant families, reference-list activation, grid refinements |
| Attaches to | the sample, via its ionization mode (routing already exists) | the run, with a batch/workspace default (an interpretation choice, re-runnable) |
| Changes when | the instrument's ion source chemistry changes | the analyst reinterprets the campaign |
| Ionization-redesign fate | absorbed into `IonizationSetup` ([ingest_routing_and_splitting.md](ingest_routing_and_splitting.md) phase 8, target model 4.3) | stays its own object, referenced by run config |

Keeping the axes separate avoids the combinatorial explosion (5 reagents × 9
contexts as 45 flat profiles) and matches how the science composes: Br⁻ CIMS on
ambient air and Br⁻ CIMS in a chamber share every reagent fact and differ only
in matrix priors.

**Relationship to the ionization redesign.** This is deliberately *not* a third
competing model of "ionization mode". The ReagentProfile is the chemistry
payload that `IonizationSetup` was always going to need — adducts with priors,
reagents with purity as configuration, overrides — plus the CIMS-specific
grammar (cluster series, detection fingerprints) that §4.3 did not yet specify.
Until the ionization redesign's Phase 1 lands (versioned setups, structured
adducts), the ReagentProfile ships as its own small table FK'd from
`ionization_mode`; when `IonizationSetup` arrives, the profile's columns move
into it and the FK collapses. The ChemistryContext is independent of that
migration entirely.

---

## 3. Data model

### 3.1 Tables

**`reagent_profile`** — append-only versioned (same pattern as
`assignment_calibration`: `is_active` + supersession, stamped by version):

| column | meaning |
|---|---|
| `reagent_profile_id`, `version`, `is_active`, `supersedes_id` | identity + versioning |
| `name`, `label`, `description` | `"BR"`, "Bromide CIMS" |
| `polarity` | `+` / `-` |
| `adducts` (JSON) | ordered notation list with optional per-adduct prior weight, e.g. `[{"notation": "[M+Br]-", "prior": null}, …]` |
| `element_ranges` | grid string, existing grammar: `"C0-40 H0-80 N0-3 O0-18 S0-2 Cl0-2 Br0-2"` |
| `reagent_formula`, `reagent_charge` | the reagent ion, e.g. `Br`, −1 |
| `cluster_grammar` (JSON) | which cluster series to enumerate: homomultimers Rₙ, hydrates R·(H₂O)ₖ, oxides ROₙ, acid adducts R·(HX)ₖ, positive `[Rₙ+H]+` — bounds per series |
| `detection` (JSON) | fingerprint for auto-selection: mechanism notations and/or cluster m/z whose presence implies this profile |
| `label_isotope`, `label_purity`, `label_max` | labelled reagents (¹⁵N-nitrate: `^N`, 0.98, 2) — hoists the `CUSTOM_ELEMENTS` constant into configuration |
| `default_context_id` | the context this reagent is typically used with |

**`chemistry_context`** — append-only versioned, same mechanics:

| column | meaning |
|---|---|
| `chemistry_context_id`, `version`, `is_active`, `supersedes_id`, `name`, `label`, `description` | identity |
| `ratio_windows` (JSON) | `{h_to_c: [0.7, 2.75], o_to_c: [0, 1.5], n_to_c: [0, 0.4], dbe_to_c: [0, 0.75]}`, evaluated on Heff/Ceff |
| `element_caps` (JSON) | `{N: 3, S: 1, P: 0, F: 0, Si: 1, Cl: 2, Br: 2, I: 0}` |
| `min_c_for` (JSON) | `{Br: 5, Cl: 5, F: 3}` + `enforce: "grade" \| "gate"` (see §4.2) |
| `inorganic_allowlist` (JSON) | explicit carbon-free formulas that bypass ratio logic |
| `contaminant_families` (JSON) | named additive element budgets + the evidence required to open each (see §4.6) |
| `reference_tags` (JSON) | which reference-source tags this context activates (§4.4) |
| `known_window` (JSON) | Stage A mirror window: elements, max carbon, max mass — replacing the `known.py` constants |

**Presets ship in the library, instances live in the database.** The built-in
profiles/contexts are frozen dataclasses + data in
`mascope_tools.composition.profiles` (ported from peaky with their tests), and
a seed script (`db/scripts/seed_chemistry_profiles.py`, same pattern as
`seed_reference_demo`) installs them as DB rows. The DB rows are what runs
reference and what users later edit (editing mints a new version); the library
data is the seed and the test fixture, not a runtime lookup. This follows the
established split: `mascope_tools` stays DB-free, the backend owns persistence.

**Routing:** `ionization_mode.reagent_profile_id` (nullable FK) binds the
existing per-sample routing to a profile with zero new routing machinery. A
mode without a profile behaves exactly as today.

### 3.2 Run stamping and reproducibility

`PeakAssignmentConfig` gains `reagent_profile` and `chemistry_context`
references; the *resolved* profile content is snapshotted into
`PeakAssignmentRun.config` JSON, exactly as the rest of the config already is.
This closes the reproducibility hole of the retired
`ionization_method_config.md` §2.3 (in git history) for the
chemistry half: two runs with identical recorded config can no longer differ
because an admin edited the adduct panel in between — the panel is in the
snapshot.

### 3.3 Calibration keying

`assignment_calibration` gains a nullable `reagent_profile` column. First step:
**record** it on every fit and surface a mismatch warning when a run's profile
differs from the active calibration's (cheap, per §8.2 of the ionization doc).
Second step (once per-profile data exists): include it in the active-row lookup
key, so Br⁻-CIMS weights are never applied to a uronium run. The corroboration
weights inside the calibration are already per-adduct; profile keying makes the
store's own "per instrument, per reagent chemistry" docstring true.

---

## 4. Engine integration

Each profile field maps to a specific consumer. The confidence architecture's
design rule holds throughout: **the fit score stays pure** — profiles touch
candidate generation, plausibility, arbitration and priors, never the
measurement.

### 4.1 Stage B candidate generation

`_run_sample_assignment` currently builds `CompositionSearchConfig` from the
sample's mechanisms and the per-run `formula_ranges` string. With profiles:

- element grid default = the reagent profile's `element_ranges` intersected
  with the context's `element_caps` (the per-run override survives, bounded by
  the existing `MAX_FORMULA_RANGE_SPECIES` ceiling);
- adduct channels = the profile's ordered panel (same mechanisms as today, but
  seeded and ordered rather than free-typed);
- labelled-reagent handling (`^N`, purity) comes from the profile instead of
  `CUSTOM_ELEMENTS`.

This is simultaneously a *quality* change (Cl/Br/S reachable under BR, as they
should be) and a *cost* change (`C0-40 H0-80 N0-3 O0-18` is a vastly smaller
search than `C0-100 H0-100 O0-100 N0-100`; enumeration depth is the number of
element species, so tight per-element bounds are the real pruning lever).

### 4.2 Plausibility: the context layer grades, it does not gate

A new graded factor `context_plausibility ∈ [0,1]` multiplies into
`formula_plausibility` alongside the existing universal factors:

- ratio-window factor: 1.0 inside the context window, tapering outside (same
  shape as `element_ratio_plausibility`'s common/extended/extreme scheme),
  floored — never zero;
- min-C scaffold factor: graded penalty below the scaffold, with the peaky-style
  hard gate available as an explicit per-context opt-in
  (`min_c_for.enforce = "gate"`). Default is **grade**: peaky gates C<5
  organobromines in ambient air, but genuine C1–C4 halocarbons (bromoform) exist,
  and the house rule is fail-open;
- the carbon-free allowlist bypasses ratio logic entirely (as peaky's
  `_inorganic_allowed` does — HNO₃ must not be ratio-scored).

The universal Kind & Fiehn factors stay as the base: with `context = none`
nothing changes at all. Because context windows sit *inside* the universal
bands, the two factors overlap; the decoy harness decides whether the composed
factor helps or double-counts (§7). Everything remains deterministic, fail-open,
and inspectable per the layer rules in
[assignment_confidence.md](assignment_confidence.md) §3.

**A reader outside the run grades as the run did** (MAS-1313). The windows are
a factor of `formula_plausibility` only inside a run's block
(`formula_shape.graded_in`, entered by `ResolvedProfile.graded()`). A reader
that scores a formula at request time - the inspector's alternatives
(`alternatives_scoring.score_row_alternatives`), a derived row's evidence
(`derived_evidence`), a batch member's current reading beside a pin's
measurement (`batch_curation`), a derived row's verdict snapshot (`fold_view`)
- enters the block the run recorded instead: `model_readers.recorded_grading`
rebuilds it from the run's `resolved_profile` snapshot through
`ResolvedProfile.graded_as`, the function the run's own `graded()` goes
through, so the two cannot grade one formula two ways. A batch member is read
in the run it was folded from (`model_readers.row_grading`), each member in its
own. A run grades in its windows from the formula-shape table on, whose
version its tiering record names; a run without it, an import and a path with
no run record no grading and read on the universal bands. The neutrals a row
records as a reference list's (its own and its alternatives'
`reference_identities`) are spared, as the run spared them.

Where the run stored the plausibility it weighed for the formula asked about,
the reader takes that number rather than grading again (decision MAS-1792): a
formula-only shortlist entry stores one, and so does a row's provenance, both
computed in the run's block with the run's spared set, which the record does
not hold. `model_readers.stored_readings` collects them off one row, leaving
out what a person wrote (a `manual` provenance block or source, a displaced
hand edit in the shortlist). A formula with no stored reading - a batch member
a batch stage re-pointed to another formula than its run row's, say - is graded
again in the recorded block, and the response sets `listed_unknown`: whether a
list the run read named the neutral, which the windows would have spared, is
not known to the reader. A run from before the table is graded again, on the
universal bands, as it stored them. Recording the run's spared set, which would
make every reading exact, was not taken for now.

### 4.3 The reagent-ion pre-pass (activating `role='reagent'`)

Port peaky's `build_library(reagent)` (pure) into
`mascope_tools.composition`: enumerate the reagent cluster ions the profile's
`cluster_grammar` declares — Rₙ⁻ with halogen isotopologue combinations,
hydrates, oxides, acid adducts, `[Rₙ+H]+`/`[Rₙ+NH₄]+` for positive reagents —
with exact masses. Before Stage A, match the library against the peak list
(tight ppm window) and write the hits as `role='reagent'` rows, **locked**:
excluded from Stage A/B candidate peaks, their isotopologues claimed
(intensity-gated) as reagent children.

This activates the reserved role, removes the brightest non-analyte peaks from
arbitration (fewer false analyte winners, faster Stage B), gives the ledger an
honest account of the reagent system, and produces the input for detection
(§5). Peaky's arbitration insight carries over as a rule: **the reagent
element's complexity prior is never waived by its own isotope evidence** — in a
Br⁻ spectrum, a ⁸¹Br isotopologue proves bromine in the *ion*, not in the neutral.

### 4.4 Stage A known set and reference-list gating

Two changes to the mirror path:

- the `iter_known_compositions` window (elements / max carbon / max mass) comes
  from the context's `known_window` instead of module constants;
- `reference_source` gains `tags` (JSON), and the context's `reference_tags`
  select which active sources join Stage A for this run. An always-active tag
  (instrument contaminants — the Keller-style list) applies regardless of
  context; a `monoterpene_ox` tag joins only when the context activates it.

peaky's curated peaklists (the 830-species HOM list, the 59-species
contaminant list) then flow in through the **existing** `custom` adapter and
`reference_sync` CLI as tagged sources with provenance — no new ingestion
machinery, and the lists become available to every deployment rather than
living inside one research tool.

### 4.5 Filling `rule_known_chemical_space`: the known-compound prior

With the mirror tagged and windowed, Stage B candidates get a small,
inspectable evidence bonus when their formula exists in the active reference
set (peaky's `reflist_prior` is 0.04 on its score scale; ours is measured on
the decoy harness first, §7). It biases ties toward known chemistry without
letting the database veto de-novo discovery — grade, not gate, so the stub's
all-True behaviour remains the floor. Winners already inherit
`reference_identities` into provenance; the prior makes the same knowledge act
*before* arbitration instead of only annotating after it.

### 4.6 Contaminant families and series evidence (batch-level, later)

peaky's families are additive element budgets that **open only on evidence** —
a homolog series (CF₂, C₂H₆OSi, SO₃ …) detected against decoy offsets with
≥12 links and ≥3× enrichment. Mascope's counterpart substrate is the batch-peak
layer (`docs/dev/peak_assignment_batch_primary.md` §12, PR #1841): series detection belongs
on the frozen cross-sample anchors, not on single samples. Phase 5 ports the
series units + decoy gate and lets a confirmed series (a) open the family's
element budget for targeted Stage B re-search of member peaks and (b) count as
corroboration (`has_anchor`) in tiering. Until then, families exist in the
context schema but only the always-active contaminant *lists* (§4.4) act.

### 4.7 Deliberately out of scope here

Retention-time consistency and MS2 spectral matching are the other two L3/L4
evidence streams, with designs of their own, and are untouched by profiles.
Retention time's is
[assignment_confidence.md §4, "P4 design: a retention-time term"](assignment_confidence.md#p4-design-a-retention-time-term):
it keys on a separation method, an axis beside the two profile axes, and is
absent for a run without one, which is every direct-inlet CIMS run. MS2's is
[public_database_integration.md](public_database_integration.md) §3.6. The certified-neutral discovery pass (two channels
certify a core mass before an expanded box opens) is noted as the natural
Stage B v2 extension but not designed here.

---

## 5. Profile selection and routing

Resolution order, mirroring peaky's proven `--reagent auto` and finally
implementing the `resolve_ionization_modes_by_peaks` stub:

1. **Explicit per-run choice** — the assign dialog can always override.
2. **The sample's binding** — `ionization_mode.reagent_profile_id` via the
   existing token routing; context defaults from the profile, overridable per
   batch/workspace.
3. **Data-driven detection** — match every registered profile's `detection`
   fingerprint (reagent mechanisms present; reagent-cluster m/z found by §4.3's
   library) against the sample; polarity from the file narrows the field. This
   is also a *validation* channel even when routing is explicit: "mode says
   Br⁻-CIMS but no Br⁻/Br₂⁻ clusters found" is a warning worth surfacing.

Detection uses the file's own polarity and peaks — never the filename — which
is exactly the demotion path the ionization redesign wants for the token.

---

## 6. Shipped presets

Seeded, versioned, editable-by-supersession. Reagent presets (from peaky, with
their campaign provenance):

| preset | polarity | adduct panel | element grid | notes |
|---|---|---|---|---|
| `BR` | − | `[M+Br]-`, `[M-H]-`, `[M+HBr+Br]-`; `[M+CO3]-`, `[M+Br2]-` and `[M+HCOO]-` secondary (formate from plan step 3.2) | `C0-40 H0-80 N0-3 O0-18 S0-2` (`Cl0-2 Br0-2` until MAS-1280) | corroboration weight already measured (+Br⁻ LR ≈ 5.1×, odds ratio 9.8×) |
| `UR` | + | `[M+H]+`, `[M+CH4N2O+H]+` | `C0-40 H0-90 N0-8 O0-15 S0-2` | urea/uronium |
| `NO3` | − | `[M+NO3]-`, `[M-H]-`; `[M+CO3]-` and `[M+HCOO]-` secondary | `C0-40 H0-60 N0-3 O0-25 S0-2` | provisional in peaky — ship marked provisional |
| `NO3_15N` | − | `[M+^NO3]-`, `[M-H]-`; `[M+CO3]-` and `[M+HCOO]-` secondary | as NO3 | `^N` purity 0.98 as data |
| `IODIDE` | − | `[M+I]-`, `[M-H]-`, `[M+I2]-`, `[M-H+I2]-`; `[M+HCOO]-` secondary | `C0-40 H0-80 N0-3 O0-20 S0-2` (`Cl0-1` until MAS-1280) | I deliberately off the neutral grid, and Cl since MAS-1280 |
| `EASYIC_POS` / `EASYIC_NEG` | ± | `[M]+.` with `[M-H]+` and `[M+H]+` secondary; `[M]-.` with `[M-H]-` secondary | `C0-40 H0-80 N0-5 O0-15 S0-2` (negative O0-20) | the charge-transfer (EASY-IC) source, recognised by electron transfer on an Orbitrap; ambient context; the fluoranthene beam as its reagent ladder (assignment plan step 3.1) |
| `ESI_POS` / `ESI_NEG` | ± | the generic panels (Phase 0 item 6 of the retired `ionization_method_config.md`; shipped as seeded system modes in `ionization_catalogue.py`) | wide default | no reagent grammar; gives non-CIMS users seeded modes |

Context presets: the nine peaky contexts with their windows/caps/families
verbatim as v1 data (ambient-air, chamber, indoor-air, object-headspace,
combustion, water, food, uronium, `none`). `none` is the identity context —
selecting it reproduces today's behaviour exactly.

Reference peaklists (via the custom adapter, tagged): the α-pinene HOM list
(tags: `monoterpene_ox`, `biogenic_soa`) and the instrument-contaminant list
(tag: `always`), both with their citation/provenance blocks carried into
`reference_source`.

Seeding these presets also finally seeds ionization mechanisms/modes — closing
the "fresh instance cannot ingest a single file" gap as a side effect.

---

## 7. Validation requirements

House rule: every graded factor is measured before it ships, on the existing
benches.

- **Decoy/arbitration harness** (`tooling/score_eval/arbitration_eval.py`):
  context plausibility and the known-compound prior must improve contested
  top-1 / FDR-kept counts the way graded plausibility did (0.706 → 0.789
  contested top-1), and must not degrade calibration ECE. Run with the matched
  context vs `none` to quantify the layer, and with a *mismatched* context to
  bound the harm of a wrong user choice.

  **Measured 2026-11-13** (step 4.18, MAS-328; develop at `33a82469e`) on demo
  bundle 1.4.4, **re-pinned 2026-11-24** on bundle 1.5.0 (MAS-737; develop at
  `07633eba8`), whose numbers follow. Sets: the demo bundle's two bench sets,
  `Db`, bromide negative (`BR`, default context ambient air; 5,660 anchors),
  and `Du`, uronium positive (`UR`, default uronium; 11,281 anchors). They stand in for the testbed's gate sets (A to
  L, `assignment_bench.md` section 4) because the harness needs seeded truth,
  which the gate sets lack. An anchor is a seeded target's monoisotopic peak
  whose true reading the reagent grid holds and the spectrum scores. Its pool
  is what Stage B would compete there: the grid's readings within the
  profile's window, the context's caps and the finder's row cap, the heuristic
  rules with the context's windows, then one reading per ion, elected as Stage
  B elects it (`elect_same_ion_families`). Truth joins unless the context
  removes it. The pool is ranked by fit x plausibility. *Mismatched* swaps the
  two defaults: uronium on the bromide set, ambient air on the uronium set, a
  default applied to another matrix's data. Combustion is the worst of the
  eight shipped contexts. *Graded* is a stand-in for section 4.2's factor:
  caps kept as the grid, and outside a ratio window the plausibility floor
  (0.1) at once, with no taper.

  162 uronium anchors are left out of every arm. There the seeded reading
  loses its own ion's election under `none`, so Stage B keeps it only as a
  same-ion alternative on the elected row, whatever the context. Two seeded
  species make them, C9H19NO and C9H18N2O through `[M+H]+`. Each is a
  protonated nitrogen base that the election reads as a lighter neutral
  through `[M+NH4]+` or the urea adduct
  ([#3414](https://github.com/ultra-trace-systems/mascope/issues/3414)).
  That is the election rule against the seed, not the context. On bundle
  1.4.4 eight species made 596. Five of those targets named the wrong neutral,
  and 1.5.0's seed corrects them
  ([#3191](https://github.com/ultra-trace-systems/mascope/issues/3191)). A
  context only removes readings, so a truth that wins its election under
  `none` wins it in every arm that keeps it. Both sets pooled:

  | arm | top-1 | contested top-1 | false winners | kept at 5 % FDR (true) | true readings removed | wrong at confidence >= 0.9 | ECE, candidates / winners |
  |---|---|---|---|---|---|---|---|
  | `none` | 0.917 | 0.729 | 8.3 % | 15,594 (14,815) | 0 | 3 | 0.071 / 0.143 |
  | matched | 0.996 | 0.987 | 0.4 % | 16,941 (16,875) | 0 | 0 | 0.194 / 0.230 |
  | matched, graded | 0.996 | 0.985 | 0.4 % | 16,941 (16,864) | 0 | 0 | 0.142 / 0.230 |
  | mismatched | 0.988 | 0.977 | 0.7 % | 16,861 (16,742) | 80 | 3 | 0.170 / 0.226 |
  | mismatched, graded | 0.993 | 0.976 | 0.7 % | 16,941 (16,818) | 0 | 1 | 0.149 / 0.229 |
  | combustion | 0.880 | 0.889 | 5.2 % | 15,647 (14,865) | 1,862 | 650 | 0.121 / 0.183 |
  | combustion, graded | 0.990 | 0.967 | 1.0 % | 16,941 (16,769) | 0 | 0 | 0.194 / 0.306 |

  Against bundle 1.4.4, both bundles run at develop `07633eba8`, the
  readings hold. `none` moves from 0.912 to 0.917 top-1 and from 0.725 to
  0.729 contested top-1, and the true winners it keeps from 13,872 to 14,815;
  matched keeps 16,875 against 15,962. The uronium set measures 11,281
  anchors against 10,360. 434 of the new ones are anchors whose truth no
  longer loses its election; the rest are the corrected targets' ions and
  truths that now score. The bromide set's anchors are 1.4.4's own. They move
  a little all the same (top-1 under `none` 0.965 to 0.963), because the
  harness scores against the full peak list of each store, and the stores
  now carry the scan counts (`fit_score.md` section 3.2b).

  Contested top-1 is read on the 5,187 anchors contested under `none`; a
  removed truth counts as a miss. The pooled cut mixes the two sets, so it
  hides where a context fails; per set (top-1 / contested top-1 / true
  winners kept at 5 % FDR / true readings removed):

  | arm | bromide (5,660; 2,618 contested) | uronium (11,281; 2,569 contested) |
  |---|---|---|
  | `none` | 0.963 / 0.919 / 5,449 / 0 | 0.894 / 0.535 / 9,375 / 0 |
  | matched | 0.993 / 0.984 / 5,619 / 0 | 0.998 / 0.990 / 11,256 / 0 |
  | matched, caps only | 0.963 / 0.919 / 5,449 / 0 | 0.998 / 0.990 / 11,256 / 0 |
  | matched, ratios only | 0.993 / 0.984 / 5,619 / 0 | 0.984 / 0.929 / 11,098 / 0 |
  | mismatched | 0.969 / 0.964 / 5,486 / 80 | 0.998 / 0.990 / 11,256 / 0 |
  | combustion | 0.959 / 0.943 / 5,430 / 80 | 0.840 / 0.835 / 0 / 1,782 |
  | combustion, graded | 0.973 / 0.942 / 5,507 / 0 | 0.998 / 0.993 / 11,262 / 0 |

  Readings:

  - *The layer earns its place.* The matched context lifts contested top-1
    0.729 to 0.987 and cuts the false winners from 8.3 % to 0.4 %, on both
    sets: bromide 0.919 to 0.984, uronium 0.535 to 0.990. On the bromide set
    the ratio windows carry all of it (caps alone change nothing). On the
    uronium set the caps carry it (windows alone reach 0.929).
  - *The harm is the ratio gate's, and only under a wrong context.* No
    matched context removed a true reading. Every one removed elsewhere went
    to a ratio window, never to a cap. The swap removes 80 readings of one
    genuine low-carbon species, glycerol C3H8O3 (H/C 2.67 against uronium's
    2.6). Chamber removes 11 of C4H4O2 (DBE/C 0.75 against 0.7). Combustion
    and water (H/C to 2.2) remove 1,862: glycerol's 80, and 1,782 on the
    uronium set (16 % of it), mostly saturated C6 to C9 glycols and glycol
    ethers. A removed truth leaves a decoy alone in its pool, at full
    confidence, so 648 wrong winners sit at the top of the uronium set's
    confidence order. No cut on that set then reaches 5 % FDR.
  - *Contested top-1 alone would pass a harmful context.* Combustion's caps
    still prune decoys, so its contested top-1 (0.889) stays above `none`'s.
    Its top-1 over all anchors and its FDR-kept count show the removed truths.
    The decision below reads those two.
  - *Calibration ECE moves for a reason the context is not.* The shipped
    curve maps evidence alone to P(correct). A context removes decoys, which
    raises the winners' accuracy (0.92 to 1.00) and leaves their evidence,
    and their mean P (0.77 to 0.77), where it was. The winners' ECE grows
    0.143 to 0.230 by underconfidence, not by misranking. On these Stage B
    pools the curve misses by 0.07 to 0.31 in every arm, `none` included,
    against the 0.029 it was fit to on the wider `make_candidates.py` pools.
    Its refit per profile is step 4.3 of the assignment plan.

  **Acceptable degradation (decision 11.4, decided 2026-11-13).** A context
  other than `none` becomes a mode's default only when the harness, run on the
  bench sets, shows:

  1. *Matched:* on the mode's own sets, contested top-1 and the true winners
     kept at 5 % FDR at or above `none`'s.
  2. *Mismatched:* on every other bench set, top-1 over all anchors and the
     true winners kept at 5 % FDR at or above `none`'s on that set. A default
     applied to the wrong matrix must leave it no worse than no context.
  3. The species it removes are named in the record. ECE is reported, not
     gated, until the curve is fit per profile (step 4.3).

  The two measured defaults pass. Ambient air on the uronium set: top-1 0.998
  against 0.894, true winners kept 11,256 against 9,375, the same as
  uronium, the set's own default. Uronium on the bromide set: 0.969 against
  0.963, 5,486 against 5,449, at the cost of the glycerol readings.
  Combustion fails as a default for both demo modes: on the bromide set
  0.959 against 0.963 and 5,430 against 5,449, on the uronium set 0.840
  against 0.894 and none kept. Water fails on the uronium set alone, with the
  same numbers there. (Bundle 1.4.4 gave the same verdicts.) The ambient-air defaults of `NO3`, `NO3_15N`, `IODIDE`
  and `EASYIC_*` pass rule 2 on both sets. Rule 1 is unmeasured until the
  bench has a set of each mode.

  **Graded factor or the shipped gate (the deferred decision).** The gate
  costs genuine low-carbon species: glycerol and C4H4O2 under a wrong
  context. The note's halocarbon example is not in the demo's targets, and
  on the bromide grid it is bounded by the caps, not by a window. The graded
  stand-in keeps the matched gain (0.996 against 0.996 top-1) and removes no
  true reading in any arm. In the worst case it turns the 650 confidently
  wrong winners into none, and the uronium set keeps 11,262 true winners at
  5 % FDR where the combustion gate keeps none. So the leaning holds: the
  windows become the graded, floored factor of section 4.2, in a PR of its
  own ([#3188](https://github.com/ultra-trace-systems/mascope/issues/3188)).
  The caps stay a gate on the grid (decision 10.3).

  Reproduce: export the seed's target ions as the harness's docstring says,
  then `python tooling/score_eval/arbitration_eval.py <bundle> --ions
  demo_ions.csv --arms
  all,matched:graded,mismatched:graded,combustion:graded,matched:caps,matched:ratios`
  (about 3 minutes on 12 workers). `all` adds `matched`, `none`,
  `mismatched` and every shipped context; the run gives every row of both
  tables, each set under `by_set`.
- **Reagent pre-pass**: on the demo Br/Ur bundles, every peak the library
  claims must be re-checked against its current assignment — reagent rows
  should absorb previously-unassigned bright peaks and known reagent-cluster
  mis-assignments, never confident analyte identifications.
- **Golden reproducibility**: with `context = none` and no profile bound,
  ledgers must be byte-identical to today's (the identity path is a regression
  test, not a hope). Pinned since 2026-11-13 by `TestTheIdentityContext` in
  `server/backend/tests/unit/api/peak_assignments/test_orchestrator.py`. It runs
  the real untargeted search with `profile = none, context = none`, then again
  with the context taken out at the two places it reaches in that search: the
  grid its caps narrow and the ratio gate. The two ledgers must serialize to
  the same bytes, and an ambient-air run on the same peaks must not. Stage A's
  reference fetch is faked there, so the ceiling a context sets over it runs
  in neither ledger. The reference fetch's own `known_window` test pins that
  ceiling (`test_stage_a_matches_the_reference_under_the_resolved_contexts_ceiling`,
  same file).
- Campaign-tuned constants inherited from peaky (O-cap 11, series thresholds,
  scaffold minimums) are **re-derived on our decoy sets**, not trusted.

---

## 8. Harvest map

| peaky module | fate | Mascope landing |
|---|---|---|
| `chem/profiles.py`, `chem/contexts.py` | port (pure, tested) | `mascope_tools.composition.profiles` dataclasses + preset data |
| `chem/chemistry.py` (masses, adduct shifts, DBE/Senior/O-cap, grid, complexity prior) | reconcile — Mascope has equivalents for most; port the complexity prior + diagnostic-isotope waiver after decoy A/B against Rule-6 plausibility (overlap risk) | `mascope_tools.composition` |
| `chem/reagents.py` `build_library` | port (pure) | cluster-library module feeding §4.3 |
| `chem/reagents.py` label/reclaim/strip | reimplement — coupled to peaky's ledger | the pre-pass in the backend engine |
| `data/peaklists/*.json` + schema | ingest as data | `reference_source` rows via the custom adapter, tagged |
| `assignment/series_gka.py`, `series_detect.py` (units, GKA math, decoy gate) | port (pure), Phase 5 | batch-peak series detection |
| `assignment/certified_neutral.py` | later (Stage B v2) | — |
| `assignment/directors.py` known-species lists | convert to tagged reference sources — no hardcoded Python lists in the backend | reference mirror |
| pass pipeline, tiers/degeneracy frames, Excel/PDF reporting, SDK client, self-calibration z-gates | **do not port** — Mascope has its own arbitration/tier/calibration/verification stack and UI | — |

peaky itself stays what it is: the research surface and SDK power-user path. A
later follow-up can teach it to *read* profiles from Mascope instead of its
built-ins, so one profile edit serves both — but Mascope takes no runtime
dependency on peaky, and peaky loses nothing.

---

## 9. Phased plan

Each phase lands independently and shippable; everything engine-facing stays
behind the existing `peak_assignment` flag.

### Phase 0 — reproducibility + seeds (days, no schema change beyond tags)
- Stamp resolved mechanism notations into `PeakAssignmentRun.config`
  (ionization doc Phase 0 item 9 — closes the panel-edit hole at
  mitigation level).
- Record the reagent-profile name on new `assignment_calibration` rows
  (§3.3 first step).
- Seed script for mechanisms + ESI±/CIMS modes (item 6 of the ionization
  Phase 0 list, executed as data here).

### Phase 1 — ChemistryContext + Stage B grid (the quality core)
- `chemistry_context` table + presets + seed; `context_plausibility` in
  `mascope_tools`; profile-derived element grid; run stamping.
- Measured on the decoy harness before merge (§7).

### Phase 2 — ReagentProfile + the reagent pre-pass
- `reagent_profile` table + presets + `ionization_mode` FK; cluster-library
  port; `role='reagent'` writing + locking; ledger/UI already render the role.

### Phase 3 — Reference gating + known-compound prior
- `reference_source.tags`, context activation, `known_window` from context;
  peaklist ingestion; the measured Stage B reference prior (fills
  `rule_known_chemical_space`).

### Phase 4 — Calibration keying + the learning loop
- Profile-aware calibration lookup; per-profile corroboration refits via the
  existing recalibration route; ledger-driven suggestions ("`[M+Br]-` won 12% of
  peaks but is not in your panel") per ionization doc §6.5; context-window
  audit ("18% of confident assignments fall outside the ambient H/C window —
  widen?").

### Phase 5 — Batch-level chemistry (after the batch-peak layer merges)
- Series units + decoy-controlled detection on batch-peak anchors; family
  opening + series corroboration in consensus/tiering; detection-based profile
  validation surfaced in the batch view.

### Convergence
When the ionization redesign's Phase 1 lands, `reagent_profile` columns fold
into `IonizationSetup` (§2); nothing else here moves.

### Sequencing relative to in-flight work
The four open engine PRs land first: #1834 (shared arbitration — the seam any
new evidence term goes through), #1836 (persisted SNR — makes stored-row fits
honest before we tune priors against them), #1837 (ledger slimming — profile
provenance rides the new detail route for free), #1841 (batch peaks — the
Phase 5 substrate). This document's phases start after those merge and are
designed not to touch the same files until then.

---

## 10. Key design decisions

1. **Two axes, not one profile object.** *Recommended and assumed above.*
   Reagent and matrix compose (5 + 9 objects, not 45), attach at different
   scopes, and the reagent axis has a designated future home
   (`IonizationSetup`) while the context axis does not need one.
2. **DB rows are the runtime truth; library data is the seed.** Matches
   `assignment_calibration` and the reference mirror; keeps `mascope_tools`
   DB-free; avoids adding chemistry to the runtime TOMLs (which are
   deployment config, exist in two copies, and are not versioned per run).
3. **Grade, don't gate — except the enumeration grid.** Element ranges/caps
   prune enumeration (they already do today; that is what bounds cost); every
   ratio/scaffold/known-space signal is a floored, fail-open factor. peaky's
   hard filters become opt-in per context.
4. **Interim `reagent_profile` table now, `IonizationSetup` later.** The
   alternative — blocking on the full ionization Phase 1 (Instrument,
   AcquisitionMethod, structured Adduct) — serializes two large workstreams for
   no Phase 1–3 benefit. The interim table is small, its columns are a strict
   subset of §4.3's target, and the migration is mechanical.
5. **Calibration: record the profile first, key by it later.** Keying
   immediately would orphan the existing provisional rows and block runs on
   missing per-profile fits; recording + mismatch warning gets the safety
   without the availability cliff.
6. **peaky is harvested, never depended on.** Reaffirms paradigm §5.2; the
   port carries tests with it, and pass-pipeline machinery Mascope already has
   is explicitly not ported.

## 11. Decisions needed before Phase 1

1. **Context scope.** Per-run with a batch default, a workspace default, or
   both? (Same open question as ionization §10.1 — settle them together.)
   The ionization side is settled (MAS-350, 2026-10-27): a setup is global,
   with the optional instrument scope a mode already has. The context's is a
   different question - which default a run's context falls back to, not
   who may hold the definition - and stays open here.
2. **Preset opinionation.** Ship the NO3 preset marked provisional, or hold it
   back until a NO₃⁻ campaign validates it? (BR/UR are demo-validated; NO3 is
   peaky-provisional.)
3. **UI surface order.** Profiles first appear in the assign dialog (cheap) or
   as a full settings page with versioning UI (the eventual home)? Suggest
   dialog-first.
4. **Mismatched-context harm bound.** §7 measures it; decide the acceptable
   degradation before defaulting any context ≠ `none` for a mode. Decided
   2026-11-13 (MAS-328): a default must leave its own sets and every other
   bench set at or above `none` (§7). The bromide and uronium defaults pass.
5. **Naming.** "Chemistry profile" (umbrella), `ReagentProfile`,
   `ChemistryContext` are used here; the ionization doc's user-facing rename
   ("IonizationSetup") should win for the reagent axis when they merge —
   confirm users see one concept, not three.
