# First steps in the app

This page is for the first time you open Mascope — typically at an address your
organisation runs, with an account an administrator created for you. It walks
you from signing in to having a place ready for your own data.

!!! tip "No Mascope to log in to yet?"
    [Run the demo](index.md) instead — one Docker command gives you a local
    Mascope preloaded with real data to click around in.

## Sign in

Open your Mascope address and enter your **Email** and **Password**, then click
**Login**. There is no self-service signup or password reset — accounts are
created by an administrator, so if you are missing yours (or a password reset),
ask them.

Some servers also show a check that you are human under the password, from
Cloudflare. Most of the time it passes by itself after a moment; sometimes it
asks you to tick a box. **Login** stays greyed out until it has passed. If the
check cannot load, for instance because something in your browser blocks
`challenges.cloudflare.com`, the form says so and you cannot sign in from that
browser until it can.

If your account has [two-factor authentication](../guides/two-factor.md)
turned on, signing in has a second step: enter the six-digit code from your
authenticator app (or one of your saved recovery codes). On a server that
*requires* two-factor authentication for your role, Mascope instead walks you
through setting it up right after your first sign-in.

### If Mascope asks you to set a new password

Right after signing in you may land on **Set a new password** instead of the
dashboard. That happens when your account was created with a password someone
else chose, when an administrator issued you a temporary one, or when an
administrator has asked everyone to set a new password. It is not a sign that
anything is wrong, and the screen itself says which of the three applies.

Enter your current password, then choose a new one. It must be at least 12
characters, must differ from your current password, and cannot be a commonly used
password or contain your email address or user name. The rest of Mascope stays
unavailable until you set it.

One thing to know: changing your password replaces your API access tokens. If you
use Mascope from a Jupyter notebook or the SDK, or you have paired an instrument
agent, you will need to generate a new token or pair again afterwards.

## The dashboard at a glance

After signing in you land on the dashboard. Everything happens on this one
screen:

