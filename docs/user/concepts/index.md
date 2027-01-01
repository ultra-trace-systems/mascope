# Concepts

This page explains the Mascope domain model: how your data is organised, and
the objects you work with when you import files and run matching.
Guides and the rest of the docs link here instead of re-explaining these terms.

For the algorithms that turn raw spectra into assignments (aggregation, peak
detection, calibration, matching), see [How it works](../how-it-works/index.md).

## The data hierarchy

Measurement data in Mascope is organised in four nested levels. A **workspace**
contains **datasets**, a dataset contains **sample batches**, and a batch
contains **samples**. Each sample is derived from a raw instrument file (a
**sample file**), which is stored separately and shared.

```mermaid
graph TD
    W["<b>Workspace</b><br/>access & sharing boundary"] --> D["<b>Dataset</b><br/>a study or campaign"]
    D --> B["<b>Sample batch</b><br/>samples analysed together"]
    B --> S["<b>Sample</b><br/>a time window of one file"]
    F["<b>Sample file</b><br/>raw instrument acquisition"] -.->|"processed into"| S
```

| Level | What it is | Contains |
| --- | --- | --- |
| **Workspace** | The access-control and sharing boundary. Every piece of measurement data lives in one. | Datasets, members |
| **Dataset** | A study or campaign — a named grouping of related batches. | Sample batches |
| **Sample batch** | A set of samples you analyse and visualise together. Matching, calibration, and comparison all happen at the batch level. | Samples |
| **Sample** | One analysed measurement: a time window of a sample file, matched against your targets. | Peaks, spectra, match results |
| **Sample file** | The raw file an instrument produced (`.raw` or `.h5`). Sits outside the workspace tree and is shared; samples reference it. | Raw spectra |

Deleting flows down the tree: removing a dataset removes its batches, their
samples, and all results. Sample files are not deleted with them — they are
managed separately (see [Instruments & acquisition](../instruments/index.md)).

Deleting a dataset keeps a record of what it was: its name and workspace, who
deleted it and when, what it held, and how it was described. **Settings** →
**Deleted datasets** lists these records.

## Workspaces and sharing

A **workspace** is the unit of access control. Each workspace has its own member
list, and a member's **workspace role** (guest, editor, admin, or owner)
determines what they can do with the data inside it — from read-only viewing
(guest) up to deleting the workspace (owner). This is separate from your
account's **global role**, which governs application-wide things like logging in
and editing shared reference data.

Mascope keeps two kinds of workspace:

- **Instrument workspaces** are created automatically, one per instrument, named
  `Acquisitions <instrument>`. Uploaded raw files land here. They hold the
  read-only record of what each instrument produced.
- **User workspaces** are ones you create for your own analysis. They contain
  the datasets, batches, and samples you build from those raw files.

