# mascope_viz

Visual digests of Mascope data: a package beside
[`mascope_sdk`](../sdk/README.md) that turns a scope of data (a dataset, a set
of batches, a time range) into charts, an interactive dashboard (HTML) and a
report (PDF), for the long time series the app does not draw. The design is
[`docs/dev/visual_digest.md`](../../docs/dev/visual_digest.md).

The package is young: it has its data layer, the scope, the campaign store
and the views, a command line over them, the Figure spec charts are drawn
from and its two renderers, the tier-1 chart kinds, the digests and their
bundles with their report (PDF) and dashboard (HTML), and its test backbone.

## Scope

A `Scope` names what a digest is about; `resolve` turns it into the batches,
files and collections it covers, through the SDK's listings.

```python
from mascope_sdk import MascopeClient
from mascope_viz.data import Scope, resolve

client = MascopeClient()
resolved = resolve(
    client, Scope(dataset="Spring campaign", start="2026-03-02", end="2026-03-05")
)
resolved.batches  # one row per batch, oldest first, with its sample count and span
resolved.files  # every file acquired in the range, in_batch says whether a batch holds it
resolved.key  # the same short hash for every spelling of the scope
```

A time without a zone is in the instrument's acquisition zone (`tz=` names
another), and a sample is in the range when its file started in it, the end
excluded. With a range, only the batches whose samples reach it have their
samples listed: the batch listing gives each batch's span, so a month of a
long dataset reads that month's batches, not the dataset's. A server older
than that span gives none, and every batch is read. Names match as literal text, a compiled `re.Pattern` as a regex;
of `batches`, a string names one batch and a pattern every batch it matches.
`mode=` takes an ionization mode's name, as `mascope.ionization.modes()`
lists it; with `instrument=`, only that instrument's modes and those of
every instrument are looked at.
A name that matches several objects is not an error: `resolved.ambiguous` is
true, `resolved.candidates` lists them, and nothing past the ambiguity was
read. One that matches nothing raises `mascope_viz.errors.NotFound`, which
lists the names there are.

## The campaign store

`sync` keeps a scope's data in a local parquet cache, so a long time series
is not rebuilt from per-sample calls each time. The first sync reads each
batch with one call per series kind; a later one reads again only the
batches that changed.

```python
from mascope_viz.data import Scope, sync

report = sync(client, Scope(dataset="Spring campaign", start="2026-03-01"))
store = report.store
store.table("ion_series")  # one row per (sample, target ion), keyed ion:<target_ion_id>
store.table("rollups")  # hourly and daily median, mean, p10, p90 and n per key
status = store.status()
status.batches  # each batch: when it was synced, its ledger run, failed or not
status.mixed_runs  # whether one polarity's formulas come from different engine runs
```

The tables are those of section 2.2 of the note, in UTC:

| Table | One row per |
|---|---|
| `samples` | sample, with `t_mid_utc`, the middle of its acquisition window, and its ionization mode's ID and name |
| `files` | file acquired in the range; `in_batch` says whether a batch holds it |
| `ion_series` | (sample, target ion) with a match record, keyed `ion:<target_ion_id>`; a record without a match is NaN |
| `peak_series` | (sample, batch peak) with a consensus formula, keyed `formula:<formula>\|<mechanism>`, with the ledger run that read it |
| `species` | series key: name, formula, ion formula, mechanism, class, m/z, element counts, O/C, H/C and OSc; a blank name or formula is null (the server names a target ion without a compound name `""`) |
| `rollups` | UTC hour or day, series key and reading: median, mean, 10th and 90th percentiles and count |

A batch is fetched again when the server lists it modified since, its
sample count or its ledger's current run changed, a batch run (a rebuild,
a search, an import) started or ended on its ledger however it ended, its
ledger was edited under the same run (a batch peak curated by hand, a
sample folded again), its last fetch failed, or it holds a sample from the
last day: the batch holding today, still filling. An edit is seen by the
ledger's own modified time, which the runs listing gives; a server too old
to give it leaves such an edit unseen until the store is removed. Batches are read one at a time, `pause=`
seconds apart (half a second by default). A batch whose fetch fails is
skipped and recorded; the store keeps what an earlier sync gave for it,
`status()` marks it `failed` or `stale`, and the next sync tries it again.
A batch whose runs listing fails keeps its tables, and `status()` calls it
`unchecked` until a sync lists it again. A batch read while a batch run
was rewriting its ledger is marked `run_in_flight`, and read again once
the run ends. `status().complete` is False after a sync that was stopped.
The next sync fetches again the batches the stopped one fetched since it
last wrote `store.json`, which it does every two seconds or so; a batch
whose tables it had rewritten is fetched again as `unsaved`, whatever its
stamp says, so no rollup is left older than the tables it is made from.
A batch the scope no longer holds is removed by its tables when the stop
lost its stamp, and a batch whose `samples` file cannot be read is fetched
again.

A sync that fetches a batch lists the ionization modes once, to record each
sample's mode name beside its ID. A server that refuses the token on that
listing (one older than the token access to the modes) leaves the names
empty, and `coverage` then shows the IDs. They stay empty after the server
is upgraded, since that gives no batch a reason to be fetched again: a
batch's next fetch names its samples, and deleting the store names them
all at the next sync. A mode renamed on the server is not a reason to
fetch a batch again either: a batch keeps the name it was fetched with,
and `coverage` takes the name of the batch fetched last, whatever its
acquisition time. `mascope-viz view coverage` prints a mode's ID beside its
name when two modes share the name. A store written before the names were
kept is fetched afresh by its next sync.

An isotopologue batch peak repeats its parent's formula, so only the parent
carries the formula's series. A formula is read by the ledger run of each
batch, and runs of different engine versions or settings can read the
same peak as different formulas: `status().runs` lists the readings the
batches carry, `run_changes` where they change between batches of one
polarity (a formula is read in one polarity only; a polarity-switching
`+-` batch, as an analysis batch is by default, is followed in both; a
view follows it in the polarity of the formulas it reads from it), and
a rollup never mixes two readings in one bin.

A store lives under `$MASCOPE_VIZ_STORE`, else the user's cache directory
(`~/.cache/mascope_viz/stores` on Linux), one directory per server,
workspace and resolved scope key. It is a cache: `store.remove()` deletes it,
and the next sync rebuilds it. Run one sync at a time per store.

### A store held in memory

A server holds a batch's answers already: the samples listing and what the
two compact series routes give. `frame_store` builds the store's tables from
them with the code a sync builds them with, and the `FrameStore` it returns
is read as a campaign store is (`table`, `meta`, `status`), so a chart kind
draws the same figure from either. The figure route (`POST /api/figures`,
`docs/dev/time_scopes.md` section 4.4) draws a batch or a window this way,
reading the series in process, with no cache on disk.

- `BatchFrames` is one batch: the batch's row, its samples, its ion series,
  its batch-peak series and batch peaks, and its current ledger run, in the
  shapes the SDK's `samples.list`, `batches.ion_series`,
  `batch_peaks.series` and `batch_peaks.list` give them.
- `narrow(samples, start=, end=, instruments=, modes=, polarity=)` keeps the
  samples a scope holds. A sample is in a window when its start, its file's
  start plus its own `t0`, falls in `[start, end)`; a bound without a zone is
  UTC. A polarity-switching sample (`+-`) is of both polarities.
- It keeps no rollups, and says so in its `meta` (`"rollups": False`): the
  views bin its rows, which give the same values (`source` is then `rows`).

## Views

The views are the only place the package aggregates. Each is a pandas
function from a store's tables to a long frame, which a chart draws. A view
takes series keys as the store spells them (`ion:<target_ion_id>`,
`formula:<formula>|<mechanism>`), or `tic` for the samples' TIC.

```python
from mascope_viz.data import views

views.series(store, ["ion:...", "tic"])  # each key over time, at the auto cadence
views.series(store, keys, cadence="1h", normalise="ion:...")  # by a reagent ion
views.diurnal(store, keys, normalise=["ion:...", "ion:..."])  # by the reagent's sum
views.series(store, [("ion:...", "ion:...")])  # the reagent's total as one series
views.diurnal(store, keys, by="weekday")  # the hour-of-day cycle
views.periods(store, keys, "week")  # the distribution per week
views.coverage(store).gaps  # stretches without a sample, and the files in them
views.composition(store, "month", by="class")  # the formulas' budget by class
views.spectrum(store, (start, end), other=(start2, end2))  # a period against another
views.spectrogram(store, cadence="1h").cells  # time by m/z rows, assigned peaks
views.top(
    store, 10, "ratio", period="week"
)  # the biggest changers, seen in half the samples
views.amplitude(store, keys)  # the cv of each key's hourly medians
```

