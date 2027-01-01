# Concepts

This page explains how Mascope organises your data, and the objects you work
with when you import files and run matching.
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

In the app, the navigation sidebar shows the first three levels as an
outline: the workspace at its top, then its datasets, and under each one its
batches. The samples of the batch you open are a table in the main area, not
part of the outline: a batch holds tens or hundreds of them, told apart by
their times and metadata rather than their names.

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
  read-only record of what each instrument produced. The sidebar's outline
  groups their batches by month.
- **User workspaces** are ones you create for your own analysis. They contain
  the datasets, batches, and samples you build from those raw files.

The full permission model — every role, the instrument-workspace rules, and
access tokens for the SDK — is documented in
[Authorization](https://github.com/ultra-trace-systems/mascope/blob/master/docs/authorization.md).

## Sample files vs. samples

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
  a batch to analyse that batch against it. Collections come in four types:
  **targets** (the compounds you want to detect, a match being a finding),
  **screening** (compounds that should not be present at all, a match being an
  alarm), **calibrants** (reference compounds used to calibrate the mass axis),
  and **diagnostics** (compounds used to monitor instrument health).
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

Ionization modes are shared reference data; editors and above can manage
them, under **Edit ionizations** on the **Raw files** tab.

### Versions of an ionization mode

An ionization mode is **versioned**. Changing what its results are computed
from - its polarity, its mechanisms, its calibrant or diagnostic collection,
or the isotopic purity of its labelled reagent - creates its next version,
shown as a tag such as **v2** beside its name in the ionization settings.
Renaming a mode, or changing its token or the instrument it belongs to,
changes no result and creates no version.

Samples already processed keep the version they were processed under, so
their results still say what produced them. Mascope does not recompute them
when the mode changes. It flags the batches that contain them instead:

- for **recalibration** when the calibrant collection changed;
- for **re-matching** when the mechanisms changed. A change of the diagnostic
  collection alone flags only the daily acquisition batches, since an
  analysis batch is matched against the collections you gave it.

A flagged batch shows a status icon in the *Batches* pane: scales for a
recalibration, circling arrows for a re-match. Click the circling arrows to
refresh the matches. Click the scales to open the calibration dialog; saving
the new calibration there needs the admin role in the instrument's
workspace, and leaves the batch flagged for its re-match.
[Run matching](../guides/target-collections.md#run-matching) has the steps.

Re-matching or recalibrating a batch moves its samples onto the mode's
current version. The re-match also gives a daily acquisition batch the
current version's calibrant and diagnostic collections in place of the
earlier version's. So does re-processing a file into its daily batch, which
flags the batch for re-matching when its collections change. A collection
you attached to the batch yourself stays, and an analysis batch keeps all of
its collections. If a daily batch still
lacks a collection its mode names after the re-match, attach it under
**Edit batch targets**.

Re-matching or recalibrating a single sample, running peak assignment on it,
or re-processing its raw file moves only the samples concerned. Their batch
keeps its flag: the circling arrows until you re-match the batch, and the
scales until you recalibrate it, which a re-match does not clear.

## Sample metadata: annotations and registry fields

Two kinds of metadata describe a sample:

- **Batch annotations** say what a sample is in one study: its stage, group or
  replicate. They are free-form labels with text values, set on the samples of
  a batch of your own, and only that batch sees them. An **attribute
  template** is a named list of such labels that you pick when you add
  samples.
- **Registry fields** say what was physically measured: the site, the
  environment, the inlet, the campaign. Each is a typed field with a key, a
  label, a type (text, number, date and time, one of a list, or tags), a unit
  for a number, and the values a list or tags field allows. There is one
  registry for the whole server, so "site" means the same field on every
  instrument.

The registry is shared reference data. An account with the global editor role
or higher manages it in **Settings** › **Data** › **Metadata fields**: add a
field, edit it, retire it, restore it or delete it. A field's key is set when
the field is added and never changes. A field marked **In use**, one that an
attribute template selects or that has a value on a raw file, cannot be
deleted or change its type: retire it instead. A retired field keeps its key
and its values but takes no new ones, and the list leaves it out unless
**Show retired** is on. Mascope ships one field, **Environment**, a tags
field that says what was sampled; it cannot be deleted or retired, and its
values are the environments described below.

### Acquisition metadata

**Acquisition metadata** is the value of a registry field written on a raw
file, such as the site where the file was measured. It belongs to the file,
not to a sample:

- every sample of the file reads it, in every batch: the acquisition samples,
  and the copies in batches of your own;
- correcting a value corrects it in every batch at once;
- re-processing the file keeps it;
- a file acquired in two polarities carries it once.

**Who writes it.** An editor of the file's instrument workspace writes a
file's acquisition metadata. Everyone who can open a batch holding a sample of
the file reads it, so an editor of your own batch who has no role in the
instrument workspace sees the values and cannot change them.

**In the sample table.** The registry fields are columns of the **Samples**
table. To show one, choose **Choose columns** in the **...** menu above the
table and pick the field; with peak assignment on, first click the
[sample strip](../how-it-works/peak-assignment.md#the-main-area) on the main
area's left edge to open the table. The picker lists the fields after the
batch annotations, with the unit of a number. A link mark in a column's header
says that its values are the raw file's. A date and time is shown in UTC, and
tags are separated by commas.

To change a value:

1. Point at the cell and press the pencil, or double-click the cell. No pencil
   appears where you may not write the file.
2. Type or pick the value. A date and time is typed as `2026-06-01 12:00` and
   read as UTC. Empty the editor to remove the value.
3. Press Enter to save, or Escape to leave the value as it was. A list field
   saves when you pick a value, and a tags field when its list closes; Escape
   closes the list without saving.

The new value shows on every sample of the file, in every batch.

**In the batch chart.** With peak assignment off, the **X-axis** list of the
chart on the **Batch** tab offers the registry fields that the batch's samples
have a value of. A number field is drawn on a numeric axis and a date and time
field on a time axis; any other field is drawn as categories.

### Environments

An **environment** says what a sample was drawn from, such as a boreal forest
or a chamber experiment. Each environment has:

- a **key**, such as `boreal-forest`. It is set when the environment is added
  and never changes;
- a **label**, such as "Boreal forest";
- a **chemistry context**: one of the contexts Mascope ships, such as
  **Ambient air**, or **Not named** when the environment names none. **Not
  named** is not the context **No context**, which applies no chemistry prior;
- its **regimes**: the kinds of chemistry whose reference lists apply to its
  samples, such as `monoterpene_ox`. A reference list declares its regimes in
  its header, from the same vocabulary
  ([Reference compound lists](../guides/reference-lists.md#the-lists-that-ship-with-mascope)).

Regimes are what link an environment to reference lists: a list's curator
says which regimes the list applies to, and an environment names the regimes
of its samples. Adding an environment needs no change to any list.

```mermaid
flowchart LR
  E[Environment] -- names --> R[Regimes]
  L[Reference list] -- declares --> R
```

The environments are listed in **Settings** › **Data** › **Environments**,
for everyone signed in; **Show retired** adds the retired ones. An account
with the global editor role or higher can add, edit, retire, restore and
delete them there. A retired environment keeps its key.

Mascope ships three environments, marked **Mascope** in the list: **Boreal
forest** (ambient air; monoterpene oxidation and biogenic SOA), **Chamber:
monoterpene oxidation** and **Chamber: isoprene oxidation**. A shipped
environment can be edited and retired but not deleted, and an upgrade keeps
the edits made to it.

The **Reference lists** dialog, beside it under **Data**, shows the regimes
each list declares, and marks a list that applies to every sample **Always
active**.

A raw file is tagged with environments in its **Environment** field, as with
any other registry field ([Acquisition metadata](#acquisition-metadata)).
Peak assignment does not choose reference lists by environment.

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

Calibration runs automatically when a file is processed into samples. A batch
needs recalibration when its ionization mode is given another calibrant
collection, or when the compounds in that collection change. Mascope then
[flags the batch](#versions-of-an-ionization-mode), and recalibrating it
needs the admin role in the instrument's workspace.

See [How it works → Calibration](../how-it-works/calibration.md) for the method.

## Where to go next

- [Import data files](../guides/import-files.md) — get your own files into Mascope.
- [Build a target collection and run matching](../guides/target-collections.md) —
  put targeted analysis to work.
- [How it works](../how-it-works/index.md) — the processing pipeline behind samples.
- [Tables and columns](tables.md) — the tables the SDK and the AI toolkit return,
  and what each column in them means.
- [Guides](../guides/index.md) — task-by-task how-tos.