The full permission model — every role, the instrument-workspace rules, and
access tokens for the SDK — is documented in
[Authorization](https://github.com/ultra-trace-systems/mascope/blob/master/docs/authorization.md).

## Sample files vs. samples

This distinction is central to Mascope, so it is worth stating plainly:

- A **sample file** is the raw, unmodified file an instrument wrote — one Orbitrap
  `.raw` or one Tofwerk `.h5`. It can span minutes or hours of acquisition and is
  stored once, shared across workspaces.
- A **sample** is the result of *processing* a sample file: a chosen time window
  (`t0`–`t1`) of that file whose spectra are summed, peak-detected, calibrated,
  and matched against your targets. One sample file can yield many samples — for
  example one per injection in an autosampler run, or one background window and
  one signal window.

Importing therefore has two steps: **upload** the raw file — Mascope processes
it automatically into read-only samples in the instrument's acquisition
workspace — then **copy** the acquisition batch (or selected samples) into a
workspace of your own to analyse it. See the
[Import data files](../guides/import-files.md) guide.

## Acquisition and analysis

Datasets and batches come in two flavours, and knowing which is which explains a
lot of the UI:

- **Acquisition** datasets and batches are system-managed. Mascope creates them
  when raw files are uploaded, groups the files by instrument, day, and
  ionization mode, and locks them so the ingested record cannot be edited by
  hand.
- **Analysis** datasets and batches are the ones *you* create to do science. They
  are the default, they are editable, and they can combine both polarities. This
  is where you assemble samples, attach target collections, and run matching.

## Targeted analysis

Mascope's core analysis is **targeted**: you define what you are looking for, and
Mascope finds and scores it in every sample. Targets are organised in their own
four-level hierarchy, independent of the sample hierarchy:

```mermaid
graph TD
    C["<b>Target collection</b><br/>a named list of compounds"] --> CO["<b>Target compound</b><br/>a molecule (formula, name, CAS)"]
    CO --> I["<b>Target ion</b><br/>compound + ionization mechanism"]
    I --> IS["<b>Target isotope</b><br/>one line of the isotopic envelope"]
```

- A **target collection** is a named list of compounds. You attach a collection to
  a batch to analyse that batch against it. Collections come in three types:
  **targets** (the compounds you want to detect and be alarmed about),
  **calibrants** (reference compounds used to calibrate the mass axis), and
  **diagnostics** (compounds used to monitor instrument health).
- A **target compound** is a molecule, defined by its formula, plus an
  optional name, CAS number and structure (InChIKey, InChI, SMILES) that say
  what the target stands for; a match on the formula does not confirm the
  structure. Compounds are shared reference data — the same compound can
  appear in many collections.
- A **target ion** is a compound as it actually appears in the spectrum: the
  neutral molecule combined with a specific **ionization mechanism** (for example
  a protonated form or an adduct). One compound can produce several ions.
- A **target isotope** is a single line of an ion's theoretical isotopic pattern,
  with its exact *m/z* and relative abundance. Matching works line by line at this
  level, then rolls the results back up.

## Ionization: modes and mechanisms

Two related concepts describe how neutral molecules become the ions you measure:

- An **ionization mechanism** is a single charge-forming reaction — the addition
  or abstraction of a charged species (protonation, deprotonation, adduct
  formation, or electron transfer). Each target ion is tied to one mechanism.
- An **ionization mode** is the higher-level scheme you select for a measurement.
  It bundles a set of mechanisms together with a designated **calibrant
  collection** and **diagnostic collection**, and carries a short **token** used
  to recognise it in filenames. Each sample records the ionization mode it was
  processed under.

Because an ionization mode names its calibrant and diagnostic collections,
changing a mode's collections flags the affected batches for **re-calibration**
or **re-matching**. An analysis batch you put together is flagged only when the
edit changes what its results are computed from: the mode's mechanisms flag it
for re-matching, and its calibrant collection for re-calibration. A change of
the diagnostic collection alone flags only the daily acquisition batches, since
an analysis batch is matched against the collections you gave it. A batch already flagged for re-calibration keeps that flag
when a later edit of the mode or of a target collection asks only for a
re-match: the re-calibration ends in a re-match, so it covers both. Ionization
modes are shared reference data; editors and above can manage them.

An ionization mode is **versioned**. Changing what it computes from - its
polarity, its mechanisms, either collection, or the isotopic purity of its
labelled reagent - makes its next version, shown beside its name in the
ionization settings. Samples already processed keep the version they were
processed under, so their results still say what produced them; the
re-calibration or re-match their batch is flagged for moves them onto the new
version, as does a peak assignment run or reprocessing their file. The
re-match, and a file reprocessed into its daily batch, also swap the
collections the earlier version gave the batch for the new version's, so the
batch is matched against them; a collection you attached to the batch
yourself stays, and an analysis batch you put together keeps all of its
collections. Its samples still move onto the new version when you re-match or
re-calibrate it. A sample you re-match, re-calibrate or assign on its own also
moves onto the new version, but it is matched against the collections its
batch still holds: the batch stays flagged, and its re-match brings the
collections and the rest of its samples current. A sample you give a mode by
hand takes its current version: an earlier version keeps only the samples
already on it.
Renaming a mode, or changing its token or the instrument it belongs to,
changes no result and makes no version. Each peak assignment run records the
version it searched under.

A daily batch remembers the version its collections stand at, so the
re-match also attaches a calibrant or diagnostic collection the mode has
gained where that version had none. One you took off the batch under
**Edit batch targets** stays off. In a batch that holds samples of two modes,
only the mode the batch was made for attaches a collection it gains. Daily
batches made before Mascope kept this record were given one from their
samples, where those are all of one mode, which misses two cases:

- a batch whose samples had all moved onto a newer version by then
  (re-matched or re-calibrated, as a batch or one by one) gains nothing that
  version added: attach the collection under **Edit batch targets**
  yourself. A batch you re-matched after the edit, when the re-match
  changed nothing, is one of these;
- a batch you had given the new collection by hand and taken it off again
  gets it back at its first re-match: take it off once more.

A batch made before the record whose samples are of two modes has none, and
its re-match only swaps collections.

## Sample metadata: annotations and registry fields

Two kinds of metadata describe a sample:

- **Batch annotations** say what a sample is in one study: its stage, group or
  replicate. They are free-form labels with text values, set on the samples of
  a batch of your own, and only that batch sees them. An **attribute
  template** is a named list of such labels that you pick when you add
  samples.
- **Registry fields** say what was physically measured: the site, the
  environment, the inlet, the campaign. Each is a typed field with a stable
  key, a label, a type (text, number, date and time, one of a list, or tags),
  a unit for a number, and the values a list or tags field allows. There is
  one registry for the whole deployment, so "site" means the same field on
  every instrument. An attribute template can also select registry fields, in
  the order a form shows them.

The registry is shared reference data. Anyone signed in can read it; the
global editor role or higher manages it in **Settings** › **Data** ›
**Metadata fields**: add a field, edit it, retire it or restore it. A field's
key never changes once it is made. A field in use, one that an attribute
template selects or that acquisition metadata is written under, cannot be
deleted or change its type: retire it instead. A retired field keeps its key
and stays where it is used, but no new template can select it, and no new
value can be written under it. Mascope ships one field, **Environment**, a tags field that
says what was sampled; it cannot be deleted or retired, and its values are
the keys of the environment registry, below.

### Acquisition metadata

**Acquisition metadata** is the value of a registry field written on a raw
file, such as the site where the file was measured. It belongs to the file,
not to a sample:

- every sample of the file reads it, in every batch: the acquisition samples,
  and the copies in batches of your own;
- correcting a value reaches every batch at once, as nothing is copied when a
  sample is copied;
- it survives re-processing, which makes the file's acquisition samples anew;
- a file acquired in two polarities carries it once.

A value can also be written on one part of a file. Until recipes cut a file
into time windows, the whole file is the only part there is. What a sample
reads is its **effective** metadata, field by field, the most specific value
first:

```mermaid
flowchart LR
  P["The part's value"] -- else --> F["The file's value"]
  F -- else --> D["The deployment's value (to come)"]
```

A value left empty inherits the one below it. A value cleared on purpose, a
null, stops the inheritance: a blank inside a forest campaign has no
environment, rather than the forest's.

**Who writes it.** An editor of the file's instrument workspace writes a
file's acquisition metadata. Everyone who can read a batch holding a sample of
the file reads it. An editor of a batch of your own who has no role in the
instrument workspace sees the values and cannot change them
([Authorization](https://github.com/ultra-trace-systems/mascope/blob/master/docs/authorization.md)).

**In a batch.** Open the column menu, the cog above the **Samples** table: the
registry fields are listed beside the batch annotations, each labelled with
its unit. A shared column is marked with a link in its header. Its cells show
each value as its type reads: a number with its unit in the header, a date and
time in UTC, tags separated by commas. If you may write the file, a pencil
appears when you point at a cell; press it, or double-click the cell. Type a
date and time as `2026-06-01 12:00`, read as UTC. Press Enter to save, or
Escape to leave the value as it was. A list field saves when you pick one. A
tags field saves when its list closes, and Escape closes it without saving.
Saving an editor you left unchanged writes nothing. Empty the editor to remove the file's value, so that the sample inherits
again. The change reaches every batch holding the file.

The **Batch overview** chart offers the registry fields its samples carry as
its **X-axis**: a number field is drawn on a numeric axis and a date-and-time
field on a time axis, where a batch annotation is read as text.

`/api/metadata/acquisition` reads and writes the values of files and parts,
one at a time or many in one request. It takes a signed-in session, not an
SDK token. A program with an SDK token reads the effective metadata through
the samples listing: each sample it returns carries it as
`acquisition_metadata`.

### Environments

An **environment** says what a sample was drawn from, such as a boreal forest
or a chamber experiment. It is a value of the **Environment** field, and one
row of the environment registry:

- a **key**, the value a sample is tagged with, such as `boreal-forest`. It
  never changes once made;
- a **label**, such as "Boreal forest";
- a **chemistry context**, one of the shipped contexts such as `ambient-air`,
  or **Not named**. Not named is not the shipped context **No context**
  (`none`), which reads a sample with no chemistry prior;
- its **regimes**: the kinds of chemistry whose reference lists a sample of it
  is read against, such as `monoterpene_ox`. A reference list declares its
  regimes in its header, from the same vocabulary
  ([Reference compound lists](../guides/reference-lists.md#the-lists-that-ship-with-mascope)).

Three parties each speak their own part. People tag samples with
environments, list curators say which regimes a list applies to, and the
registry joins the two. A new environment is one row; no list is edited.

```mermaid
flowchart LR
  S[Sample] -- tagged with --> E[Environment]
  E -- names --> R[Regimes]
  L[Reference list] -- declares --> R
```

Mascope ships a starting set: **Boreal forest** (ambient air; monoterpene
oxidation and biogenic SOA), and two chamber experiments, **Chamber:
monoterpene oxidation** and **Chamber: isoprene oxidation**. Each start adds a
shipped environment a server lacks and leaves the rest as they are, edits
included.

The registry is shared reference data, as the fields are. Anyone signed in can
read it; the global editor role or higher adds, edits, retires and restores an
environment. A shipped environment can be retired but not deleted. A retired
environment keeps its key among the field's values, so what was tagged with it
keeps its meaning.

The registry is in **Settings** › **Data** › **Environments**. Everyone signed
in sees each environment's label and key, its chemistry context and its
regimes; a shipped one is marked **Mascope**, and **Show retired** adds the
retired ones. An editor presses **Add environment**, or a row's edit, retire,
restore and delete buttons; delete asks for a second click. A key is set when
the environment is added and is not edited after. The regimes are picked from
the vocabulary the lists use, each shown with what it names, and the chemistry
context from the shipped contexts, or **Not named**. When the server refuses a change,
the pane shows its reason. The same registry is at `/api/environments` for a
program.

The **Reference lists** dialog shows the regimes each list declares, and marks
a list that is read for every sample **Always active**.

A raw file is tagged with environments as with any other registry field, in
its **Environment** column ([Acquisition metadata](#acquisition-metadata)).
Reading a sample's lists by its environments is not part of Mascope yet.
Until it is, every sample is read against every loaded list.

## Matching and match scores

**Matching** links the targets attached to a batch to the peaks detected in each
sample, and scores every assignment. It is deliberately *constrained*: it only
considers the compounds in your collections, using each ion's ionization and
predicted isotopic envelope — it is not an open-ended search across all possible
formulas.

Every assignment gets a **match score** between 0 and 1, built from three
measurements: how close the peak's *m/z* is to theory, how well the measured
isotope abundances match the predicted pattern, and the peak intensity. Scores
aggregate bottom-up — isotopes into ions, ions into compounds, compounds into
collections, and finally into a single score per sample — so you can judge a
whole sample at a glance or drill into one isotope line.

Each assignment also gets a **match category**: *no match*, *possible*, or
*probable*, based on configurable score thresholds. You can filter and sort by
category, and record your own **rating** of a match to capture expert judgement.

The scoring formulas and matching rules are in
[How it works → Matching](../how-it-works/matching.md).

## Calibration

Instruments drift, so measured *m/z* values carry a small systematic error.
**Calibration** corrects the mass axis by aligning the peaks of known calibrant
compounds to their exact theoretical masses. Mascope uses the calibrant
collection named by the sample's ionization mode, and the correction is
instrument-specific — a single-point scaling for Orbitrap, a multi-point
regression for Tofwerk TOF. Accurate calibration is what makes the *m/z* errors
in matching meaningful.

Calibration runs automatically when a file is processed into samples — as a
user you never trigger it. Re-calibration only becomes necessary when a mode's
calibrant collection changes, and that is an administrative operation.

See [How it works → Calibration](../how-it-works/calibration.md) for the method.

## Where to go next

- [Import data files](../guides/import-files.md) — get your own files into Mascope.
- [Build a target collection and run matching](../guides/target-collections.md) —
  put targeted analysis to work.
- [How it works](../how-it-works/index.md) — the processing pipeline behind samples.
- [Tables and columns](tables.md) — the tables the SDK and the AI toolkit return,
  and what each column in them means.
- [Guides](../guides/index.md) — task-by-task how-tos.
