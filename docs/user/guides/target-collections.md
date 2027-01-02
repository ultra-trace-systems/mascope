# Build a target collection and run matching

Matching is how Mascope answers "is my compound in this sample, and how sure
are we?" — you define the compounds to look for in a **target collection**,
attach it to a batch, and Mascope finds and scores them in every sample. This
guide walks through building a collection, running matching, and reading the
results.

New to the terms *target collection*, *compound*, *ion*, and *match score*?
See [Concepts → Targeted analysis](../concepts/index.md#targeted-analysis)
first — this guide assumes them.

## Prerequisites

- A **batch with samples** in it — see [Import data files](import-files.md).
- An **editor** role (or higher) in the workspace.
- The batch open (click it in the navigation sidebar's outline), so the
  *Target collections* pane (bottom-left) is showing.

## Create a collection

1. In the *Target collections* pane, click the **Create target collection**
   plus button. The *Create target collection* dialog opens.
2. Fill in a **Name** (and optionally a **Description**).
3. Pick the collection type: **TARGETS** for the compounds you want to detect,
   **SCREENING** for compounds that should not be present at all (see
   [Screening for compounds that should not be present](#screening-for-compounds-that-should-not-be-present)),
   **CALIBRANTS** for mass-axis calibration references, **DIAGNOSTICS** for
   instrument-health monitoring. For this guide, choose **TARGETS**.
4. Choose the **workspace scope** — which workspace the collection belongs to.
   The list offers the workspaces where you are an editor or above,
   instrument workspaces included; admins can also pick *Global (all
   workspaces)*. A collection scoped to an instrument's workspace is seen by
   that workspace's members only, and can be attached to its acquisition
   batches. **Create** stays greyed out until the collection has a name, a
   type and a scope: hover over it to see which one is missing.

### Add compounds

You only provide the neutral molecule — a **formula**, plus an optional name.
Mascope generates the target ions (one per configured ionization mechanism) and
their isotopic patterns automatically; at match time it uses the ions that fit
each sample's ionization mode.

Three ways to fill the **Compounds** tab, mix and match freely:

- **Paste from a spreadsheet.** Copy cells and paste them onto the left-hand
  *Collection* panel: one column is read as formulas; two columns as name +
  formula; three columns as name + formula + CAS number. Up to three more
  columns give the structure, in this order: InChIKey, InChI and SMILES. A
  paste with a malformed InChIKey or InChI is refused and names the cell.
- **Import existing.** In the *Add compounds* panel, pick a source — another
  collection, or *All compounds* — search, and tick the compounds you want.
  The checkbox in the table's header ticks or unticks every compound the
  search shows, and leaves the ones it hides as they were.
  Compounds are shared reference data, so reusing beats recreating.
- **Create new.** Switch the toggle to *Create new* and enter a **Formula**
  (required) and a **Name**. Open the *Structure* group to give the CAS
  number, InChIKey, InChI and SMILES too. Then click **Create compound**. If
  the compound already exists in Mascope, the button reads **Add compound**
  and reuses it.

You can also add a compound straight from what a run found. A row of the
assignment ledger, a sample's **Assignments** or the batch's **Batch peaks**,
has an **Add to collection** button among the actions at its end; it shows
when you point at the row. It opens a small form with the row's
neutral formula. Where a reference list names the formula, the form also
carries the list's first name for it and that name's InChIKey, so the compound
keeps its structure. Pick one of the batch's collections under **Collection**
and click **Create**, or **Add** when the compound already exists. A
collection built from a reference list is not offered: its compounds are the
list's. A compound with an InChIKey is matched by that key, or by its name and
formula when the stored compound has no key, as in the next section.

#### How a row is matched to a stored compound

Each pasted or entered row either reuses a compound Mascope already holds or
creates a new one. Mascope looks for a stored compound in this order:

1. **InChIKey.** When the row and a stored compound both carry an InChIKey,
   the key decides. The same key is the same compound, whatever its name. A
   different key is never the same compound, even with the same name, formula
   or CAS number.
2. **CAS number.** Otherwise a stored compound with the row's CAS number is
   reused.
3. **Formula.** Otherwise a stored compound of the row's formula is reused.

```mermaid
flowchart TD
  A[Pasted or entered row] --> B{"A stored compound with its InChIKey?"}
  B -- yes --> R[Reuse it]
  B -- no --> C{"Its CAS number on a compound with another InChIKey?"}
  C -- yes --> X[Refused]
  C -- no --> D{"A stored compound with its CAS number?"}
  D -- yes --> R
  D -- no --> E{"Same formula, and no other InChIKey?"}
  E -- yes --> R
  E -- no --> N[Create]
```

So a row whose InChIKey differs from that of a compound with the same formula
is an isomer, another compound: Mascope creates it, and an icon beside its
*Create* badge names the compound it was told apart from. Two isomers pasted
under one generic name, such as two xylenes, are both created. A row with the
stored compound's InChIKey is that compound and reuses it, and an icon says it
matched.

A row with the CAS number of a stored compound whose InChIKey is another is
refused. One CAS number names one substance, so one of the two is wrong: the
paste is refused and its message names both compounds. Correct the CAS number
or the InChIKey and paste again.

After a save, its message counts the compounds it created and, when there are
any, the rows it reused from the library instead.

A row that reuses a compound already in Mascope keeps that compound's
structure, also when the compound has none yet. A pasted or entered InChIKey,
InChI or SMILES is not applied to it,
and an info icon beside the row's status says so. The structure of a stored
compound is changed in *Edit compound*: right-click one of the compound's ions
in the collection's ion table, and open the dialog's *Structure* group. The
structure says what the target stands for; a match on its formula does not
confirm it. An InChI has to describe the compound's
formula: Mascope refuses one that names another formula, since a wrong
structure is worse than none.

Each row in the collection list gets a status badge — *Create*, *Add*, *Keep*,
or *Remove* — so you always see what saving will change.

#### Mark optional calibration anchors

A **CALIBRANTS** collection's list has an **Optional anchor** checkbox on each
row. Tick it for a compound that is not in every file, such as a background
compound that one instrument's spectra show and another's do not. A TOF
calibration fit has to keep a set share of its collection's lines to be
verified. The lines of an optional anchor count toward that share only in the
files where the fit kept them, so a file without the compound is judged on
the rest of the collection
([Calibration → Verification](../how-it-works/calibration.md#verification)).

- The checkbox of a compound that this save creates is greyed out. Save the
  collection, open it again with the **Edit** entry of its right-click menu,
  and tick it then.
- Saving a change to the marks asks you to confirm first: the batches
  calibrated with the collection are flagged for recalibration, and nothing
  is re-run until you recalibrate them. A compound you remove loses its mark.
- Compounds you take from another calibration collection with *Import
  existing* arrive with that collection's marks. A line under the
  *Collection* picker says how many arrived marked and from which collection:
  untick those you do not want.
- Compounds taken from *All compounds* arrive unmarked, and taking compounds
  never changes the mark of one your collection already holds.

#### Find a compound's structure

Rather than paste an identifier, pick the structure from the reference lists
Mascope holds. A formula is shared by every isomer, so picking from the
compounds that have it keeps you from pasting the key of another one.

1. In *Edit compound*, open the *Structure* group. It is already open when the
   compound has a CAS number.
2. Click **Find structure**. The dialog lists the compounds of the active
   reference lists that have this formula and a structure. The ones with the
   compound's CAS number come first, tagged *CAS*, then the ones with its
   name, tagged *name*. Each row shows its InChIKey, its CAS number where the
   list records one, the list it comes from and its licence. **Show more**
   reads further rows.
3. Click **Use** on a row. Its InChIKey, InChI and SMILES replace the ones in
   the group; a row without one of them leaves that field empty. Its CAS
   number replaces the compound's; a row that records none leaves the
   compound's CAS number as it is.
4. Click **Save**. The InChI is checked against the formula as when you type
   it.

When no active reference list has a structure for the formula, the dialog
says so. The lists Mascope ships name formulas without structures; a source
your administrator loaded, such as CompTox or a
[custom list](reference-lists.md) with InChIKeys, gives them.
Pasting stays possible. As with a typed structure, a picked one says what the
target stands for, not what a peak is.

### Assign and save

On the **Batches** tab, tick the batches to analyse with this collection — the
batch you have open is pre-selected when its type is compatible. Click
**Create**, review the summary (scope, batch assignments, compound counts), and
confirm with **Create**.

The collection now shows in the *Target collections* pane of each batch you
ticked. Its matches are not computed yet: go on to
[Run matching](#run-matching).

## Attach or detach an existing collection

To analyse a batch against a collection that already exists:

1. Right-click the batch in the sidebar's outline (or in the top bar's
   breadcrumb, or an empty part of the *Target collections* pane) and choose
   **Edit batch targets**.
2. The dialog opens on the collections. Tick the ones to attach — or untick
   to detach. Detaching never deletes the collection. Use the type filter
   (*Targets / Screening / Diagnostics / Calibrants / All*) and search to find them.
3. Click **Save**.

The mirror image also works: right-click a collection and choose **Edit
batches** to assign it across many batches at once. For a global collection
the dialog lists only the batches in your own workspaces, unless you are a
global admin. Batches elsewhere that use the collection keep it when you save.

## Run matching

Changing a batch's collections (or a collection's compounds) does not
recompute matches immediately — the batch is *flagged*: its status icon
changes to circling arrows with the tooltip *"Batch has been modified, matches
may be out of date"*. The open batch shows the icon beside the **Samples**
title above its samples. In the sidebar's outline it shows at the end of the
batch's row, but only when the batch's name leaves room for it: a long name,
as most acquisition batches have, pushes it out of sight. A batch that
already waits for an m/z recalibration (a scales icon, after its ionization
mode's calibration collection changed) keeps that icon: once recalibrated, it
is flagged for a rematch, which picks up the target changes too. A rematch forced on such a
batch leaves it waiting for the recalibration, whether it succeeds, matches
only some samples or fails: a rematch does not re-fit the m/z axis. A batch
edited while its matching runs is still flagged when the run finishes,
because the run's matches predate the edit: refresh it again once that run's
toast has come.

- Open the batch's menu, with the **...** after its name in the sidebar's
  outline or the top bar, or with a right-click on it, and choose **Process →
  Refresh matches**. Or click the status icon. From the keyboard, open the
  menu in the outline with the menu key or `Shift`+`F10`. (**Process →
  Rematch from scratch** removes every match and computes them all again: use it
  if results look stale after parameter changes.)
- To refresh a whole dataset at once, open its menu in the sidebar's outline and
  choose **Process → Refresh matches**. Unlike the per-batch entry this one asks
  you to confirm first, because the run walks the whole dataset and cannot be
  stopped once it starts. Its batches are refreshed one after another, newest
  first; batches that are already up to date are skipped, and a batch that is
  mid-processing is left alone. A toast reports what was done when the run
  finishes.
- While matching runs, the status icon turns into a spinner, progress bars appear
  along the bottom edge of the app, and a toast reports completion. New files
  processed into a batch are matched automatically as part of processing.

## Screening for compounds that should not be present

A **TARGETS** collection lists compounds you look for and may well expect to
find, such as the compounds you monitor in ambient air: a match is a finding.
A **SCREENING** collection lists compounds that should not be present at all:
a match is an alarm. The colour of a match's chip says how confident the match
is in both; a Screening collection's match at the possible threshold or above
also carries a red siren, the **alarm** mark, and its tooltip says so.
Diagnostics and calibrants never alarm.

Both kinds can be attached to the same batch. A sample's chip in the sample
list shows an alarm first when there is one: the Screening compound that
raised it, with the siren. When nothing on the screening list reached the
possible threshold, the sample's chip shows its best finding instead, with no
siren. A compound in both a Targets and a Screening collection is shown as the
Screening collection's, so its alarm is not lost.

To turn an existing collection into a screening list, right-click it in the
*Target collections* pane, choose **Edit '<name>'**, pick **SCREENING** as its
type and save. The collection and ion tables flag its matches as alarms at
once. Its batches are flagged for a refresh, as after any change of type (see
[Run matching](#run-matching)): refreshing them brings the sample list's chips
up to date.

## Read the results

- **Target collections pane** — each attached collection carries a
  colour-coded percentage tag: the batch-level match score. A probable match
  is **green**, a possible one **amber**, and one below the possible threshold
  **grey**. A *Screening* collection's possible or probable match also
  carries a red **alarm** mark, a siren; the colour still says how confident
  the match is. The pane's help card shows the legend with its thresholds.
- Click a collection to open its **ion table**: every target ion with its
  score, formula, compound, and ionization mechanism. With a sample selected,
  open an ion's match in the **Match** tab with its expander (*Open match*),
  with Enter on its row, or with *Open match* in its right-click menu. Clicking
  a row only selects it, for the Batch tab's chart. **‹ Collections** at the
  top left of the ion table goes back to the list of collections; the top
  bar's breadcrumb names the collection and the ion whose match is open.
- **Match tab** — one ion in detail: the matched isotopes with their *m/z* and
  relative abundances, the spectrum around each isotope, and the timeseries of
  the ion's matched peaks over the scans of the selected sample (time in
  seconds; it is drawn only while exactly one sample is selected). The ion
  across the batch is the Batch tab's chart. It opens on the ion's
  monoisotopic isotope — the table marks that row, and the first spectrum is
  drawn around it, with a second one for whichever isotope you select. For a bromine- or chlorine-rich
  ion that is the lightest line of the cluster rather than the tallest, and for
  an ion made with a labelled reagent such as 15N-nitrate it is the labelled
  line rather than the reagent's unlabelled remainder one mass unit below it.
- **Batch tab** — the batch-wide overview chart. It always plots the TIC of
  each sample in the batch. Until you select a collection, a line above the
  chart asks for one, and its **Go to target collections** button takes you to
  the list. With a collection selected, the chart adds the matched intensities
  per sample of the collection's selected ions. An ion's square is filled where it is a probable match in at
  least one sample, and open otherwise. Its title counts the samples and the
  selected ions; the batch and the collection are named in the breadcrumb.
  Click an ion's data point to jump to that sample's match.
- **Tabs that open by themselves** — when a match has loaded, or a batch's
  samples have, the app can switch to that tab, whose name then flashes once. A
  tab you clicked yourself stays open for the next five seconds, unless what it
  shows is gone.

!!! note "Matching and peak assignment coexist"

    [Peak assignment](../how-it-works/peak-assignment.md) is off by default.
    Switched on, the assignment ledger takes the main area in place of the
    collection and ion tables and the chart tabs, and the collections are
    matched and scored as before. A target's match is one click away: **Open
    match**, in the **...** menu of a ledger row a target compound names or on
    that row's card, shows the Match view described here in the detail
    column, with the match-parameter drawer and *Rate Match*. **Back to the
    assignment** closes it. The two answer different questions: Match reads one
    *target* ion in one sample, the ledger reads every *peak*.

### Tune the match parameters

In the **Match** tab, or in the Match view that **Open match** shows with peak
assignment on, the sliders button (top-left, *Match parameters*) opens the
parameter drawer for the visualized ion. **Isotope settings** (**m/z
tolerance [ppm]**, **Min. isotope abundance [%]**, **Isotope ratio
tolerance**) and **Peak settings** (**Min. peak intensity**) change what
counts as a match. The match redraws as you change one of them, except
**Min. isotope abundance [%]**, which takes effect when matches are next
computed. The **Match score thresholds** (**Possible match [%]**, **Probable
match [%]**) only re-categorise the scores you already have. **Save
parameters** stores the values for this ion on this instrument and flags the
batches that use the ion: [refresh their matches](#run-matching) to apply
them. **Set defaults** puts the default values back.

### Record your judgement

The star button (top-right of the Match tab, *Rate Match*) records your expert
verdict on the visualized match: **Detection**, **Ambiguous**, or **No
Detection**. If your rating disagrees with the algorithm, a short
questionnaire asks what you saw, so the disagreement is captured with context.

## Take the results further

For anything beyond the built-in views — custom plots, statistics, reports —
load the results with the Python SDK, which pulls peaks and matches straight
into dataframes in a notebook or script:

```python
from mascope_sdk import MascopeClient

mascope = MascopeClient(workspace="My Workspace")
peaks = mascope.load_peaks(dataset="My Dataset", batches="My Batch", matches=True)
```

See [SDK & API](../sdk/index.md) for installation and the full reference.

## Troubleshooting

- **The collections pane is empty.** It only lists collections once a batch is
  focused — open one in the sample browser first.
- **A collection cannot be ticked in *Edit batch targets*.** Greyed-out
  entries with a lock icon belong to another workspace; recreate the
  collection in this workspace or move your batch.
- **Scores did not change after editing a collection.** Matching has not run
  yet — check the status icon beside the batch's **Samples** title, and
  refresh its matches from the batch's **Process** menu.
- **Editing a calibrants collection warns about calibration.** Changing
  calibrants, or which of them are optional anchors, affects how samples are
  calibrated. Affected batches are flagged for recalibration, which needs the
  admin role in the instrument's workspace. See
  [Concepts → Calibration](../concepts/index.md#calibration).