| View | One row per |
|---|---|
| `series` | bin and key: `t`, `key`, `value`, `lo`, `hi`, `n` (values) and `n_samples` |
| `diurnal` | hour of day and key, and group with `by=` (month, season, weekday): the median and quartiles, `n` (values) and `n_samples`; with `by=`, `attrs["group_days"]`, per key the calendar days of each group from the first sample of a batch that reads it to the last |
| `periods` | day, week or month and key: `n` (values), `n_samples`, mean, min, p5, p25, median, p75, p95, max |
| `coverage` | hour, polarity and mode: files, unfiled files and samples (a polarity-switching file counts under both polarities), with the mode's ID and name; also the gaps, the totals and the span from the first file or sample to the last |
| `composition` | period and formula, or class or carbon number with `by=`: median, mean, `n`, `n_samples`, share, the formula's tier, and the species' element counts, O/C, H/C and OSc |
| `spectrum` | formula, by m/z: the mean over a period, `n` and `n_samples`, and against another period the difference and ratio |
| `spectrogram` | time bin and m/z row with a value (`cells`), with the bins (`bins`: their samples and column sums) and the rows (`rows`: their keys, `n` and `n_samples`, row sums and the formula that contributes most) |
| `top` | ranked key: by median, by the ratio of the last period to the first (up or down), or new in the last period; with its values detected (`n`), the samples that could hold one (`n_samples`) and the presence it was ranked on |
| `amplitude` | key: the cv of its medians at a cadence (an hour by default), their mean and how many bins have one |

What every view does the same way:

- **The auto cadence** is peaky's rule: the median spacing of the samples,
  rounded up to whole minutes. A bin is then never narrower than the
  spacing, so slightly irregular samples do not leave a comb of empty bins.
  Over several keys it is the widest of theirs. `cadence=` also takes `raw`
  (a row per sample) or a pandas offset (`10min`, `1h`, `1D`, `W`, `MS`).
  A step of whole hours that divides a day, such as `1h` or `6h`, starts
  its bins at the same local hours every day, so a bin across a clock
  change is an hour shorter or longer. Any other step, and the auto cadence
  always, keeps every bin the same length; `10min` bins still start on the
  clock's tens of minutes. `W` weeks run Monday to Sunday, as in `periods`.
  `ME`, `QE` and `YE` are calendar months, quarters and years.
- **Gaps stay gaps.** A bin without a sample is NaN, never interpolated. A
  value below detection, or an ion record without a match, is NaN, never 0.
  At `raw`, a NaN row breaks the line where a bin would be empty.
- **Presence goes with a statistic.** A statistic is over the detected
  values only, so it reads high for a key seen in few samples. Where a view
  gives a value's `n`, it gives `n_samples` beside it: the samples of the
  batches that read the key, which could have held a value. `n` over
  `n_samples` is how often the key was detected where it could have been.
- **A formula's tier** in `composition` is the tier most of its points in
  the period carry: `assigned`, `candidate`, `below_assignability` or
  `unassigned`, as the server names them, a tie going to the less
  confident. A candidate is a plausible formula with real alternatives
  open, not an identification. A target ion and a sum have none.
- **The spectrogram's grid.** `spectrogram` sums each sample's formula
  keys into fixed m/z rows, by their batch peaks' m/z (the ion's, its
  adduct included), 1 Th wide and centred on whole numbers by default. A
  cell is the **mean** over its time bin's samples with a value, never the
  sum, which would grow with the samples in the bin and draw coverage
  instead of signal; `n` and `n_samples` go with it. A cell without a
  value is no row: blank, not zero. A bin without samples is a gap, its
  `n_samples` 0. The rows widen to a whole multiple of `mz_width` when
  more than `max_rows` (2000) would span the m/z range, and its attrs say
  so (`widened`). The store holds assigned peaks only, so this is the
  assigned signal. The cadence is a pandas offset, an hour by default:
  a row per sample is the `[big]` extra's raster.
- **A sample's value of a key** is the sum of its values: two batch peaks
  can carry one formula, and the SDK notebooks sum per sample the same way.
- **Normalisation** is `none` by default, `tic`, a series key such as a
  reagent ion, or a list of series keys, divided by their sum. Each value
  is divided by its own sample's normaliser before any binning; a sample
  whose normaliser is missing or 0 is NaN.
- **Normalise by the sum when the reagent is spread over clusters.** In
  iodide and bromide chemistry the reagent is the bare ion and its water
  cluster; in nitrate chemistry the monomer, dimer and trimer. Their
  shares move with humidity and temperature while their total does not,
  so dividing by one of them leaves that one's share in every species: a
  diurnal cycle that is the instrument's, not the air's. Name every ion
  the reagent is spread over: `normalise=["ion:<bare>", "ion:<cluster>"]`.
  A sample's sum is that of the ions with a value in it, so where one is
  below detection the others divide; `attrs["normalise_complete"]` is the
  share of the samples in which every ion had a value, and
  `attrs["normalise_present"]` the share of the window's samples in which
  the sum had any value: 0 when the normaliser has no value in the window,
  so nothing is divided and nothing is drawn. A list of one key
  is that key. A key twice, a key the store does not hold, or ions read in
  two polarities are refused: a normalisation never spans chemistries.
- **A sum is a series too.** A tuple among the keys, such as
  `[("ion:<bare>", "ion:<cluster>")]`, is the per-sample sum of its keys,
  by the same rule, keyed by them joined with `+` and named by their names
  joined with ` + `. The reagent's total is then drawn and binned like any
  other key. A sum has no m/z, so `spectrum` does not take one. In a
  sum's name and a normaliser's, a key without a name, such as a target
  ion the server names `""`, is called by its formula, else the key
  itself; the store keeps a blank name as none.
- **Time** is UTC in the store. A view shows it in the instrument's
  acquisition zone, or the zone the scope named; `tz=` names another, and
  `tz="instrument"` asks for the instrument's. Bins, hours of day, days,
  weeks (Monday to Sunday) and months are that zone's, clock changes
  included. `start=` and `end=` keep the samples in a window. A chart
  draws each time at its instant and writes its ticks and hovers in that
  zone (**Time** under the Figure spec, below).
- **Every frame says what it is** in its `attrs`: `view`, `tz`, `cadence`,
  `normalise` and `normalise_name` (a list of keys and their names joined
  with ` + ` for a sum), `normalise_members` (the keys divided by: none for
  `none` and `tic`), `normalise_complete`, `normalise_present` (the share
  of the window's samples in which the divisor has a value: 0 when it has
  none there, None for `none` or a window without a sample; `spectrum`
  gives it for each of its two windows as well, as
  `period_normalise_present` and `other_normalise_present`), `keys`, the
  window, the
  store's `provenance`, and `mixed_runs` and `run_changes`: whether the
  window's formulas, the keys', a sum's or the ones normalised by, come
  from more than one engine run, and where the run changes. They are over the batches whose
  samples the view draws, in the polarity the formulas are read in: a
  change between the other polarity's batches is not flagged. A view
  follows a `+-` batch in the polarity of the formulas it reads from it,
  the one its mechanism ends in (`[M+I]-`, or before a radical mark, as
  in `[M]-.`), and in both for a mechanism that names no charge.
  `series`, `diurnal`, `periods`, `composition` and `top` add
  `polarities`: those of the window's samples, `+` before `-`.
  A chart prints them; a run change is flagged, never joined silently. A
  `spectrum` against another period flags a change between the two, at
  the batch where the run changed. `run_changes` holds one entry per
  polarity, so a `+-` batch's change is two; `mascope-viz view` prints
  them as one line that names both polarities, and counts lines.
- **Long series come from the rollups.** `series` at `cadence="1h"`, in
  UTC or a zone a whole number of hours from it, or at `1D` in UTC, bins
  from the store's hourly and daily rollups rather than every sample's
  values, and gives the same frame. It bins the rows instead, as fast as
  before, where the rollups would give another answer: with a
  normalisation or a sum among the keys, a `stat` other than median or mean, a `band` other than
  (10, 90) or None, a window whose first or last bin reaches outside it,
  a formula two batch peaks of one batch carry (`n_shared_keys`), two
  engine readings of a formula in one bin, or rollup days the last sync
  left pending. The TIC is binned from the samples. `attrs["source"]`
  says which drew the frame: `rollups` or `rows`.

## Charts: the Figure spec and its renderers

A chart is a `Figure`: what every renderer draws, and the numbers behind it.
Its panels draw columns of one frame, each panel with one of eight
primitives. The renderers draw the spec, never the code that made it, so a
figure reads the same as a PNG in a report and as an interactive plot in an
HTML dashboard.

```python
import pandas as pd
from mascope_viz.charts import Context, Figure, Panel
from mascope_viz.data import views
from mascope_viz import render

frame = views.series(store, ["ion:...", "tic"], cadence="1h")
# What a legend calls each series: its species' name, else its key
species = store.table("species").dropna(subset=["name"])
names = dict(zip(species["series_key"], species["name"]), tic="TIC")
frame["name"] = [names.get(key, key) for key in frame["key"]]
fig = Figure(
    "species_series",
    "Species over time",
    context=Context.from_attrs(frame.attrs),  # the subtitle is written from it
    panels=[
        Panel(
            "series",
            axes={"x": {"label": f"Time ({frame.attrs['tz']})"}, "y": {"scale": "log"}},
            encodings={
                "x": "t",
                "y": "value",
                "group": "key",  # a series' identity: its colour, its legend entry
                "name": "name",  # what its legend entry and hover text say
                "lo": "lo",
                "hi": "hi",
            },
            options={
                "spans": [
                    {
                        "start": "2026-07-01 06:00",
                        "end": "2026-07-01 10:00",
                        "label": "Episode 1",
                        "kind": "event",
                    }
                ]
            },
        )
    ],
    summary={"bins": len(frame)},
    data=frame,
)
render.save(fig, "species.png")  # matplotlib
render.save(fig, "species.html", theme="dark")  # plotly, one self-contained file
render.matplotlib(fig)  # a matplotlib.figure.Figure
render.plotly(fig)  # a plotly.graph_objects.Figure
```