- **Navigation sidebar** — down the left edge. At its top the workspace you
  are in: click it to switch workspace. Under it **Raw files**,
  [**Find samples**](#find-samples) and **Recent**, which open in the main
  area. Then the outline of the workspace: its
  **Datasets**, and under each dataset its batches. At the foot
  **Notifications**, **Help**, **Settings**, and your account: your name and
  role, which opens **Settings**, **About** and **Log out**.
- **Top bar** — a breadcrumb showing where you are, from the workspace down
  to the deepest thing you have open: workspace › dataset › batch › sample,
  then the target collection and the ion whose match is open, or with peak
  assignment on the ledger row you picked. While **Raw files**, **Find
  samples** or **Recent** is open it shows that page's name, then your batch
  dimmed. On the right are chips for the active filters of the open batch that the
  breadcrumb does not name, such as the target ions selected for the Batch
  chart; **clear all** clears them and the samples you opened.
- **Main area** — the open batch: across its top the *scope strip* (see
  [A window inside the batch](#a-window-inside-the-batch)), on the left the
  *Samples* pane, and under it
  the *match browser* with the batch's target collections and their matched
  ions; on the right the working views, as tabs: **Batch**, **Sample** and
  **Match**. Tabs enable as their subject exists — **Batch** needs a batch with
  samples, **Sample** a selected sample, **Match** a visualized ion match.
  **Raw files**, **Find samples** and **Recent** take the whole main area while
  they are open.
- **Bottom edge** — a thin progress strip; each running server task (upload,
  processing, matching) shows as a colored bar with a tooltip.

```mermaid
flowchart LR
  S["Sidebar:<br/>workspace, destinations,<br/>outline"] --> B["Batch clicked:<br/>samples and charts"]
  S --> R["Raw files, Find samples<br/>or Recent: the whole main area"]
  R -- "a batch clicked" --> B
  R -- "Esc, the destination again,<br/>or the dimmed batch" --> B
```

To go back from one of them to the batch you had open, click
the destination again, press `Esc`, or click your batch in the breadcrumb,
where it shows dimmed after the destination's name. The filter chips of the
batch step aside while a destination is open, and come back with the batch.

### The breadcrumb

The breadcrumb is the one place that spells out where you are; the panes
under it name only what they list. Click any crumb to go back up to it: what
was open below it closes. Right-click a crumb for the same menu its row has,
such as **Edit batch targets** on the batch or a collection's edit and delete
entries on the collection. The **...** after the batch opens the batch's menu
too, so its actions stay in reach while the sidebar is folded.

Where the names do not fit, they are cut short, but never to less than about
eight characters; point at a crumb for its whole name. When that is still too
wide, the workspace shrinks to its icon, and then the levels after it, the
dataset first, fold into a **...** right after the workspace. Click it for a
list of the folded levels: click one to go to it, or right-click it for its
menu. The deepest level stays in the breadcrumb.

The arrows on either side of the batch step to the previous or next batch in
the order the sidebar lists them. The arrows on either side of the sample step
through the batch's samples in the order the *Samples* pane shows them, sorted
and filtered as you left it, and the spectrum follows. When the *Samples* pane's search hides the open sample,
the right arrow steps to the first sample the pane shows. An arrow is greyed
out at either end of its list, or when there is nothing to step to; its
tooltip says why.

### The sidebar and its outline

The outline lists the workspace's datasets by name. Click a dataset to open it
and see its batches; the caret beside it opens or closes it without going
there. Click a batch to open it. The batch you have open is marked with an
orange bar and bold type, and its dataset is bold.

While a batch is open, clicking another dataset only opens it in the outline:
the batch stays on screen until you click a batch of the other dataset.

Point at a dataset or a batch and a **...** shows at the end of its name. It
opens the menu of its actions: edit, cut, copy, delete, process and more. A
right-click opens the same menu.

**Process** holds what recomputes a batch or a sample, each with a line on
what it does:

| Entry | What it does |
|---|---|
| **Recalibrate m/z** | Opens the calibration dialog, which fits the m/z axis again on the calibrants ([Calibration](../how-it-works/calibration.md)). |
| **Refresh matches** | Computes the matches that are missing or outdated and keeps the rest. Use it after you changed the targets. A dataset has this entry too, for all its batches. |
| **Rematch from scratch** | Removes every match and computes them all again. Use it when matches still look stale after a refresh. |
| **Re-detect peaks** | On a sample: finds the peaks of its file again, then rematches every sample made from that file. |

While a batch is being processed its menu does not open, and its **...** is
greyed out. A batch also shows its status icon at the end of
its row when its name leaves room for it; a long name, as most acquisition
batches have, pushes the icon out of sight. A click on the icon does the
same: it recalibrates a batch that needs it, else refreshes the matches. The
batch you have open always shows the same icon beside the **Samples** title
above its samples.

A batch built from a filter shows an orange number beside that icon when new
samples match its filter: how many a refresh of the batch would add. It counts
the samples of the instruments you can see, so a colleague may read another
number. The number is brought up to date when you open the dataset in the
outline or reload the page, and when the batch is refreshed, copied or moved;
it goes once nothing is new.

In an instrument's `Acquisitions` workspace the batches are grouped by month,
newest first, and each month starts closed but for the month of the batch you
have open. Under its month a batch whose name starts with its date shows the
day and the rest of the name, such as `11 - Bromide` for `2025-08-11 Bromide`;
hover it for the whole name. A month that is closed shows how many batches it
holds, and so does the dataset you are in.

The **+** beside **Datasets** creates a dataset; the **+** at the end of a
dataset's row creates a batch in it, and a right-click on that **+** pastes a copied or cut batch, or samples, into the
dataset. A right-click on the empty space under the datasets pastes a cut
dataset.

From the keyboard the outline is one stop of `Tab`. It lands on the node you
were on last, else on the batch or dataset you have open, else on the first
dataset.
Then:

| Key | What it does |
|---|---|
| `Down` and `Up` arrows | Move to the next or the previous node you can see. |
| `Right` arrow | Open a closed dataset or month; on an open one, move to its first batch or month. |
| `Left` arrow | Close an open dataset or month; elsewhere, move up to the dataset or month it is in. |
| `Home` and `End` | Move to the first or the last node you can see. |
| `Enter` or `Space` | Do what a click does: open the batch, open the dataset, open or close the month. |
| `+` | On a dataset, create a batch in it, as its **+** does. |
| The menu key or `Shift`+`F10` | Open the node's menu, as its **...** does. The two keys do the same on a focused row of any table whose rows have a menu. |

A batch's status icon in the outline is not a stop of its own: to refresh its
matches or recalibrate it from the keyboard, open the batch's menu and pick
**Process**. The icon beside the **Samples** title of the open batch is a stop
of `Tab`, and `Enter` on it does what a click does.
The outline over the rail, below, takes the same keys.

On a window narrower than about 1400 pixels the sidebar folds to a narrow rail
of icons, so the batch keeps its width. Hover over the rail's **Outline** icon,
or click it, to open the outline over the main area; it closes when you pick a
batch, press Esc or click elsewhere. **Collapse** at the sidebar's foot folds it
on any window, and the rail's **Expand the sidebar** or **Pin the sidebar
open** at the foot of the outline keeps it open on a narrow one. The browser
remembers your choice.

Drag the sidebar's right edge to make it wider for long dataset and batch
names, or narrower, and double-click the edge to return it to its usual width.
From the keyboard, press Tab until the edge has the focus, then the left and
right arrow keys; Home and End make it the narrowest and the widest. The
outline over the rail takes the same width, and the browser remembers it.

**Recent** lists the batches you opened lately in this browser, newest first,
with how long ago you opened each; hover that for the time itself. Click one to
open it again.

**Help** at the sidebar's foot holds **Help mode** (also `Alt`+`H`): hover
anything while it is on and Mascope explains what you are looking at. Its
**Documentation** opens this documentation in a new tab.

Mascope remembers where you were: reloading the page restores your selection.
The browser's address bar follows where you are, so you can bookmark a place,
and two browser tabs on different batches each keep their own. The browser's
**Back** and **Forward** buttons step between the places you went: **Raw
files**, **Find samples** or **Recent** opened, another workspace, dataset, batch or target
collection, a sample opened and closed again, another peak picked in the
same sample, or another batch peak opened from the **Batch peaks** ledger in
place of the one open, is a step; clicking from one sample to the next is not,
and neither is picking the first peak in a sample, opening the first batch
peak or closing it. The open batch peak is part of the address too, so a
reload or a link opens it again. While **This sample** shows the sample's
card in its place, the address leaves it out. After browsing many peaks, the
breadcrumb still goes up a level in one click. To show a colleague exactly what
you see, use **Copy link to this view** in the top bar and send them the link,
or copy the address. A link taken while **Raw files** is open opens on **Raw
files**, one taken in **Find samples** opens on the same filter, and one taken
with a window set opens on the same window.

### A window inside the batch

A chamber run or a long acquisition often asks about part of a batch: the last
thirty minutes, or the hour after an event. The *scope strip* across the top of
the open batch narrows the batch view to such a window without building a batch
for it.

From left to right the strip shows:

- **Chips** naming the batch's instrument and its ionization modes.
- **Batch** and **Window**, the scope in force. **Batch** is the whole batch;
  **Window** lights up once a window is set, and its tooltip gives the window's
  start, end and length.
- **30 min**, **24 h**, **7 d**, **30 d**, **6 mo**, **Custom** and **Now**,
  ranges across batches. They are greyed out: they will open the coming
  *Explore* view, with the batch's instrument and modes.
- The **coverage strip**: one mark for each sample of the batch, placed at the
  middle of the time the sample covers, so the gaps between samples show. Its
  two ends are labelled with the batch's first and last time.
- How many samples are in the scope, such as `12 of 40 samples`, the time zone
  of the instrument's clock, and **Clear**.

To set a window, drag across the coverage strip. The marks of the samples
inside the window turn orange, and three things follow it:

- The *Samples* pane lists only the samples inside the window. Samples you had
  selected outside it are deselected.
- The batch ledger, on **Whole batch**, lists only the batch peaks seen in
  the window's samples. Its **Samples** column counts those samples alone:
  `3/8` is seen in 3 of the window's 8 samples of that mode and instrument
  type.
- The batch chart, on its **Datetime** or **Time of day** axis,
  zooms to the window, and stays there as its data reloads. Double-click the
  chart to see the whole batch again; the window itself stays.

A sample is inside the window when its start falls inside it: the start of its
file, plus where the sample begins in that file. All times are on the
instrument's own clock, as its files record them; the strip names the zone,
such as `UTC+02:00`.

**Clear** or **Batch** returns to the whole batch. Opening another batch leaves
the window behind. The window is part of the address, so a reload, a bookmark
and a shared link keep it. Setting or clearing a window is not a step of its
own for the browser's **Back** button.

The time series under a sample's spectrum counts seconds from the start of the
sample's file, and does not follow the window.

```mermaid
flowchart LR
  D["Drag across the<br/>coverage strip"] --> W["Window set"]
  W --> L["Samples pane:<br/>samples inside it"]
  W --> G["Batch ledger:<br/>peaks seen in it"]
  W --> C["Batch chart:<br/>zoomed to it"]
  W -- "Clear or Batch" --> B["The whole batch"]
```

### Find samples

**Find samples** in the sidebar searches the samples of every instrument you
can see, whatever day or batch they were acquired in. It finds them by what was
recorded at acquisition, and makes a batch of what it finds.

- **The values** are listed on the left: instrument, chemistry, polarity,
  instrument type, m/z range, method, and whether the sample has MS2. The
  number beside each is how many samples have it, with the rest of your filter
  applied. Click a value to keep only its samples; click it again to take it
  out. Two values of one list mean either of them. Values of different lists
  must all hold.
- **The dates** are at the top of the same column, **First day** and **Last
  day**. Pick a day in the calendar, or type it in full, such as `2025-08-25`.
  You can also drag across the strip above the samples, which shows how many
  samples each month has, or click a month. Days are in UTC.
- **The filter** is written out above the strip, one chip for each value. Click
  the cross on a chip to drop it, or **Clear the filter** to start again.
- **The samples** are listed under their count. Sort them by a column header.
  The **Samples** column counts the samples made from the same file, as in
  **Raw files**; click the number to open them.

What you find are the original samples the instruments recorded, not the copies
in your own batches.

Two buttons turn the filter into a batch:

- **Create batch from this filter** copies the samples into a new batch. Choose
  the workspace, the dataset, a name and the target collections. When the
  filter finds more than 100 samples, Mascope asks you to confirm the number
  first.
- **Add to the open batch** copies them into the batch you had open. Samples it
  already has are not added twice. The batch takes the filter as its own, in
  place of one it had. From its first filter on, samples you delete from a batch
  stay out. Samples you deleted before that come back if the filter finds them.

Both run in the background, with a notification when the samples are in. A
button that is greyed out says why in its tooltip. To take only some of the
samples, tick them and click **Copy selected**, then paste them into a batch
from its right-click menu.

**Refreshing the batch.** A batch made this way keeps its filter. When new
samples have come in, the batch shows their number in orange in the sidebar.
Right-click the batch there and choose **Refresh from its filter**. Mascope
shows what it would add before it adds anything:

- new samples the filter finds now;
- samples you deleted from the batch. They stay out unless you tick them;
- samples whose chemistry was corrected after they were copied. They stay as
  they are. To replace one, delete it from the batch. Then find it in **Find
  samples** under its new chemistry, tick it, click **Copy selected** and paste
  it into the batch.

A refresh only adds samples. **Open in Find samples** in the same dialog opens
the batch and its filter, to see everything it finds or to change it. Give the
changed filter to the batch with **Add to the open batch**.

```mermaid
flowchart LR
  F["Filter in<br/>Find samples"] -- "Create batch" --> B["Batch that keeps<br/>the filter"]
  F -- "Add to the open batch" --> B
  N["New samples<br/>acquired"] --> R["Refresh from<br/>its filter"]
  B --> R
  R -- "what you confirm" --> B
```

## Pick or create a workspace

Everything you analyse lives in a [workspace](../concepts/index.md#workspaces-and-sharing).
On first login the main area lists the workspaces you can open: click one.
Later, switch workspace from the top of the sidebar, where the open workspace
is named: click it for the list, which you can search.

If your team already has a workspace, select it and you are done. To create
your own, click **Create workspace** under the list, give it a name and
description, and click **Create**. You become its owner and can invite
members later (right-click the workspace in the list → **Manage members**).

The sidebar's foot opens **Notifications** (a log of past toasts) and
**Settings** — Settings has your account details, **Change password**,
**[Two-factor authentication](../guides/two-factor.md)**, the light/dark
**Theme** toggle, the **Density** switch, and **API Access Tokens** for the
[SDK](../sdk/index.md) and the
[File Agent](../instruments/index.md#the-file-agent).

**Density** is *Comfortable* or *Compact*. Compact gives the tables shorter
rows and the input fields less padding, so more fits on a laptop screen; text
keeps its size in both. Like the theme, the choice is kept in this browser.

## Create a dataset and a batch

With a workspace selected, the sidebar's outline shows its **Datasets**. Data
is organised as workspace → dataset → batch → samples — the
[data hierarchy](../concepts/index.md#the-data-hierarchy) explains each level.

1. Click **Create dataset** (the **+** beside **Datasets** in the sidebar, or
   **Create the first dataset** in an empty workspace), name it after your
   study or campaign, and click **Create**. The
   same dialog takes the dataset's licence, authors, keywords, related
   publications and funding; all of them are optional and can be added later
   by editing the dataset, and the batch spreadsheet export lists them on its
   *Batch* sheet. **Chemistry context** names what the samples were drawn
   from, such as ambient air or a chamber: peak assignment searches under it
   ([The chemistry a run searches under](../how-it-works/peak-assignment.md#the-chemistry-a-run-searches-under)).
2. The new dataset opens. Click **Create the first batch** in the main area,
   or the **+** at the end of the dataset's row in the sidebar, name the batch,
   and click **Create**. A batch holds
   the samples you will analyse and compare together. A batch can name a
   **Chemistry context** of its own, which its runs take before the
   dataset's.
3. Click the batch in the sidebar to open it. The *Samples* pane is empty —
   time to get data in.

To open another batch, click it in the sidebar's outline: the batches stay
listed there while one is open.

A sample's actions are in the menu that a right-click on its row opens, or the
**...** at the row's right end. The **...** above the table holds what applies
to the whole table: **Select all samples** selects every row the search leaves,
**Choose columns** picks the columns, and **Download batch** has the downloads
of the batch's menu.

Under **Choose columns**, **All** lists what a
sample records, **Selected** the columns shown now, and **Advanced** the
internal identifiers, such as **Sample file id** or **Filter**, which support
may ask you for. A column you added from there stays until you remove it.
**Reset** returns to the default columns.

## Get data in and analyse it

- **[Import data files](../guides/import-files.md)** — get raw instrument
  files into Mascope and copy the automatically processed acquisition batches
  into your workspace.
- **[Build a target collection and run matching](../guides/target-collections.md)**
  — tell Mascope what compounds to look for, and score every sample against
  them.

Once samples and matches exist, the remaining tabs come alive:

- **Batch** — compare matches across all samples in the batch.
- **Sample** — the selected sample's sum spectrum and detected peaks, with
  the peak list and the composition search.
- **Match** — one ion's match in detail: per-isotope spectra, the timeseries of
  matched peaks, and the match parameters.

With [peak assignment](../how-it-works/peak-assignment.md) switched on, an
open batch has no tabs. The main area leads with the chemistry: the sample
table folded to a strip on its left edge, the assignment ledger of the focused
sample or of the whole batch, and beside it the detail, with the peak
inspector over the spectrum and the time series:
[The main area](../how-it-works/peak-assignment.md#the-main-area) describes it.

The [Concepts](../concepts/index.md) page explains the terms these views use;
[How it works](../how-it-works/index.md) covers the processing behind them.