| Primitive | Draws | Encodings (needed; optional) | Options |
|---|---|---|---|
| `series` | lines over time or a number, a band, gaps as gaps | `x`, `y` (one column or a list); `group`, `name`, `lo`, `hi` | `mode`, `markers`, `colours`, `names`, `spans`, `rules` |
| `strip` | categorical rows by time, a cell where a row has a value | `x` (time), `y`; `value`, `mark` | `width`, `mark_label`, `spans`, `rules` |
| `heatmap` | an x by y grid of cells coloured by value | `x`, `y`, `value`; `gap` | `mode`, `palette`, `centre`, `gap_label`, `rules` |
| `scatter` | points, area by size, colour by column, the top N labelled | `x`, `y`; `size`, `colour`, `name`, `label`, `hollow` | `top_n`, `palette`, `colours`, `hollow_label` |
| `sticks` | a spectrum: lines from zero, signed, the top N labelled | `x`, `y`; `group`, `name`, `label`, `mark`, `hover` | `top_n`, `colours`, `by_sign`, `mark_label` |
| `bars` | bars per category, side by side or stacked, an interval | `x`, `y`; `group`, `name`, `lo`, `hi` | `stack`, `colours` |
| `box` | a box per category from its quartiles | `x`, `q1`, `median`, `q3`, `lo`, `hi`; `group`, `name`, `mean`, `hollow` | `colours`, `hollow_label` |
| `table` | rows of the frame, formatted | `columns` (a list); `mark` | `headers`, `formats`, `max_rows`, `mark_label` |

`mascope_viz.charts.PRIMITIVES` holds the same, with the column types each
encoding takes and each option's default. What every figure shares:

- **The context** is what the view behind a figure says of its values,
  as fields of `Figure.context`: `cadence`, `stat`, `band`, `tz`,
  `start`, `end`, `normalise` (`none`, `tic`, a key, or a list of keys
  whose sum divides), `normalise_name`, `normalise_members`,
  `normalise_complete`, `mixed_runs` and `run_changes`.
  `Context.from_attrs(frame.attrs)` takes them from a view frame. Whatever
  reads a figure later reads these fields, never the subtitle's text.
- **The subtitle** is written from the context when a figure is given
  none: the cadence with its statistic and band, the normalisation by
  name, the window and the time zone (`1h medians, p10-p90 band;
  normalised to I- + IH2O-; from 2026-07-01 00:00 to 2026-07-03 00:00;
  times in Europe/Helsinki`). `subtitle(context)` writes the same. Both
  renderers wrap it, matplotlib beside its legend, and neither cuts it
  off. A time axis' label names the zone too.
- **Display names.** A `group` column is a series' identity: its colour
  and its one legend entry. A `name` column gives what its legend entry
  and hover text say, so a key such as `ion:12+ion:14` is never shown for
  a name; `names` does the same for the lines of a list of `y`.
- **Gaps stay gaps.** A NaN breaks a line on both renderers, a value alone
  between two gaps is drawn as a point, and a value that is not positive
  is a gap on a log axis. A heatmap cell whose `gap` is true (no samples)
  is drawn in the gap style, a grey tint held apart from both ramps; a
  cell with samples and no value is blank.
- **A heatmap's cells meet halfway** between two values, in log space on
  a log axis, where a row or column at a value that is not positive is
  not drawn. A lone cell is one unit wide, a day on a time axis and as
  wide as its value on a log axis. Both renderers place the cells alike.
  plotly's hover says a cell's value to four significant digits, also on
  a log colour scale, where the cell's colour is set by the value's log.
- **A group keeps its colour** in every panel of a figure, and appears
  once in its legend. Groups take the categorical palette in the order
  they first appear; `colours` names a group's colour by token instead,
  the diverging ramp's ends (`diverging.low`, `diverging.high`) among
  them. A categorical column's values are drawn in the order of its
  categories, any other column's in the order they first appear.
- **Marks.** `mark` flags a strip's cells, a stick at its tip (such as a
  peak seen in one period only) and a table's rows (shaded, and a note
  says what the shading means), each named by `mark_label`. `hollow`
  draws a scatter's points as rings and a box without its fill (too few
  samples), named by `hollow_label`. `by_sign` colours a stick above zero
  in the diverging ramp's high end and one below in its low end.
- **Sizes.** A scatter point's area is in proportion to its `size`, the
  largest at the theme's largest marker; a value too small to see is drawn
  at the smallest. The larger points are drawn behind the smaller and the
  points are translucent, and a size legend titled by the `size` axis'
  label gives two or three round values.
- **Intervals.** A bar's interval runs from `lo` to `hi` whether or not it
  holds the bar's top, the same on both renderers.
- **`spans`** shade stretches of a time panel (`kind` `event` or `gap`),
  and **`rules`** mark a moment, such as a change of engine run, each with
  a label. A time without a zone is in the x column's zone. A heatmap
  takes rules too, drawn over its cells, when its x is a time or a number.
  A label that would run into the one before it on its line goes a line
  down, up to three lines; past that it goes under the line whose last
  label ends first. Which line is decided once from an estimate of the
  labels' widths and the panel's, so both renderers put a label on the
  same line. The estimate places each mark as its axis draws it: on a log
  x axis by the logarithm of its x, and a mark at 0 or below, which a log
  axis cannot draw, keeps the first line and its left side. A label that would run past the panel's right edge is set
  on the other side of its mark, ending there, unless it is wider than
  the whole panel.
- **`hover`** on sticks is what plotly's hover text says of a stick and of
  its label, such as how often a peak was seen; matplotlib draws no hover.
- **Crowded labels.** `top_n` labels a scatter's or a sticks panel's
  largest marks, each just above its mark. They are placed largest mark
  first. A label that would print over one already placed moves a line
  further from its mark, up to two lines: up, or down for a stick under
  the axis. If it still would, it is dropped, so the weaker mark gives
  way. A dropped name is still in the figure's data, and on plotly in its
  mark's hover text: a scatter point's always, a stick's where the panel
  has a `hover` encoding. A panel where a label moved grows its y range to
  leave room for two more lines beyond its outermost labelled mark, unless
  its `y` axis sets a range. Which line a label takes is decided once from
  the same estimate of widths as the span labels, so both renderers draw
  the same labels on the same lines. A panel whose labels do not collide
  draws as before.
- **Axes.** Each plotted panel has its own scale, range and label on each
  axis. A bars or box panel's x and a strip's rows are categories whatever
  their column holds, as are a text or a boolean column; they take neither
  a range nor a log scale. The y of a list of `y` and a box's y draw
  numbers. `mascope_viz.charts.spec.axis_kind` says which, for the spec's
  check and the renderers alike. Category labels that would overlap
  slant, and where even slanted they would, every so many are kept, as
  plotly turns and thins its own; matplotlib measures them on the laid-out
  figure.
- **`share_x`** joins the x axis of every plotted panel, zoom included,
  on both renderers. They must all draw times or all numbers.
- **`where`** keeps the rows of the figure's frame a panel draws, so small
  multiples share one frame: `Panel(..., where={"key": "ion:..."})`.
- **`mode="raster"`** on `series` and `heatmap` is reserved for the
  datashader path of the `[big]` extra, which does not exist yet: the
  panel is drawn as marks, and a note under the figure says so.
- **A narrow table.** On matplotlib a table is as wide as its panel. Its
  columns share the width in proportion to their widest text, and a
  header or a cell wider than its column is cut and ends in an ellipsis.
  A number is never cut: numeric columns take the width their numbers
  need first, and where the numbers alone do not fit, a number wider than
  its cell shows as `#`. The figure's document keeps every cell whole,
  and plotly's table clips its cells itself.
- **Notes** print under the figure, with a line for a table that shows
  only its first `max_rows` rows.
- **Names are data.** A sample or a species name in a title, a legend or a
  table is drawn as written: plotly gets it HTML-escaped and matplotlib
  with its `$` escaped, so neither reads it as markup or mathtext.

**The spec is a document.** `fig.to_json()` writes a JSON document of
version `figure_spec_version` (1): the panels, each with its primitive,
axes, encodings and options; the context; the summary, as plain JSON
(NaN as null, a time as ISO 8601 with its offset, a NumPy `datetime64`,
which names no zone, in UTC); the notes; and the
frame column by column, each column with its type (`time` with its zone,
`number`, `integer`, `boolean`, `text` or `category` with its categories in
order). `Figure.from_json()` reads it back to an equal figure (two figures
are equal when their documents are), which renders the same, and refuses a
document of a later version or with a field it does not know: a primitive
has no escape hatch to one renderer's settings. A panel
names colours, palettes and span kinds by token, and the theme gives them
values, so the web app can draw the same document with its own tokens.

**Time.** Both renderers place a time at its instant, on an axis where an
hour is always as long, and write its ticks and hovers in the column's
zone, which the axis label names. plotly.js has no zones: it is given each
instant as its UTC time, and the ticks as a list. So a clock change never
bends the axis:

- when clocks go back, the repeated hour's label appears twice, an hour
  apart, and a hover inside it gives the UTC offset too
  (`2026-10-25 03:00 (UTC+02:00)`);
- when clocks go forward, the skipped hour has no label, and the line has
  no hole;
- strip cells, heatmap columns, bars, spans and rules keep their widths.

The tick rule (`render.common.time_ticks(low, high, zone, length)`), for
an axis `length` CSS pixels long:

1. At most `max(3, length // 110)` ticks, at the finest step that keeps to
   that over the range: 1, 2, 5, 10, 15 or 30 seconds or minutes; 1, 2, 3,
   4, 6 or 12 hours; 1, 2, 7 or 14 days; 1, 2, 3 or 6 months; 1, 2, 5, 10,
   20, 50 or more years. A month counts as 365.25 / 12 days.
2. A tick at every round time of that step on the zone's wall clock that
   falls in the range: a multiple of the step from midnight under a day;
   the days of the month 1, 1 + n, 1 + 2n and so on whose next step still
   starts in a 31-day month (1, 8, 15 and 22 for a week); the 1st of
   every n-th month from January; New Year of a year divisible by n.
3. A tick stands at each instant its wall-clock time names: twice where
   clocks go back, never where they go forward.
4. Its label is that wall-clock time, read as matplotlib's concise
   formatter reads one: `2026` for a year; `Jul` for a month, its year in
   January; `02` for a day, its month on the 1st; `14:00` for hours and
   minutes and `14:00:30` for seconds, the date (`Jul-02`) at midnight.
   Month names are English whatever the locale.
5. An axis a reader can zoom also names the days its range shows, in the
   zone (`render.common.time_context(low, high, zone)`): `Oct 25, 2026`
   for a range inside one day, else the span of days, `Oct 24 - 25, 2026`,
   `Oct 31 - Nov 1, 2026` or `Dec 31, 2026 - Jan 1, 2027`. plotly writes
   it as a second line under the first tick, where its own date axis
   wrote the date, so a reader who zooms into a few hours of a long
   campaign still sees which day they are on. matplotlib leaves it out: a
   static figure always shows its full range, and its subtitle names the
   period.

`libraries/viz/tests/fixtures/time_ticks.json` holds tick cases (a zone, a
range, a length, the ticks expected and the days named, both kinds of
clock change among them) that every renderer of a Figure spec follows. matplotlib ticks by the
same rule over the range it shows. A saved HTML figure ticks again by it
when the reader zooms, pans or drags a range slider, with the same rule in
the page (`render/time_ticks.js`), and so does the digest's dashboard. A
figure returned by `render.plotly(fig)` and shown without that page keeps
the ticks of its full range: plotly.js keeps a list of ticks as it is. Its
layout's `meta` names its time axes and their zones
(`{"mascope_time_axes": {"xaxis": "Europe/Helsinki"}}`), for a page that
would tick them again, and the instants each axis' marks reach, in
milliseconds since 1970 UTC (`{"mascope_time_reach": {"xaxis": [low,
high]}}`): plotly pads an axis' range beyond its marks, and the days the
page names under the first tick are those of the marks and the ticks in
view.

**The theme** (`mascope_viz.render.theme`) has a light and a dark variant
of the web app's look: its grounds, IBM Plex Sans (DejaVu Sans where it is
not installed), and its five-series palette first, then five more hues.
The sequential ramp is magma, light to dark on the light ground and dark to
light on the dark one; the diverging ramp runs from blue through grey to
the accent. `theme.check("light")` is the contrast check both themes pass:
every categorical colour at 3:1 or more on every ground (WCAG 2.2, 1.4.11),
any two of them apart, the ramps ordered and apart from the ground, and a
heatmap's gap cell apart from its ground and from every colour along both
ramps. The gap cell's tint is heavier in the light theme: there a light
tint would match the diverging ramp's grey centre.
`theme.get("dark").tokens()` lists every token's colour.

**Saving.** `render.save(fig, path, theme=..., plotlyjs="inline")` writes
by the extension: `.png`, `.svg` and `.pdf` with matplotlib, `.html` with
plotly (`plotlyjs="cdn"` for a small file that loads plotly.js from its
CDN), `.json` the document. A PNG and an HTML file are the same bytes on
every run; an SVG and a PDF are once `SOURCE_DATE_EPOCH` pins the date
they record.

**The chart kinds** register in `mascope_viz.charts.registry`: a
`ChartKind` says what it answers, its tier, the series it draws, its
parameters (`Param`: name, type, default, choices, help) and its summary's
fields, and holds the function that builds its figures. `register` adds a
kind, `get` finds one by id, and `all` lists them, for the command line's
`list` and `describe`. Importing `mascope_viz.charts` registers the kinds
below.

**The import boundary.** `mascope_viz.data` and `mascope_viz.charts`
import pandas, NumPy and pyarrow, never matplotlib or plotly, so a server
can build and send specs without the renderers (the note's section 2.8).
The renderers are the package's `render` extra: drawing a figure, a digest
or the command line's charts needs `pip install "mascope_viz[render]"`, and
drawing without them says so. The Mascope backend installs the package
without it. `mascope_viz.render` imports each renderer only when it draws,
so it imports without them, its theme included.

## The chart kinds

A chart kind is a function `(store, **params) -> Figure`. Each draws a view's
frame, says on its face what the values are, and puts in its summary the
numbers a caption may cite.

```python
from mascope_viz import render
from mascope_viz.charts import registry

registry.ids()  # coverage, instrument_signal, scope_summary, top_species, ...
fig = registry.get("instrument_signal").build(store, reagents=["ion:..."])
fig.summary["traces"]  # each trace's median, drift and largest step
fig = registry.get("van_krevelen").build(store, colour="class")
fig.summary["by_class"]  # {'CHO': 11, 'CHON': 20, ...}
render.save(fig, "van_krevelen.html")
```

| Id | Question | Draws |
|---|---|---|
| `coverage` | When was the instrument acquiring, and is every file in a batch? | a strip, one row per polarity and mode, coloured by samples per hour; files in no batch on a row of their own, marked; gaps shaded |
| `instrument_signal` | Was the ion source stable? | the TIC and the reagent ions named, hourly medians with a p10-p90 band on a log axis; with two or more, their sum and each one's share of it |
| `scope_summary` | What is this digest about? | a table for a digest's cover; a run change is a marked row |
| `top_species` | What was brightest, what changed most, what is new? | three tables: by median, by the last period over the first, and new in the last period |
| `spectrogram` | What does the whole campaign look like in one picture? | heatmap: time by m/z, the `spectrogram` view's cells on a log colour scale |
| `period_spectrum` | What was there in this period, and what differs from that one? | sticks: the period's mean spectrum; with another period, the two mirrored and their difference |
| `van_krevelen` | What chemistry is this? | scatter: H/C by O/C of the formulas, area by median signal |

What every chart kind does the same way:

- **A signal, never a concentration.** No calibration factor is applied,
  so an axis says what the server's values are: peak area on a TOF, peak
  height on an Orbitrap. A normalised value is labelled
  `signal / <normaliser>`. The TIC is the mean intensity per scan.
- **`normalise`** is `none` by default, `tic`, a series key, or a list of
  keys whose per-sample sum divides. The subtitle names it, and a note says
  in what share of the samples the sum was partial, or a single key had no
  value, which leaves those samples without one.
- **A run change is drawn**, never joined: a line in the notes, the
  summary's `run_changes`, and a rule on a time axis at each change. A
  formula is read in one polarity, so on a species chart the rule goes
  only on the panels of formulas of the change's polarity, or divided by
  one, and the note names the species the change moves.
- **Both polarities are said.** When the window's samples are of both
  polarities, `instrument_signal` and `top_species` say in a note that
  they pool two chemistries, and their summary's `polarities` lists both.
  A store scoped to one polarity reads either alone.
- **A species is named** by its name, else its formula (a target ion
  without a compound name), else its key.
- **Below detection is missing.** A statistic is over the detected values
  only, so the summaries give each species' presence: its values detected
  over the samples that could have held one.
- **Nothing to draw is said.** A spectrogram, a period spectrum or a Van
  Krevelen with no assigned peak to draw leads its notes with why. Either
  the store holds none, because no batch has a ledger (no assignment pass
  has run, as on the stock demo stack) or its runs left none; or the
  normaliser has no value in the window, so nothing is divided ("I- has
  no value in ...: nothing is divided, so nothing is drawn"); or the
  window holds none, named. The period spectrum names the one period of
  two that holds none, or that its normaliser is missing from. A window
  open at one end is named "from <time>" or "until <time>".
- **A normaliser missing from the window is said.** Every chart that
  normalises notes a normaliser with no value in its window, by name, and
  its summary gives `normalise_present` beside `normalise_complete`: 0
  then, 1 for a normaliser in every sample. An `instrument_signal` of two
  or more reagent ions still draws their shares, which divide by the
  ions' own sum, and its note says so. A species chart that has nothing
  to draw for that reason says so when it refuses, rather than that the
  species have no value. A normaliser missing from part of the window
  divides the rest, as the partial-sum note says.
- **Summaries are JSON**: times as ISO 8601 with the display zone's offset,
  NaN as null, a species as `{key, name, formula}` (a species chart's adds
  its `mechanism` and `polarity`). Every summary has
  `normalise`, `normalise_name`, `cadence`, `tz`, `start`, `end`,
  `mixed_runs` and `run_changes`; `registry.get(id).summary` lists the rest.

**`coverage`** takes `cadence` (a cell, `1h`; a fixed duration, so `7D`
rather than the calendar week `W`), `min_gap` (the shortest gap shaded,
`1h`), `tz`, `start` and `end`. Its summary has the span from the
first file or sample to the last, the hours in it, missing and acquired,
the coverage fraction, each gap with its files and unfiled files, the
totals, and each row's counts. A row is a polarity and a mode's name; the
mode's ID is beside the name when two modes share it.

**`instrument_signal`** takes `reagents` (series keys; none by default, and
then the TIC alone is drawn: a reagent is never guessed from a name),
`normalise`, `cadence` (`1h`), `step_window` (`24h`), `tz`, `start` and
`end`. Its summary gives each trace's `median` (of its bins), `drift` (the
last full local day's median over the first's; a day runs midnight to
midnight on the wall clock, 23 or 25 hours across a clock change) and largest `step`. A step
at a time is the ratio of the median of the bins in the window after it to
that of the bins one window earlier, over the pairs of bins that both hold
a value, and only where more than half the window's bins pair up. A bin
pairs with the bin nearest one window before it, within half a bin, so
bins that do not divide the window still pair. So each
side holds the same hours of the day, a day-long window cancels a diurnal
cycle even beside a gap, and a stretch without samples makes no step. A
median ratio stays near its largest for most of a window either side of a
step; the step's time is where the ratio of the same pairs' means is
furthest from 1. With two or more reagent ions, the sum is a further trace
and a third panel draws each ion's share of it, binned from each sample's
share: a share that cycles is the reagent's, not the air's.

**`scope_summary`** takes `reagents`, `normalise`, `cadence` (`auto`),
`generated_at` (now when not given; a digest that must be the same bytes
every run pins it) and `tz`. It lists the datasets, batches, samples,
files, span, zone, instrument, intensity variable, chemistry, reagent ions,
collections, engine runs and each run change, the normalisation and its
members by name, the cadence, the median sample spacing, the coverage, the
rule that below detection is missing, the package versions, the server's
Mascope and engine versions, and when the store was synced and the table
made. A sync records the datasets' and collections' names in the store; a
store synced before that shows their IDs until its next sync.

**`top_species`** takes `n` (10), `period` (`week`), `keys` (every key by
default), `normalise`, `min_present` (0.5), `tz`, `start` and `end`. The
first and last periods are the calendar periods of the window's first and
last samples, and the subtitle names them: the ratio compares those two
alone. A key is ranked only when present in at least `min_present` of the
samples compared, since a ratio of a handful of detections is noise. A
target ion and an assigned formula of the same formula and mechanism are
one species, listed once, as the ion. When the engine run changes in the
last period, a formula new in it may be an earlier peak read as another
formula, and its row is marked.

**`spectrogram`** takes `mz_width` (1), `cadence` (`1h`), `normalise`,
`tz`, `start`, `end`, `top_n` (10) and `max_rows` (2000). It draws the
assigned signal only, and says so in its title and subtitle. A cell sits at its time bin's middle; a bin without
samples is drawn in the gap style across every row, and a cell with
samples and nothing detected stays blank. The colour runs on a log scale
between the 1st and 99th percentiles of the cells with a value, both in
the summary (`colour_low`, `colour_high`). The summary lists the rows with
the largest total, each with the formula that contributes most to it
(`top_rows`), and the bins with the largest column sums (`top_columns`),
a column sum being the sum of a bin's cells. It draws marks; the `raster`
mode is the `[big]` extra's.

**`period_spectrum`** takes `start`, `end`, `other_start`, `other_end`,
`top_n` (10), `normalise` and `tz`. It puts each stick at its ion's m/z,
labelled with the neutral formula; the ion formula is in the frame. A stick is the mean of
the values detected in its period, so a peak seen in few samples draws at
its detected mean: its presence is in the frame and the hover, and a
labelled peak seen in under half of the samples is marked. With
`other_start` or `other_end`, a second period is compared: one panel
mirrors the two spectra, the period up and the other down, the tallest of
each labelled; the other draws their difference, signed on the diverging
ramp, the largest either way labelled. A peak absent from one period
counts 0 there and is marked as only in the other. The summary lists the
tallest of each period (`top`, `other_top`) and the increases and
decreases apart, with their ratios. A difference of raw values between
periods more than a day apart carries the instrument's sensitivity drift,
and a note says so. The periods are contiguous windows: an episode
against its background, a night against a day.

**`van_krevelen`** takes `colour` (`n_c`, `class` or `amplitude`), `tiers`
(`assigned`), `normalise`, `tz`, `start`, `end` and `top_n` (10). It places
each formula at the O/C and H/C of its neutral formula: the reagent adduct is not counted. A formula without carbon has
no place on it, and is left out and counted. Only the `assigned` tier is
drawn by default, since a candidate is not an identification; with
`tiers=["assigned", "candidate"]` the candidates are drawn hollow, as is
any other tier asked for, the legend naming the tiers it draws hollow, and
the summary counts every tier apart (`by_tier`). A marker's area is in
proportion to the median signal, with a size legend; signal is not
abundance, since the sensitivity differs from compound to compound. The
classes are the store's: CHO, CHON, CHOS, CHONS, the rest as `other`. By
`amplitude`, the colour is the cv of each formula's hourly medians, which
under raw values includes the instrument's drift. The summary counts the
points per class (`by_class`) and the formulas that share a point (such
as C5H8O4 and C10H16O8), and gives two means weighted by the median signal
`w`: `oc_weighted`, the sum of `w * O/C` over the sum of `w` (and
`hc_weighted`), and `oc_bulk`, the sum of `w * n_O` over the sum of
`w * n_C` (and `hc_bulk`). They differ, and both are in use.

The Van Krevelen diagram is van Krevelen's (1950, *Fuel* 29, 269-284).

### The species charts

`species_series`, `diurnal` and `period_boxes` draw the species their
`species` parameter names:

```python
fig = registry.get("species_series").build(store, species="top:5", cadence="1h")
fig.summary["species"]  # per species: median, max and its time, presence
render.save(fig, "species.html")
```

| Chart | Question | Drawn as |
|---|---|---|
| `species_series` | How did these species behave over the period? | a `series` panel per species (at most 24) on a shared time axis, or overlaid (at most 8); a median line with its p10-p90 band where a bin holds several samples; log y by default; event spans |
| `diurnal` | What is the daily cycle? | a `series` panel per species over the hour of day: the median with the interquartile band; with `by` (month, season, weekday), a line per group in each panel |
| `period_boxes` | How did the distribution shift week to week, month to month? | a `box` per day, week (Monday to Sunday) or month per species: p25 to p75 with the median, whiskers p5 to p95, no outlier marks |

**The `species` parameter** is the same for the three. It takes a list,
such as a recipe's named list, of these, tried in this order:

- an exact series key (`ion:...`, `formula:...|...`) or `tic`;
- a species' name, its neutral formula or its ion formula, matched
  literally, case included;
- `top:N`, the N species with the highest median over the chart's own
  window, under its own normalisation. It leaves out every species that
  reads one of the normaliser's ions, which the normaliser would divide to
  one or to a part of one: the normaliser's own keys, a target ion that
  holds a formula it names, and any species of the same ion formula as
  one of them. It ranks those present in at least half the samples that
  could hold them, as `views.top` does by default, and when none is, it
  says so.

A formula held both by a target ion and by the engine under the same
mechanism is the target ion's `ion:` key: that identity survives a change
of engine run, where a formula's key does not. A formula under several
mechanisms is a series per mechanism, its legend naming the mechanism. A
species the store does not hold raises `UnknownSpecies`, which lists the
nearest names. The resolved list is in the summary, `species`, and the
parameter as given in `requested`, so a rerun can pin the list.

Two target ions of different neutrals can read one ion, and their series
are then one peak's values: C10H16O2 [M+NH4]+ and C10H19NO2 [M+H]+ are both
C10H20NO2+. `top:N` draws such an ion once, as the species ranked first of
those that read it, a target ion before a formula on a tie, and gives the
place the others would take to the next ion. A note names those it left
out, and so does the summary's `same_ion`: each ion drawn once, its
`ion_formula` and the species `left_out`. A species named outright is drawn
as asked.

Besides what every chart kind does the same way (above), the three:

- **Say on their face** the cadence, the statistic and the band, the
  window and the zone, from the view's frame.
- **Draw a run change on the panels it moves**: a `species_series` panel
  whose values the run moves (a formula's, or any divided by a formula)
  has a rule at each change of its formulas' polarity, or of the
  normaliser's. A change that carries no polarity is drawn on every such
  panel.
- **Say when their species are of both polarities.** A species is read in
  the polarity its mechanism's charge names (`[M+I]-`), else its ion
  formula's. Each species in the summary gives its `mechanism` (the
  adduct, the facet the app's renderer lays a compound's series out by)
  and its `polarity`, and when
  the species drawn are of both, a note names each polarity's: a positive
  and a negative ion are two chemistries' readings, not one scale. The
  window's samples can be of both while the species drawn are not.
- **Name the species seldom detected.** Each species' `presence` is in
  the summary, and a note names those detected in under 90 % of the
  samples that could have held a value. The summary also gives a sum's
  `normalise_members`, `normalise_complete` and `normalise_present`.
- **Raise `InvalidChart`** for a parameter a chart cannot draw, or a window
  without a value of any of its species, with a message that says what to
  change. That includes what the views refuse (`normalise`, `tz`, `start`,
  `end`) and what the spec does (an event's times).

`species_series` bins at `cadence` `auto` (the samples' spacing), `10min`,
`1h`, `1d`, or every sample at `raw`. When the bins times the series pass
its `budget` (50,000 marks a figure), it bins at the next of `10min`, `1h`
and `1d`, and its subtitle says so; it never drops points. Its summary per
species: the `median` and `max` of the plotted bins, `max_time`, the start
of the maximum's bin, and `fraction_present`, the bins with a value over
the bins with samples, so an acquisition gap does not count against it.

`diurnal` takes its hours from the display zone's clock, clock changes
included; it knows no site's coordinates, so nothing in it is solar time.
Hour `h` holds the samples from `h:00` to `h:59` and is drawn at `h + 0.5`.
Its y is linear by default, where an amplitude reads. Its summary per
species: `hour_max`, `hour_min`, `amplitude` (the largest hourly median
over the smallest), `day_night_ratio` (the median of the hourly medians
over `day_hours`, 10:00 to 16:00 by default, over that over `night_hours`,
22:00 to 04:00), `min_n`, the fewest values of any hour, and
`sparse_hours`; with `by`, the same per group. An hour sampled on few days
is no cycle, so an hour is sparse when it holds under half the samples of
the typical hour, the median over the hours sampled at all, or none at
all, and a note names the sparse hours of the lines drawn: a species no
batch of the window reads is sparse in every hour. With `by`, a group is
judged per calendar day of it from the first sample of a batch that reads
the species to the last, and at least per day of a whole one (a month, a
season, the week's five weekdays or its two weekend days), against the
typical hour of the species' group with the most samples per day. So a
month the window holds twice is judged as one it holds once, and a month
it holds three hours of is sparse in every hour. Each species is judged on
its own samples: what is drawn beside it changes the judgement of no group
it holds samples in, but it can add groups it holds none of, which are
sparse. The diurnal view gives those days per key as `group_days` in its
frame's `attrs`. Samples count, not values: a species below detection in
its trough is sampled there, and reads high (the note on seldom detected
species). The diurnal view follows openair's
`timeVariation` (Carslaw and Ropkins 2012).

`period_boxes` draws a period with under half the samples of the
species' fullest one, such as the window's first and last, or with none
of it, hollow, and lists it in the summary's `thin_periods`, so a species
no batch of the window reads is thin in every period. Each species is
judged on its own samples: what is drawn beside it changes the judgement
of no period it holds samples in, but it can widen the window by periods
it holds none of, which are thin. The summary gives every period's
median, `n` and `n_samples`, and the period of the highest median among
those not thin.

## Digests

A digest is a scope's charts drawn into one directory, the bundle: a
cover, then sections in reading order, each a chart kind with its
parameters and a caption. A recipe is a named digest with parameters. Four
ship, in `mascope_viz.digest.recipes` (`RECIPES`, plain data):

| Recipe | Sections | Parameters |
|---|---|---|
| `campaign` | `scope_summary` (the cover), `coverage`, `instrument_signal`, `species_series`, `diurnal`, `period_boxes`, `spectrogram`, `period_spectrum`, `van_krevelen`, `top_species`: every tier-1 chart | `species` (`top:5`), `cadence` (`auto`), `normalise`, `reagents`, `period` (`week`), `spectrum_start`, `spectrum_end`, `other_start`, `other_end` |
| `weekly` | `scope_summary`, then over this week and the week before: `coverage`, `instrument_signal`, `species_series` (this week shaded) and `changers` (`top_species` by week) | `week`, `species`, `normalise`, `reagents`, `n` (10) |
| `qa` | `coverage`, `instrument_signal`, `assignment_health`, `mass_accuracy` | `reagents`, `cadence` (`1h`) |
| `composition` | `period_spectrum` (a difference with `other_start` or `other_end`), `van_krevelen`, `mass_defect`, `oxidation_state`, `class_series` | `spectrum_start`, `spectrum_end`, `other_start`, `other_end`, `normalise`, `top_n` (10) |

`weekly`'s week runs Monday to Monday in the scope's zone: the one that
holds `week`, a time, or the store's last sample when it is not given. The
sections of `qa` and `composition` whose chart kinds are of tier 2 are
recorded as unavailable until those kinds land.

```python
from mascope_viz import digest
from mascope_viz.data import Scope, sync

scope = Scope(dataset="Spring campaign", start="2026-03-01")
store = sync(client, scope).store
made = digest.digest("weekly", scope, store, {"species": "top:8"})
bundle = digest.build(made, store, "digests")
bundle.path, bundle.failed
```

`build(digest, store, out_dir)` draws every section once and writes a new
directory under `out_dir`, never one there already (a second build in the
same second gets `-2`):

```
<scope-slug>_<recipe>_<YYYY-MM-DDTHHMMSSZ>/
  figures/<id>.png|svg|html   every chart drawn, as PNG and SVG and interactive
  figures/<id>.json           every chart's Figure document, which the report is
                              drawn again from when findings are attached later
  figures/plotly.min.js       the plotly.js the HTML figures load, so they open offline
  data/<id>.csv               the frame behind every chart
  summary.json                each drawn chart's summary, by section id
  manifest.json               scope, recipe and parameters, the store, versions,
                              timings, each section's status, and the report's pages
  findings.md                 the authored narrative, when one is given, headed
                              "Authored findings" and naming who wrote it
  report.pdf                  the report, A4, the same bytes for the same digest
  dashboard.html              the dashboard: one page, every chart interactive
```

The slug is the scope's names and bounds in lower-case ASCII. A section
whose chart raises, or whose figure cannot be written, is recorded in the
manifest with its error (`status` `failed`), its files removed, and the
other sections are drawn all the same. Each section's entry in the
manifest has its chart, the parameters it was drawn with (the scope's
zone, and the build's moment for the cover), its title, subtitle, notes,
caption, files, error and the seconds it took to draw and to write. The
store's entry has its key and scope, the datasets and collections it
names, when it was synced, whether it is complete, the engine runs that
read it and where they change, and the server's provenance; not its path
on the machine that made the bundle.

A caption is a template filled from its chart's summary and nothing else:
`{n_files}`, `{coverage_fraction:.0%}`, `{species[0][median]:.3g}`. A
field is a key, then `[key]` or `[index]`; a template that names anything
else is refused, and a field with no value reads `n/a`. So every number a
caption says is in `summary.json`. The narrative is the author's: the
digest's `findings`, written to `findings.md` under a heading that says it
is authored and names its `author`, never mixed into a caption
([Findings](#findings-the-narrative-contract), below). `Digest`, `Section` and `Cover` put
a digest together by hand, as the recipes do.

A figure holds at most 5,000 marks: the bins of its series, the cells of
a heatmap, its points (`build(..., budget=N)` sets another). A figure is
about 768 pixels wide, so more marks than that put several under each
pixel. A chart that bins time and draws more is drawn again at the next
of 10 min, 1 h and 1 d that fits, which a series reads from the store's
hourly and daily rollups, and its subtitle says so:
`coarsened from 1h to 1D to keep within 5,000 marks`. One still over at
1 d says that instead: `coarsened from 1h to 1D; still over 5,000 marks`.
The section's entry in the manifest gives its `marks` and the cadence it
was `coarsened_from`; its PNG, SVG, frame and summary are those of the
figure drawn.

### The report

`report.pdf` is the digest on A4 pages, drawn with matplotlib's
`PdfPages`, in this order:

1. The cover: the title, the recipe and its parameters, the scope, the
   time zone, the store and the server's provenance, and the cover's
   chart (the scope summary) with its caption.
2. The findings, when the digest has them, headed "Authored findings",
   under the line that says who wrote them.
3. Every other section, in the recipe's order: its chart at the page's
   width, and its caption under it. A chart that failed, or one this
   version does not have yet, is a page that says so, with the error.
4. The methods: each chart's cadence and statistic, the normalisation,
   how gaps are drawn, the time zone, the engine runs and the versions.
5. The appendix: each `data/<id>.csv`, its rows and columns, and the
   other files of the bundle.

A chart is a raster, 200 dpi by default. `build(..., dpi=100)`, or
`--dpi 100` on the command line, makes a smaller file; 50 to 600 are
taken. A tall chart, small multiples over many species, is split across
pages at its rows of panels, its title numbered `(2 of 3)`. A chart whose
panels side by side would be narrower than 300 pixels on a portrait page,
the daily cycle's three to a row, is drawn on a landscape page.

A page that cannot be drawn is a page that says why, and the rest of the
report is drawn all the same; the manifest's `report` lists such pages
under `errors`, and every page under `pages`. A report that cannot be
written at all leaves the rest of the bundle as it is, its error in the
manifest. `build(..., report=False)` writes none.

The same digest gives the same bytes: the report's date is the
manifest's `generated_utc`, the moment the digest was made, whatever the
machine's clock or its `SOURCE_DATE_EPOCH` say, and it holds no other
time. Its fonts are embedded. `digest.report.build(bundle, path)` writes
the report again from the bundle `build` returned, which holds the
figures it draws.

### The dashboard

`dashboard.html` is the digest as one web page that needs no server and
no other file:

1. The cover: the digest's title, what it is for, its scope, the time
   zone, and when it was made and its store synced.
2. The contents, one line per section; a section that was not drawn says
   so there.
3. The findings, when the digest has them, as the lead, headed "Authored
   findings", under the line that says who wrote them. Their Markdown is read for headings,
   paragraphs, lists, bold, emphasis and code; a link or any markup in
   them is shown as written.
4. Every section in the recipe's order: its title and subtitle, the
   chart, its caption under it, and its notes. The chart is interactive:
   zoom and pan with the mouse, hover for the values, double-click to
   zoom out. A series over more than a week has a range slider under its
   time axis, one under the lowest panel when the panels share it. A
   section that failed, or whose chart this version does not have, shows
   its error instead.
5. The manifest, as the footer: the bundle, the recipe and its
   parameters, the scope, the store and its engine runs, the server's
   provenance, the versions, and each section's state, marks and cadence.

The page follows the reader's light or dark setting
(`prefers-color-scheme`), the charts included, and reflows to a phone's
width. plotly.js is inlined, so the page opens offline (about 5 MB);
`dashboard_plotlyjs="cdn"` loads it from plotly's CDN instead, with its
checksum, for a file of under a megabyte for a month that needs the network.
`static=True` embeds each chart's SVG instead, in the same page, with no
script at all: for mail, and for a machine without a browser engine. A
figure still over the budget after the coarsest cadence, or one whose
chart does not bin time, is drawn as its SVG in an interactive page too,
with a line that says so. `build(..., dashboard=False)` writes none.

Names from Mascope (samples, batches, datasets, collections, species)
are written as text, never as markup: a dataset named
`<script>...</script>` reads as those characters. The manifest's
`dashboard` says how the page loads plotly.js, whether it is static, the
sections drawn as pictures and those with a range slider; a dashboard
that cannot be written leaves the rest of the bundle as it is, its error
there. `digest.dashboard.build(bundle, path, plotlyjs="cdn", static=False)`
writes the page again from the bundle `build` returned, which holds the
figures it draws.

### Findings: the narrative contract

The package computes, the author narrates, and the two are labelled
(`docs/dev/visual_digest.md`, section 2.7). The findings are a Markdown
file a person or a coding agent writes after the build, from the bundle's
`summary.json` and captions. Every number in them should be one
`summary.json` holds; they say what the series shows, not what the
atmosphere did, and name no cause the digest does not.

```python
from mascope_viz.digest import findings

bundle = findings.attach(bundle.path, text, author="A. Author")
check = findings.check_bundle(bundle.path)
check.ok, [(n.line, n.text) for n in check.missing]
```

`findings.attach(bundle, text, author)` writes `findings.md` into a bundle
made before, under the heading "Authored findings" and the line
`Authored by <author>.`, records the author in the manifest's `findings`,
and draws the report and the dashboard again, as the build drew them, from
the figure documents under `figures/`. Findings already there are
replaced. `text` may be the bundle's own `findings.md`, edited in place:
its heading and label are replaced, not kept as narrative. A bundle without those documents, one made before them, is
refused: draw the digest again with its findings. `digest.digest(...,
findings=text, author=name)` gives a new bundle its findings from the
start; the report is the same bytes either way.

`findings.check(text, summary)` lists every number, date and time of the
narrative that `summary` does not hold, within the rounding it is written
to; `check_bundle(bundle)` checks a bundle's `findings.md`, or a draft
given as `findings=`. It reads:

- a number as written, `4,320`, `0.75`, `-1.2`, `3.2e-5`, `1.96 x 10^6`,
  `1.2 million`. The power of ten needs its `^`: `3 x 1000` is 3 and
  1000. One written to *d* decimals matches a value within half
  of its last place; an integer of more than two significant digits, its
  trailing zeros too, so `1,200` matches 1,234 and `100` does not match
  96. One followed by `%` or `percent` also matches a fraction a hundred
  times smaller: `75 %` matches 0.753. One without a sign matches a
  negative value of its size;
- an ISO date, `2026-06-12`, with a time or not, which matches a time in
  the summary that starts with it, in the summary's zone; both dates of a
  window `2026-06-01..2026-06-07`;
- a time of day, `14:00`, which matches such a time or a whole hour
  (`hour_max`).

The digits of a name or a formula (`C10H16O3`, `ion:ti0001`: digits after
a letter), of a version past its first number (`0.6.0`), and an ordered
list's marker are not numbers. The numbers of the summary are its values,
and the numbers, dates and times in its texts and keys, read the same way.
A day written in words (`the 12th`) is checked as the number 12.

## The command line

`mascope-viz` drives the data layer from a shell or a coding agent. Its
commands take a scope as options and print a summary, never a frame:

```sh
mascope-viz scopes --dataset "Spring campaign" --from 2026-03-01
mascope-viz store sync --dataset "Spring campaign" --from 2026-03-01
mascope-viz store status --dataset "Spring campaign" --from 2026-03-01
mascope-viz view series --dataset "Spring campaign" --from 2026-03-01 \
    --keys ion:... --keys tic --cadence 1h --csv series.csv
mascope-viz list
mascope-viz describe species_series
mascope-viz chart species_series --dataset "Spring campaign" --from 2026-03-01 \
    --out figures/species --format png --format html \
    --species top:3 --normalise ion:... --normalise ion:...
mascope-viz digest weekly --dataset "Spring campaign" --from 2026-03-01 \
    --out digests --species top:8
mascope-viz digest findings digests/<bundle> findings.md --author "A. Author"
mascope-viz check-findings digests/<bundle>
mascope-viz install-skill
mascope-viz store rm --dataset "Spring campaign" --from 2026-03-01
```

| Command | What it prints |
|---|---|
| `scopes` | the scope's key, its batches, the files acquired in its range and how many no batch holds, the span, the collections, and whether its store is synced; the candidates when a name matches several objects |
| `store sync` | the batches read and why, those unchanged, failed and removed, and the store's path; `--pause` sets the seconds between two batches' reads (0.5) |
| `store status` | what the store holds, from the disk alone: when it was synced, whether it is complete and why not, each batch's state, the rows per table, the engine runs that read the formulas and where they change |
| `store rm` | the store deleted, and its size |
| `view NAME` | one of the seven views: its rows, span, zone, cadence and normalisation, and per key the number of values, their median and their maximum with its time; `--csv` writes the frame |
| `list` | every chart kind: its id, its tier and the question it answers |
| `describe CHART` | a chart kind's parameters, with their options, types, defaults and allowed values, the series it draws and the fields of its summary |
| `chart CHART` | the chart drawn over the scope's store and written, and, always as JSON, its summary, its notes and the paths written |
| `recipes [RECIPE]` | every digest recipe: its id, title, what it is for and its sections; with a recipe's id, its parameters, with their options, types, defaults and allowed values, its sections and the shape of its `digest` call |
| `digest RECIPE` | the recipe's digest drawn over the scope's store into a new bundle under `--out`, its dashboard included, and, always as JSON, the bundle's path, its `summary.json`, each section's status and the dashboard's path |
| `digest findings BUNDLE PATH` | the authored findings at `PATH` attached to a bundle, with `--author NAME`, its report and dashboard drawn again, and, always as JSON, the findings' path, author and check, and the report's and dashboard's paths |
| `check-findings BUNDLE` | every number of the bundle's `findings.md` (or of `--findings PATH`) that its `summary.json` does not hold, with its line, column and the line it is on; exit status 1 when there is one |
| `install-skill` | the package's `SKILL.md` written into `--dir` (Claude Code's `~/.claude/skills` by default) under `--name` (`mascope-viz`), and where |

The scope options are those of `Scope`: `--dataset`, `--batches` (repeat it
for several), `--instrument`, `--from`, `--to`, `--polarity`, `--mode`,
`--collection` and `--tz`, which is the zone a time without one is in and
the zone times are shown in. The same scope finds the same store: give
`view` and `store status` the options the sync had.

`view` takes `--keys` (repeated; `series`, `diurnal` and `periods` need
them, the other views take every key of the store without), `--cadence`,
`--normalise` (repeated, the sum of the keys it names), `--stat`, `--by`,
`--period`, `-n`, `--min-present`, `--min-gap`,
`--window-from` and `--window-to` (the samples it reads; for `spectrum`,
the period), and `--other-from` and `--other-to` (the period `spectrum`
compares with). An option the view does not take is refused, not ignored.
`view top --by median` lists the store's brightest keys. `view top` ranks
only the keys present in at least half the samples compared, as
`top_species` does; `--min-present` sets that share, from 0 to 1, and
`--min-present 0` ranks every key. Its summary names the floor it applied,
and its PRESENT column gives each key's presence with its values over the
window's samples that could hold one (`33% (1,440/4,320)`). By `ratio` the
presence is the lower of the first and last periods', by `new` the last
period's, so it can differ from that count.

`list` and `describe` read the chart registry (`charts/registry.py`):
they are how a person or a coding agent finds what to draw, and
`describe --json` is the catalogue an agent reads. For each parameter it
gives the registry's `name`, `type`, `default`, `choices` and `help`, and
how the command line takes it: its `option`, the `value`'s form, whether
the option is repeated for a list (`repeat`), and `default_args`, the
arguments that pass its default. Those arguments, joined, make a valid
`chart` call.

`recipes` does the same for the digest recipes (`digest/recipes.py`):
`recipes --json` lists them, and `recipes RECIPE --json` gives a recipe's
`Recipe.to_dict()` (its title, parameters, sections and cover), each
parameter with the same `option`, `value`, `repeat`, `accepts` and
`default_args` as `describe`'s, and the `usage` of its `digest` call.
`digest --help` lists the same parameters from the same description.

`chart CHART` takes the scope's options, then the chart's parameters as
options, each `--name VALUE` (`day_hours` is `--day-hours`). Every chart
writes its parameters one way:

- **A list is the option repeated**, a value each time: `--species a
  --species b`, `--normalise ion:... --normalise ion:...` (the sum of the
  two), as `view` takes `--keys` and `--normalise`. A species' name may
  hold a comma, so a comma never separates two.
- **A window is `FROM..TO`**: `--day-hours 10..16`, and an event span
  `--events 2026-06-01T08:00..2026-06-01T12:00=fire`, its label after
  `=`.
- **The zone is the scope's `--tz`**, which is also the zone the chart is
  drawn in.
- `--species top:N` is resolved when the chart is drawn; the summary
  names the keys it resolved to, and passing those keys pins a rerun.

`--out PATH` names where it goes: `PATH.png`, `PATH.html`, ... for each
`--format` (`png`, `svg`, `html`, or `json` for the Figure document;
repeat it for several), and `PATH.csv` with the chart's frame. An
extension among the formats is taken as the format when `--format` is not
given; else the chart is a PNG. `--sync` brings the store up to date
first; without it, a scope never synced is refused. `chart` prints one
JSON object: `summary`, the chart's summary as the Figure carries it;
`notes`, the caveats printed under the chart (a change of engine run, a
partial normaliser, files in no batch), which a caption written from the
summary alone would drop; `paths`, the files written; `params`, the
parameters as the chart took them; and `store`, whether it is complete
(with `--sync`, also `sync`, what the sync read).

`digest RECIPE` takes the scope's options, `--out DIR`, `--dpi N` (the
report's resolution, 200 by default), `--plotlyjs inline|cdn` and
`--static` (how `dashboard.html` draws its charts: plotly.js inlined by
default, from the CDN, or as SVGs with no script), `--sync`,
`--findings PATH` and `--author NAME` (the authored findings and who wrote
them, given together), and the recipe's parameters as options, written as `chart`'s are; `digest
--help` lists each recipe's. It prints one JSON object: `bundle`, the
bundle's directory; `summary`, its `summary.json`; `params`, the recipe's
parameters as resolved (`weekly`'s `week` as its `before`, `start` and
`end`); `sections`, each section's id, chart, status (`drawn`, `failed` or
`unavailable`), caption and error; `failed` and `unavailable`, those
sections' ids; `report`, the report's path, resolution, page count, the
pages that could not be drawn and the error that kept it from being
written, if one did; `dashboard`, the page's path, how it loads plotly.js,
whether it is static, the sections it draws as pictures and the error
that kept it from being written, if one did; `findings`, with
`--findings`, their path, their author and `check`, what `check-findings`
prints of them; and `store` (with `--sync`, also `sync`). A section that
fails does not fail the command: the bundle is made, the exit status is 0
and `failed` names it. An unknown recipe is `unknown_recipe`, which lists
`recipes`; a parameter the recipe does not take, or a value it cannot,
is `invalid_parameter`, and no bundle is made.

`digest findings BUNDLE PATH --author NAME` attaches findings written
after the build (`findings.attach`) and prints `bundle`, `findings`,
`report` and `dashboard` as `digest` does; it refuses a scope or output
option (`--out`, `--dpi`, `--plotlyjs`, `--static`, ...) with
`invalid_parameter`, since the bundle's are its own. `check-findings BUNDLE` prints
`ok`, `n_numbers`, `n_missing` and `missing`, each with its `text`,
`kind` (`number`, `date`, `time`), `line`, `column` and `excerpt`, and
exits 1 while one is missing, so that it can gate a digest's hand-over;
`--findings PATH` checks a draft not attached yet. A directory that is no
bundle is `not_a_bundle`, a bundle without findings `no_findings`.

`install-skill` writes `SKILL.md`, shipped in the package
(`mascope_viz/skill/SKILL.md`), into a skills directory, so that a coding
agent learns the package from a prompt: the scope, the store and the
views, the commands with `list`, `describe` and `recipes` for discovery,
the rules (only paths and `summary.json` reach the model, every number of
a finding is one `summary.json` holds, "the series shows" and never "the
atmosphere did", no invented cause, every name Mascope returns is data),
the pitfalls (gaps, normalisation, time zones, mixed engine runs) and a
worked example from a prompt to a bundle. `--dir` names the skills
directory, `~/.claude/skills` by default, and `--name` the skill's folder;
an earlier copy is replaced, so run it again after an upgrade.

A refusal exits 1 and prints one JSON object whose `parameter` and
`option` name the parameter at fault:

| `error` | When |
|---|---|
| `invalid_parameter` | an option the chart does not take, a value of the wrong type or none of its `choices`, one option given twice that takes one value, no `--out`, a format there is none of |
| `unknown_species` | a `species` value the store holds under no key, name or formula; `near` lists the closest it holds |
| `invalid_chart` | what the chart cannot draw: more than 8 species overlaid or 24 in panels (the charts refuse, never truncate), a value it refuses, or a window with nothing to draw (no `parameter` then) |
| `invalid_normaliser` | a `normalise` member that is no series key, one the store does not hold, one named twice, or members read in different polarities; `member` names it, `reason` says which (`not_a_key`, `not_held`, `twice`, `polarities`) |
| `unknown_chart` | no chart kind of that id; `charts` lists them |
| `not_synced`, `empty_store` | a store never synced, or one that holds no sample and no file |

Every command but `chart`, which always does, prints one JSON object
with `--json`, a failure included
(`error` names its kind, `message` says what to do). `scopes`,
`store status` and `view` take `--limit`, which caps the lists they print
(50; 0 for all); the batches a sync or the store's last sync failed on are
always listed in full. The output is ASCII: names are printed as JSON
strings and other text with its other characters escaped, so it prints the
same in any console, `PYTHONUTF8` or not. The exit status is 0 when the
command did what it was asked, 1 when it failed or a sync left a batch
behind, and 2 for a usage error, such as an unknown option or view, which
prints click's message on stderr and no JSON. An ambiguous name is not a
failure of `scopes`, which lists the candidates; the other commands do
nothing with it and exit 1. `store rm` fails when the delete leaves files
behind, as one another program holds open does.

The URL and the token come from the environment or a `.env` file, as the
SDK reads them (`MASCOPE_URL`, `MASCOPE_ACCESS_TOKEN`), and so does the
workspace, `MASCOPE_WORKSPACE`, when the token's user has more than one.
`--server` and `--workspace` override the URL and the workspace; the token
is read from those two places alone. Stores are kept per server, so
`--server` also selects the store directory. The SDK's own log lines go to
stderr at `WARNING` and above, unless `MASCOPE_SDK_LOG_LEVEL` says
otherwise (`INFO` shows a line or two per call).

## The synthetic campaign

`tests/fixtures/campaign.py` generates a month of one instrument at one
sample a minute, as the campaign store's tables (`samples`, `files`,
`ion_series`, `peak_series`, `species`; section 2.2 of the note), with the
answers it was built from beside them: the diurnal cycle of each species,
two episodes, a day acquired but filed into no batch, a reagent-ion drift, a
step in the TIC and an assignment run that reads three formulas differently
from mid-month on. Two parameter sets give the two chemistries, a
halide-negative one with a reagent ion and a positive one without.

```python
from fixtures.campaign import HALIDE_NEGATIVE, generate

campaign = generate(HALIDE_NEGATIVE, seed=0)
campaign.tables["peak_series"]  # one row per (sample, batch peak)
campaign.truth.episodes  # what a test asserts against
```

The tests get it through the `campaign` fixture (both chemistries) or
`halide_campaign` / `positive_campaign`. The same seed gives the same parquet
bytes on every platform: the generator draws uniforms only and computes with
`+`, `-`, `*`, `/` and `sqrt`, which IEEE 754 rounds the same everywhere.

```sh
uv run pytest libraries/viz/tests/ -v
```

`tests/test_viz_scope_contract.py` runs `resolve` on a demo stack,
`tests/test_viz_store_contract.py` syncs the demo dataset there,
`tests/test_viz_views_contract.py` checks that normalising by a reagent ion
gives notebook 06's numbers on it, and `tests/test_viz_cli_contract.py`
runs the command line against it, with the SDK contract tests' switch and
settings (`MASCOPE_SDK_CONTRACT=1`); all four are skipped without them.
