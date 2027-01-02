`ULTRA TRACE MASCOPE - DESIGN DOC - FRONTEND DESIGN SYSTEM`

# Frontend design system

- **Status:** building
- **As of:** 2026-12-21
- **Tracked in:** [Dashboard UX improvements](https://linear.app/ultra-trace/project/dashboard-ux-improvements-435aa9db35a9)
  (Linear: MAS-160 the type scale and density, MAS-156 the dialog grammar,
  MAS-153 the chip legend, MAS-712 and MAS-713 the sidebar and main area that
  draw the shell components of section 9; MAS-163 is the decision that asked
  for this note)
- **What:** The frontend's visual vocabulary on one page: type, density, colour
  semantics, buttons, dialogs, empty states and feedback, chips and badges, and
  the shell components, with what exists and what each PR implements against.

Status: **written 2026-11-05** from the code on `develop` and the October UX
review ([`ux_review_2026_10.md`](ux_review_2026_10.md), decision D3). Where
the code already does the right thing, this note names the file so a PR copies
it; where it does not, the note says what to converge on and which issue does
the converging. A PR that takes a visual decision this page does not cover adds
the line here in the same PR.

Precedence: the brand guidelines (the *UTS Brand Guidelines* page in Notion,
September 2026 revision), then this note, then PrimeVue Aura's defaults. The
guidelines were drafted with a language model and have had no designer's
review, so they are the reference, not scripture: they settle what they settle
well (the faces, the accent and its light rung, the semantic states), and where
the product's needs differ this note records the departure with the
measurement behind it, in section 10. A PR may add a departure the same way;
what is not recorded there follows the guide.

## Picking this up

The frontend is Vue 3 and PrimeVue 4 with the Aura preset, themed in
[`theme.js`](../../server/frontend/src/theme.js) from the four brand ramps in
[`palette.json`](../../server/frontend/src/palette.json), with the overrides in
[`style.css`](../../server/frontend/src/style.css) (all in `@layer override`).
Reusable pieces live in
[`lib/base/`](../../server/frontend/src/lib/base/). Most of what follows is a
rule and the one file that already keeps it.

## 1. Type

**Faces.** IBM Plex Sans for everything; IBM Plex Mono for what a chemist reads
as a value: formulas, m/z, ids, counts in badges, index labels. Both are
self-hosted through `@fontsource` imports in
[`main.js`](../../server/frontend/src/main.js); nothing loads from a CDN. Use
`var(--font-mono)` (declared on `:root` in `style.css`), never a literal
`monospace` or `'IBM Plex Mono'` in a component. Columns of numbers set
`font-variant-numeric: tabular-nums`, as the ledger panes already do.

**Scale.** The base is `13px` on `html, body`. The code had about forty
distinct font sizes (`0.85rem` and `0.8rem` most often, then `smaller`,
`13px`, `0.72rem`, `11px`; `PanePeakAssign.vue` alone has twenty-five
declarations). MAS-160 put three tokens on `:root` in `style.css` and moved
the filter bar, the browser headers' menu links, `BaseMatchTag`, the
inspector card's sizes, the composition search and the settings pane onto
them; the other literals move as their files are touched, and are counted
(below the table):

| Token | Size | For |
|---|---|---|
| `--text-lg` | `1.15rem` (15px) | dialog and pane titles, the inspector's compound line |
| `--text-base` | `1rem` (13px) | everything with no other reason |
| `--text-sm` | `0.85rem` (11px) | tags, chips, table cells in a dense pane, captions, axis labels, section eyebrows |

Eleven pixels is the floor: the guide's smallest size is the 11px code label,
and nothing in the app reads below it. The guide's desktop scale (16px body,
12px captions) is written for the website; a data UI that shows a thousand
ledger rows at once runs smaller, and 13px is what the app has always used
(departure 1 in section 10). `font-size: small` and `smaller` are not used:
they compound through nesting (the filter bar's `.filters :deep(*)` is finding
F13). Headings inside a pane are weight, not size: `700` for a title, which is
the guide's heading weight, `500` for a label, `400` for text. Plex Sans is
loaded at 400, 500 and 700 only, so the `600` that fifteen components set today
is synthesised by the browser; it becomes `700` as those files are touched, or
the SemiBold file is added to `main.js` if the synthesised weight is what
people have come to read.

**The literals left are counted.** `tests/unit/style-literals.spec.js` counts
the `font-size` declarations with a literal value (no `var(`, not `inherit`,
`initial` or `unset`) in every `.vue` and `.css` file under `src`, inline
`style` attributes included and JavaScript left out. Each file's count must
equal its entry in `tests/unit/style-literals.baseline.json`, and the counts
may only fall. The rule and the command are in section 11.

## 2. Density

One setting, *Comfortable* or *Compact*, in the user's settings pane, stored
beside dark mode and set as a `data-density` attribute on `html` by
[`stores/ui/density.js`](../../server/frontend/src/stores/ui/density.js)
(MAS-160). Comfortable is the default and is the app as it was. Compact takes
every table and input one PrimeVue size down: `style.css` gives a table or an
input of the default size the small size's cell and field padding, and a
small table, which the data panes are, a vertical cell padding of `0.125rem`
under Aura's `0.375rem`. It does so by redefining the tokens on `:root`, where
PrimeVue declares them, so a component's `size` prop still wins where one is
set. The type scale stays the same in both. A table that scrolls virtually
takes its item size from the store's `rowHeight(px, size)`, its comfortable
row height less what compact takes off a table of that size, so the scroller
slices the rows where they are; a new virtual table does the same. Chart heights never encode the density:
they come from the flex layout and a `ResizeObserver` (S6, MAS-317), so the
toolbar height is the only hand-set number in the shell.

## 3. Colour

**Brand.** The accent is Safety Orange, `primary` in `theme.js`. On the light
ground the preset reads one rung darker than Aura's default (`primary.600`,
`#a23f00`, the generated sweep's nearest rung to the guidelines' Orange Deep
`#B84500`, about dE 5 from it) so a button label clears WCAG AA; on the dark
ground it reads the damped ramp `safetyorangedim` so a whole interface of
accent is not tiring (departure 5). The comments in `theme.js` carry the
reasoning; do not pick an orange by hand. The accent means *this is Mascope*
and *this is the one primary action*; it never means a state. Text on the
accent takes the theme's contrast colour: white on light (6.5:1 on Orange
Deep), the dark ground's near-black on dark (5.4:1 on the damped accent, where
white measures 3.2:1 and fails).

**Grounds.** Off-white (`offwhite` ramp) in light, charcoal (`charcoal` ramp)
in dark, through PrimeVue's `surface` tokens. The two ramps are generated
sweeps (`scripts/palette.js`), not the guide's Grey 050 to Grey 900 steps:
eight of the ten steps agree within dE 2, the dark raised surface and the
light body copy drift further, and adopting the guide's ramp was deferred when
the accent was aligned because it recolours every surface in both themes and
wants its own swatches and sign-off (departure 2). Dark mode is the `darkmode`
class on `html`, from
[`stores/ui/darkmode.js`](../../server/frontend/src/stores/ui/darkmode.js);
every colour must read on both grounds, and a chart colour is checked on both
(M5, MAS-159; **Charts** below says how).

**States.** Four tokens in `style.css`, the guide's semantic states as
written, none of them orange:

| Token | Light | Dark | Means |
|---|---|---|---|
| `--state-success` | `#1f7a46` | `#3fa96b` | assigned, confirmed, calibration ok; a reading that supports an assignment |
| `--state-warning` | `#8a6200` | `#e9b33b` | candidate, unsure, calibration poor or accepted with a warning; a reading that holds an assignment back |
| `--state-error` | `#b0281a` | `#e2503f` | rejected, failed, a destructive action |
| `--state-info` | `#0b7e8e` | `#16b0c4` | drifted, an engine or provenance note |

The evidence badges (section 8) read in these tokens on purpose: a tier chip
is a state and a badge is a reading, and green leans toward confidence and
amber holds it back whichever shape it is on. A reading that moves nothing
takes `--p-text-muted-color`, and a person's act an outline in
`--p-text-color`, which reads on both grounds and is never the accent.
[`lib/evidence/marks.js`](../../server/frontend/src/lib/evidence/marks.js)
holds the tones.

For text and icons use the `--state-*` token; for a PrimeVue `Tag`, `Button`
or `Message` use the matching severity (`success`, `warn`, `danger`, `info`,
`secondary` for neutral). Neutral is `--p-text-muted-color`, at
reduced opacity or, for *not yet known*, dashed. A dashed border means that
and nothing else, and the unassigned tier's ring is the one place the
assignment views draw one. The same word always
takes the same colour across tiers
([`lib/tiers.js`](../../server/frontend/src/lib/tiers.js)), verdicts
([`lib/verification.js`](../../server/frontend/src/lib/verification.js)) and
calibration badges (`.browser .calibration-*` in `style.css`). One correction
is owed: `BaseMatchTag` maps the probable match to `danger`, so the best
matches read as alarms (QW6, MAS-153). The reagent and artifact role in
`BaseTierTag` takes `--role-reagent`, beside the state tokens. It was a
hard-coded purple `#8a5ed0` that appeared in no palette. The guide's Series 3
purple `#8266EA`, the approved colour nearest to it, cannot carry the role's
text itself: it reads 4.2:1 on the light ground and 4.1:1 on the dark one. So
the token is that hue darkened and lightened per theme, as the state tokens
are: 5.5:1 to 6.4:1 as text on the content ground, and no less than 4.8:1 on
the chip's 10 % tint of it over the raised surface (MAS-1063, measured in
`tests/unit/lib/evidence/markColours.spec.js`):

| Token | Light | Dark | Means |
|---|---|---|---|
| `--role-reagent` | `#6448c8` | `#a08cf2` | a peak the source or the instrument made: the reagent and artifact roles |

The identification level
(the assignment quality plan's step 5.8) takes three tokens of its own beside
these, `--level-mass`, `--level-formula` and `--level-structure`, one per band
of its scale, in hues no state token uses: a level chip sits beside a tier
chip, and drawn in the success and warning hues it would read as a second tier
and show a formula as a warning. Chosen with the chip (MAS-73), each 7:1 or
better as text on its own ground, the chip drawing its text and border in the
token and a 12 % tint of it as its ground:

| Token | Light | Dark | Band |
|---|---|---|---|
| `--level-mass` | `#4b5563` | `#a3acb9` | 5, a measured mass (slate) |
| `--level-formula` | `#2557a7` | `#7fa7ec` | 4, a formula (blue) |
| `--level-structure` | `#8a2f6b` | `#e08abf` | 3 to 1, a claim about structure (plum) |

Two of the guide's state pairs miss AA on the app's grounds (info on light at 4.2:1, error on dark at
4.4:1); they are kept as the guide's values and the shortfall is fed back to
the guide rather than fixed by hand here.

**Charts.** Mascope colours dozens of categories at once and keeps Colorcet's
glasbey palette for that, in its light and dark variants; the guide's
five-series palette cannot replace it (departure 3). Each variant keeps only
the colours that reach 3:1 against all three grounds of its own theme (the
content ground, the body ground and the plot area), in Colorcet's order: 96
of the light list's 256 colours and 165 of the dark list's. The grounds are
named once, as `chartGrounds` in `server/frontend/src/lib/charts/colors.js`,
and `tests/unit/lib/charts/colors.spec.js` checks every colour of both lists
against them and pins their lengths (MAS-1096). The Targets overview, the
Assignments overview, the assignment time series and the match charts take
the list of the theme in use. The backend still colours the match charts'
traces from colorcet's unfiltered `glasbey_hv`, the same in both themes, as it
does not know the theme; each trace it colours also carries its isotope's
index among those drawn, `isotope_index`, and the spectra and the time series
colour it from the theme's list by that index plus two, so one isotope has one
colour in both (`isotopeColour` in `colors.js`, `lib/charts/matchTraces.js`,
#3874). The offset keeps the first isotope off red `#d60000` on light, which
the red target m/z marker is drawn on: it starts at `#b500ff` on light and
`#00acc6` on dark. The matched peak the backend
sends white carries `matched_peak` and takes `matchedPeak` in `ink`: `#222222`
on light, white on dark. A trace with neither key is drawn as it came. Where a chart has
five series or fewer, the series take the guide's palette in order, Series 1 the
theme's accent, Series 2 the info teal, then `#8266EA`, `#A6C33C`, `#C93A82`:
the ion time series, the progress strip's five process types. Baseline and
noise take the guide's Grey 600, `#5C5D5A`.

Every other colour a chart under `lib/charts` draws (the grid, the TIC's
diamonds, the Sum line, the matched peak, the sample spectrum's peaks, tiers,
focused, previewed and theoretical peaks, a stitched spectrum's segment
boundaries) is named once per theme in `ink` in `colors.js`, and a
chart reads the set of the theme in use, `chartInk(app.ui.darkmode.active)`. A
chart names no colour of its own: `colors.spec.js` reads the charts' sources
for a hex, an `rgb()` or a colour name and fails on one, so a light theme's
grey cannot reach the dark ground again (MAS-159; the grid was `#333333` at
60 % in both themes, 1.2:1 on the dark grounds). The same spec measures every
colour of both themes but the grid at 3:1 or more on all of its theme's
grounds. Three colours of the sample spectrum differ per theme for that
(#4105):

| Colour | Light | Dark |
|---|---|---|
| Candidate tier | `#8a6200`, the light `--state-warning` (4.8:1 or more) | `#d99a2b` (6.5:1 or more) |
| Below-assignability tier | `#6f83a6` (3.3:1 or more) | `#8a94a6` (5.2:1 or more) |
| Focused peak | `#cf6b59` (3.1:1 or more) | `#fb8f74` (7.0:1 or more) |

The assignment time series' dotted Sum
line is the guide's Grey 600, `#5C5D5A`, on light (5.9:1 or more) and
`#9aa2b1` on dark (6.2:1 or more); `#9aa2b1` on light was 2.3 to 2.6:1
(#3874).

The grid has a range of its own, `GRID_CONTRAST` in `colors.js`: 1.3:1 to
2:1 on every ground of its theme, at its alpha, and fainter than every colour
a chart draws over it. A grid only helps the eye across to an axis, while the
series and the tick labels carry the values, so it is not held to a
graphic's 3:1. At 3:1 it reads as strongly as the faintest series and crowds
a chart of thirty of them. The floor is above the 1.1 to 1.2:1 at which the
old dark grid could not be seen. The light grid is black at 15 % (1.4:1) and
the dark one white at 18 % (1.7 to 1.8:1), each chosen by eye inside the
range on a thirty-series batch chart (MAS-159).
`tests/e2e/chart-themes.spec.js` measures what the Batch and Sample tabs'
charts really draw against the panel ground the page paints, in both themes,
the grid against its range, and compares each chart with a picture of it.

The Figure renderer (`lib/charts/FigureRenderer.vue`, MAS-1026), which draws
the visual digests' Figure specs, takes its colours from `figureThemes` in
`colors.js`: the package's own theme (`mascope_viz/render/theme.py`), whose
categorical palette opens with the guide's five series and whose states are
the `--state-*` tokens, on the app's grounds and with the app's grid from
`ink`. `figureRenderer.spec.js` checks each colour against the package's
tokens, so a spec reads the same in the app as in the package's
`dashboard.html`.

**Token hygiene.** PrimeVue 3 names (`--text-color`, `--surface-border`) are
defined nowhere and always fall through to their fallback; component tokens
such as `--p-message-warn-color` exist only once a component of that kind has
mounted. Use `--p-text-color`, `--p-text-muted-color`,
`--p-content-background`, `--p-content-border-color`, `--p-content-color` and the
`--state-*` tokens. Panel's tokens are the content ones under another name, so
nothing reads `--p-panel-*` (`tests/unit/panel-tokens.spec.js`).

## 4. Spacing and shape

Siblings are laid out with flex or grid and `gap`, not margins: `.row` and
`.col` in `style.css` give `0.5rem`, `.fields` gives `1rem` between form
fields, and `lib/base` uses `0.3rem` inside a tag or breadcrumb, `0.5rem`
between a header's controls. Those are rem on a 13px base, so 4, 6.5 and 13
pixels; the guide's scale is 8/16/24/40/64/96px with 24px card padding,
written for pages. A pane of a thousand rows cannot take 8px everywhere, so
the app keeps a 4px half step and otherwise lands on the guide's steps: 4px
inside a tag or between an icon and its label, 8px between a header's
controls and a row's cells, 16px between form fields and as pane padding, 24px
as dialog content padding (departure 4). MAS-160 wrote these as `--space-1`
to `--space-4` (4, 8, 16 and 24px) beside the type tokens; the rem literals
move onto them as their files are touched. One step lies below them:
`--space-tight` (1px) is the side padding of a ledger's cells at its last
narrow step (`lib/ledger/narrow.css`), and of nothing else. There the ledger
has 468px in a 1280px window; 4px a side makes it up to 30px too wide, 2px up
to 10px, and 1px fits. The spec of section 1 counts the
spacing literals the same way: a `margin`, `padding` (with their sided and
logical forms), `gap`, `row-gap` or `column-gap` declaration whose value holds
a px, rem or em length counts once; `0`, `auto`, a percentage and tokens alone
do not. Radii: controls take Aura's; a pill (chip, count
badge, update banner) is `999px`; an inline mark is `3px`. Pane headers share
one height through a token (`--header-h`, which replaced the `25.15px` literal
in `BaseTabbedPanel.vue`). A fixed pixel width belongs
to an icon rail or a splitter default, never to a table column that holds
text.

## 5. Buttons

| Role | Recipe | Where it is already right |
|---|---|---|
| The one action that completes a surface (Create, Save, Apply, Refresh) | filled primary, a verb that names the result, no icon | `DialogDatasetOp.vue` footer |
| A pane or row action | `text severity="secondary" size="small"`, Phosphor icon, label | `BaseTabbedPanel.vue` |
| Destructive | `severity="danger"`, in a confirm dialog whose accept button repeats the verb | the confirm dialogs' `rejectProps` / `acceptProps` |
| A link in text | `link` | the help cards |

An icon-only button always has `label`, `aria-label` and a tooltip, and the
label is shown whenever there is room for it: the create buttons hide their
label with `hiddenlabel` only once the list has rows and show it on the empty
state (QW4, as `DatasetTable.vue` does). One filled primary per surface;
*Log out* is not one: it is an entry of the account menu at the
sidebar's foot, and a pane action in the Settings tab's Account section (M2). Icons are Phosphor
(`pi ph ph-*`); the remaining PrimeIcons (`pi pi-*`) are replaced as their
files are touched.

## 6. Dialogs

One grammar (M2, MAS-156), a `BaseFormDialog` in `lib/dialogs/`. The
dataset and batch dialogs are built on it, and the target collection dialog's
header row and footer:

- the header is verb and object, "Create batch", "Edit target collection";
- labels are `FloatLabel` with `for`, as all three op dialogs already do;
- width comes from a size prop (`sm` 480px, `md` 720px, `lg` content-sized up
  to 95vw) and the height from the content, with no minimum;
- the footer is the `<menu>` that `style.css` already right-aligns, in the
  Dialog's footer slot so it stays put while the form scrolls: a secondary
  text *Cancel* and the one primary verb (`verb`), no icons on either. The
  verb is *Create* when the dialog makes something and *Save* when it edits
  it; a delete verb takes `danger`;
- a disabled primary says why in a tooltip on a `pointer-events: auto` span
  (`disabledReason`), the trick `DialogTargetCollectionOp.vue` uses on its
  Batches tab. The reason names what is missing, one thing at a time ("Name
  the batch first"), or "Nothing has changed yet" on an unchanged edit;
- tabs only where the action needs more than one: the batch dialog shows
  Info and Targets when creating, the info alone when editing the batch, and
  the collections alone when editing them;
- a confirm dialog is PrimeVue's `ConfirmDialog` with `rejectProps` of
  secondary *Cancel* and an accept button carrying the verb and `danger` or
  `warn`.

A PrimeVue `Popover` that holds a form or a list stays inside the window:
bind `usePopoverFit` (`lib/popoverFit.js`; `useRowPopover` hands one out as
`fit`) with `v-on`. PrimeVue alone pins a popover taller than the room above
its anchor to the window's top, past the bottom edge, and does not place it
again as the form grows. With the fit it opens below its anchor, or above,
and one too tall for either side scrolls inside, its save controls held in
view with `position: sticky`.

## 7. Empty states, disabled controls, feedback

**Empty states** are
[`BaseEmptyState.vue`](../../server/frontend/src/lib/base/BaseEmptyState.vue)
and nothing else: an icon, a title in the user's words ("No datasets yet"), a
one-line hint on what the thing is for, an optional note, and the action that
fixes it in the `actions` slot ("Create the first dataset"). A search miss is
the same component with the search icon and "No datasets match the search". An
empty chart draws the empty state over the frame, not an instruction in the
title line above empty axes (S3, MAS-315).

**Disabled controls** carry their reason: a tooltip, plus `aria-describedby`
to a visually hidden span, with `pointer-events: auto` so the tooltip fires on
a PrimeVue element that suppresses events (the tabs in `Dashboard.vue` after
QW3). The reason is written as the action that enables it: "Open a batch with
samples", "Select a sample".

**Toasts** follow
[`lib/toastTitles.js`](../../server/frontend/src/lib/toastTitles.js) and
[`lib/toaster.js`](../../server/frontend/src/lib/toaster.js) (QW2): the title
is the event's name ("Calibration", "Upload"), success and info add no status
word, a warning appends "warning" and an error "failed"; life is 3 s, 7 s for a
warning, 10 s for an error; a result that is on screen in the pane that asked
for it is silent, an empty result is `info`, an error is never silent; at most
five toasts at once, the rest folded into one summary. A new event type adds a
title to the table before it ships. Long-running work shows in the progress
strip under the dashboard and in the notifications list, not as a toast per
step.

## 8. Chips, tags and badges

Four things that look alike and mean differently:

- **A `Tag` is a state** and is not removable: `value`, `severity`, a Phosphor
  `icon`, `--text-sm`, a tooltip naming the state in full.
  [`BaseTierTag.vue`](../../server/frontend/src/lib/base/BaseTierTag.vue),
  [`BaseMatchTag.vue`](../../server/frontend/src/lib/base/BaseMatchTag.vue) and
  [`BaseVerdictBadge.vue`](../../server/frontend/src/lib/base/BaseVerdictBadge.vue)
  are the models. Wherever a tag's colour carries meaning, the pane offers a
  legend (QW6). The tier chips are the one exception to the icon: they draw a
  dot in the tier's colour instead, filled for assigned, half for candidate,
  a ring for below and a dashed ring for unassigned, so that no glyph stands
  for a tier and a reading at once. The reagent and artifact role chips draw
  their label alone, in `--role-reagent`. A verdict nobody has recorded draws
  nothing; a batch-level verdict that reaches a sample is the verdict's own
  icon with the batch's mark (the breadcrumb's `#`, at 9 px) at its upper
  right, never dashed.
- **An evidence badge is a reading**: one of the batch's or the run's
  readings of an assignment, drawn by
  [`BaseEvidenceBadge.vue`](../../server/frontend/src/lib/base/BaseEvidenceBadge.vue)
  from the registry in
  [`lib/evidence/marks.js`](../../server/frontend/src/lib/evidence/marks.js).
  A 22 px square, 4 px radius, with the reading's Phosphor glyph at 13 px. The
  glyph says which reading it is and no two readings share one. The tone
  says what the reading does to confidence: glyph and 1 px border in the
  tone's token (section 3), the border at 55 % and a 10 % tint of it as the
  ground; a person's act is the outline alone, in the text colour. Its
  accessible name is the reading in a sentence and its tooltip the
  registry's. Beside a line that already says the reading in words, the badge
  is `quiet`: glyph and tone only, hidden from assistive technology. Among a
  row's chips or beside a label it is `plain`: the glyph alone at 12 px, with
  no box, its name and tooltip kept, as the hand is after a sample row's level
  and beside an isotope peak's label. The same
  component in the ledgers and the inspector card, and a new reading is a new
  registry entry, never a glyph set by hand.
- **A `Chip` is a filter** and is removable: the app filter chips in
  `ToolbarAppFilters/` and the keyword chips of the dataset metadata. The
  finder's clause chips and the ledger's tier chips are this kind; an active
  chip reads in the accent on `--p-highlight-background`, an inactive one in
  the muted text colour on a hairline border.
- **A count badge is a number**: `--font-mono`, `999px`, `--text-sm`; filled
  with the accent, and the theme's contrast colour on it (section 3: white on
  light, the dark ground's near-black on dark), only when it says something
  changed since the user looked (new samples matching a batch's filter, unread
  notifications); otherwise the muted text colour with a hairline border and no
  fill. It is
  [`BaseCountBadge.vue`](../../server/frontend/src/lib/base/BaseCountBadge.vue)
  (`fresh` for the filled one), introduced by the sidebar of MAS-712, whose
  outline counts an open dataset's batches and a month's with it, and, filled,
  the new samples matching a batch's filter (MAS-1724).

## 9. The shell components

Drawn in the review of 2026-11-05 that decided D1 (recorded in
[`ux_review_2026_10.md`](ux_review_2026_10.md) section 4.4) and built by
MAS-712 and MAS-713. The measures are the design's; the implementation may
move them, and then this table moves with it.

| Component | Recipe |
|---|---|
| Sidebar | 236px by default on the second surface (`--p-surface-100` / `-800`), the person's to drag between 200 and 400px by a handle over its right hairline (a `separator` the arrow keys step by 8px, `Home` and `End` to the ends, a double-click back to 236px), the width in one custom property, `--sidebar-width`, which the flyout takes too, a hairline border on its right; collapses to a 52px icon rail below about 1400px, the outline then a flyout of the same width over the main area, holding the switcher, the outline and *Pin the sidebar open* at its foot (the switcher keeps the whole width for a workspace's name), opened by the pointer resting 200 ms on the rail's *Outline* icon, so a pass over the rail opens nothing (a move away closes it after 350 ms), or by a click (it stays until a batch is picked, Escape or a click elsewhere). Its foot (`lib/sidebar/SidebarFoot.vue`): *Notifications* and *Settings*, which open the drawer on their tab; *Help*, a menu with *Help mode* and its `Alt+H` and *Documentation*, which sat as two unlabelled icons over the chart tabs; *Collapse*; and the account row, the initial in a disc, the name and the role, whose menu holds *Settings*, *About* and *Log out*, as Linear, Slack and GitHub put them. In the rail each is its icon, the account its initial; the person's pin, open or rail, is kept in `localStorage` as `mascope-sidebar` and dropped when it matches what the width gives; the dragged width is kept beside it, clamped into the range as it is read back (MAS-1729). Built by MAS-712 in `lib/sidebar/AppSidebar.vue`, its state in `stores/ui/sidebar.js` |
| Workspace switcher | the sidebar's top row, workspace icon and name at weight 700, a chevron; a popover lists the workspaces with their icons, searchable, with *Create workspace* under the list and the members, edit and delete menu on a right-click. With no workspace open the main area lists them as buttons instead (`lib/sidebar/MainAreaEmpty.vue`) |
| Destination | a row with icon and label, `--text-base`; the active one on `--p-highlight-background` in the accent at weight 700; a count badge at the row's end. One not built yet has no entry. The names and icons are in one list, `lib/sidebar/destinations.js`, for the sidebar and the breadcrumb, which is the one place that names the page: the main area draws no heading under it, and its filter row or its list starts at the top. A destination is a place to come back from: a click on the active one, or Escape, goes back to the open batch, once an overlay open over the page has taken its Escape and the rail's flyout has folded. The active destination is the location's `to` (`stores/ui/destination.js`) |
| Facet column | the finder's left column, 15rem, scrolling in itself behind a hairline on its right: under a section label one clause's values as full-width rows, the name cut with an ellipsis and its count at the end in `--font-mono` at `--text-sm`; a value is a toggle, chosen on `--p-highlight-background` in the accent at weight 700, as the active destination is, and at 60% opacity with no sample left; past eight values the list folds to the fullest and the chosen ones behind *Show all n* (`lib/panes/PaneFindSamples/FacetGroup.vue`) |
| Section label | uppercase `--text-sm` at weight 500 with `0.08em` letter spacing in the muted colour, the guide's caption row; the section's "+" at its end |
| Tree node | 16px indent per level, a `0.3rem` gap, the folder and hash icons the app already uses for dataset and batch, a calendar for a month; the focused chain's deepest node on the first surface with an inset 3px accent bar at its left and weight 700, a focused node above it at weight 700; at the row's end a batch's status icon (`BaseStatusIcon`, the batch status's own, which a click acts on, in place of a 7px dot that could not be clicked; *ready* muted, never the accent) or a count badge, which a node shows only where its batches are not listed under it: a month closed, and the focused dataset beside its "+". A batch's status gives way to its name: when both do not fit, the status wraps out of sight rather than the name being cut shorter. A batch built from a filter shows the filled count badge before its status while new samples match the filter, and then neither gives way: the name is cut shorter, since a badge out of sight says nothing. Under a month a batch named from its date reads by its day and the rest of the name (`11 - Bromide`), its whole name in the tooltip, which a right-click puts away before the menu opens; a node's actions (a dataset's batch "+") show on hover, on focus within the row and on the focused chain. A dataset's and a batch's "..." (*Overflow button*, below) shows on hover and on focus over the end of the name, on the row's own ground, so nothing in the row moves (MAS-157). A click on its caret opens a node, one on its name goes to it. The keyboard walks the outline as a WAI-ARIA tree (`tree`, `treeitem`, `group`, `aria-level`, `aria-expanded`; `aria-current` `page` on the deepest focused node and `true` on the open dataset above it): one tab stop, which roves to the node last focused and else lands on the open batch, the open dataset or the first node; Up and Down over the nodes on screen, Right opens a node or steps to its first child, Left closes it or steps to its parent, Home and End, Enter or Space as a click on the name, `+` on a dataset as its "+", the menu key and Shift+F10 for the node's menu under its row. The keys walk the list of visible nodes, not the level names (`outline.js`, `visibleNodes` and `treeKey`), so a level such as the months takes them as it is. Nothing in a row is a tab stop: a batch's status is reached in its menu, under **Process**. Built by MAS-712 in `lib/sidebar/SidebarTreeNode.vue`, the keys by MAS-1728 |
| Breadcrumb | while a destination is open, its icon and name first, at weight 700, then a `·` and the open batch's chain dimmed to 55% opacity, full under the pointer or the focus: the batch behind the list, and the way back to it in one click at any sidebar width. Its batch crumb goes back to the batch as it was left, the dataset's and the workspace's to their level; the stepping arrows wait for the batch view. The filter chips at the bar's right end belong to the batch view too, and are hidden while a destination is open. Otherwise the location chain, workspace to the focused row, in one line: ancestors in the muted colour, the current level at weight 700, `›` separators in the border colour, `‹ ›` stepping arrows in `--font-mono` on the batch and sample crumbs, the batch's followed by its "...", behind a destination too (MAS-157). Below the sample it follows the main area's view: without peak assignment, the target collection and the visualized ion; with it, the sample ledger's focused row (its peak), or the collection and the ion while *Open match* shows a match in the detail column. A name longer than 20rem is cut with an ellipsis, so the chain keeps to one line. The crumbs come from one pure helper, `locationCrumbs` in `lib/location/crumbs.js`, over the store reads the location serialises. It is the one spelling of the chain: a pane header carries a label, a muted count and the pane's own actions, never a breadcrumb of its own, and a pane that still drills (the targeted layout's collection > ions) has a labelled `‹ Collections` back control at full opacity. The filter chips at the bar's right say only what the chain does not: no chip repeats the samples, the collection's chip names the ions selected for the Batch chart (without peak assignment; with it, where *Open match* alone focuses a collection, there is none), and the bar does not wrap: the chips keep their size and the chain's names give way |
| Overflow button | the "..." (`ph-dots-three`, secondary text button) that opens the menu a right-click opens, for whoever does not right-click: after a dataset's and a batch's name in the outline, after the batch in the breadcrumb, at the end of a sample's row (a 36px column frozen at the right edge) and of a target row of the ledger (a 24px column that comes to the right edge only on the row whose button shows, so a narrow ledger keeps its levels whole), each showing on the row's hover and focus; and at the right end of the sample table's header, always on, for what applies to the whole table (select all, choose columns, download), in place of a column cog. 22px in a row, 28px in a bar. Its menu opens under it. It is named *Actions for* and its subject, in its tooltip too, and while its menu cannot open (the batch is processed) it is off with the reason. In the tree and the sample table it is no tab stop: the menu key and Shift+F10 open the menu on the focused node or row. Built by MAS-157 in `lib/base/BaseOverflowButton.vue` |
| Context menu | PrimeVue's, with one line under an entry whose name leaves a question: `--text-sm` in the muted colour, `--space-1` under the label. An entry that is off says why in a tooltip; both are its description for a screen reader. The *Process* entries take their name, icon and line from one table (`lib/processActions.js`). The focus goes back to the row or node the menu was opened on, from its "..." too: the press hands the focus to the row or node first. A "..." outside both keeps it. Built by MAS-157 in `lib/base/BaseContextMenu.vue` |
| Ledger strip | in the filter bar, after a search box, *Show* and the *...* overflow, in that order, on one row where their natural widths fit and else on a second row of its own, so the Tab order is the reading order at either width (MAS-2017): a 7px tier bar, 4px radius on `--p-content-hover-background`, whose segments take each tier's share of the rows in the tiers' order and their state colours (`--state-success`, `--state-warning`, the surface greys for below and unassigned); under it the tier chips with their counts, one per tier with rows and no *All* chip, then the role chips (reagent, artifact) set apart by a gap and left out of the bar, then the *Targets* chip set apart again, a target glyph before its count, drawn while a row is a target compound's or it is on: it narrows to those rows whatever their tier, and while it is on the tier chips and the bar count the target rows alone; the scope's own chip (the sample's *to verify*) at the right. Built by MAS-1065 in `lib/ledger/LedgerTierStrip.vue`; the *Targets* chip, in place of the Targets/Assignments switch, by MAS-713 |
| Ledger group line | the header of a *Group by* section, whatever it groups (compound, series, *Ungrouped*): a 40px row on a faint band of the text colour, `color-mix(in srgb, var(--p-text-color) 5%, var(--p-content-background))`, fainter than a hovered row's ground so it never reads as one and never as a grey, disabled row, a hairline in `--p-content-border-color` over it; its caret, name and member count in `--p-text-color`, the name at weight 700 and the count a count badge (a pill with a hairline border, `--text-sm`, tabular); its Tier, Level and verdict cells empty, since a group has no tier of its own and a chip there reads as one. Nothing in it takes the muted colour, which says a quiet or disabled row. Every row under it, down to the next group line, carries a 3px guide on its left edge in `--p-surface-300` / `-600`, drawn as an inset shadow so it takes no width at any ledger width; an isotopologue line under a member keeps its own quiet recipe (`--text-sm`, muted, indented) beside the guide. Built by MAS-1339 in `lib/ledger/AssignmentLedger.vue` |
| Scope switch | a two-option `SelectButton` (*This sample*, *Whole batch*) at the left of the bar over the ledger, the ledger's count after it in the muted colour at `--text-sm` (the switch names the ledger, so the ledger has no title row of its own), then the scope's action (the run and *Assign sample*, or the batch's status, *Details* and *Assign batch*). The bar is one row at the default column widths from a 1280px window up: in a column of 560px or less the count is its number alone, the selected run's chips their icons where the selector lacks the room, and the batch's status is cut, then its mark alone, each whole on hover and for a screen reader (MAS-2017). *This sample* is disabled with no focused sample, its reason in a tooltip on the switch and as its description. Built by MAS-713 in `lib/panes/PaneBrowserMatch/PaneBrowserMatch.vue`; the scope is the tab store's `active` (`lib/ledger/scope.js`) |
| Sample strip | a 30px vertical tab on the second surface, the height of the main area at its left edge, a double chevron at its head, its text rotated to read upwards, bold count and the focused sample's name (or *N selected*, or *No sample selected*); a click expands the full sample table in place beside it, `clamp(20rem, 38%, 44rem)` wide, the chevron turned, and a second click folds it. Open or folded is kept in `localStorage` as `mascope-sample-strip`. Built by MAS-713 in `lib/panes/PaneBrowserSample/SampleStrip.vue` |
| Detail column | right of the ledger in a splitter of their own (`mascope-main-split`; until its divider is moved the ledger takes 42 % of it, between 520 and 1090px and never over half, `stores/ui/split.js`, MAS-158), a header line with the scope's icon and title at weight 700 (*Peak*, *Batch peak*) and the batch card's close at its right, then three rows in a vertical splitter (`detail-rows-split`): the inspector card, scrolling in its row; the sample spectrum; the time series, the batch chart in its place on *Whole batch* with batch peaks plotted, its cursor a dotted line in the focused-peak colour. No tabs. *Open match* puts the legacy Match view in place of the three rows, the header reading *Match* with *Back to the assignment*, a text button with a left arrow, at its right; until the match has loaded the column says *Opening the match*, and *No match to show* where it could not be read. Built by MAS-713 in `lib/panes/PaneDetail.vue` |
| Open match | the one way into the legacy Match view with peak assignment on, until MAS-1114 and MAS-1115: an entry of a target row's context menu (`lib/ledger/LedgerRowMenu.vue`, the ledger's first row menu), and a text button with the seal icon under the card's answer (`card/CardOpenMatch.vue`). It opens in the focused collection where that holds the row's ion, else the first of the batch's that does (`lib/matchCollections.js`, the peak browser's rule); a row whose ion no collection of the batch holds has no entry on a right-click, and the entry off with the reason from the row's "..." (MAS-157). Off on *Whole batch* with no sample focused, or where the focused sample names no ion of the batch peak, its reason in a tooltip and as its description. Built by MAS-713, decided in MAS-1772 |
| Inspector card | the answer: a listed name over the formula at `--text-lg` in `--font-mono`, the ion line at `--text-sm` in the muted colour, one wrapping row of chips (tier, level, verdict) and a *tier rules provisional* caption; then the Why box, a hairline-bordered box titled for the tier at weight 700, an 8px evidence bar on `--p-content-hover-background` with 2px band markers in the text colour, the product line in `--font-mono`, and one line per reason, holding-back reasons first in `--state-warning` and supporting ones in `--state-success`; then the four tiles, a two-column grid of boxes on `--p-content-hover-background`, each titled in the section label's recipe (uppercase `--text-sm` at weight 500 with `0.08em` letter spacing in the muted colour) over a `--font-mono` value at weight 700 and a muted `--text-sm` caption, a tile of two readings as two lines of value and label, one column under a 340px container; folded sections behind a caret and a one-line summary; the verdict bar sticky at the foot on the card's own ground. Its states sit under the answer: a run notice, a lock and a line in `--state-info` (a decoy's in `--state-warning`), and on a sample with no run of its own a note in `--state-info` with *Assign sample* beside it, while each part a run fills says so in a muted `--text-sm` line where it would be (MAS-1297). Opened from the batch ledger, a `--text-sm` line under the chips names the batch's reading first: *Batch:*, the consensus formula in `--font-mono`, the consensus tier as the ledger's tier chip, and *in N samples, X% of their formulas agree*; then, in the muted colour, the sample shown (*Showing sample A, the brightest.*) and whether it agrees (*This sample agrees.*, *This sample's run reads* and its formula in `--font-mono`, *reads no formula on this peak*, or *The batch's consensus is not settled.*), with *Other samples* as a text button at its end. A sample that reads another formula is a state, never a warning: no `--state-*` colour. The agreement is left out wherever the card shows the batch ledger's row: on a sample with no run of its own, whose note says what the card shows, and on one read on the ledger by choice, under the ledger's notice (MAS-1314). *Open the batch peak*, a text button after *Other samples*, opens the card's batch scope. **The batch scope** (MAS-1321) is the same frame, answer, run notice and Why box on a batch peak's model. Its firmness line sits where the batch line would, at `--text-sm`: *in N of M samples, X of the Y agree*, then what the others read in the muted colour with each formula in `--font-mono`, then a line for a consensus that is not settled. Under the answer comes the level popover's content at the card's width, then the samples strip. The strip is 3.2rem high over a hairline baseline: one slot per sample in acquisition order, 3px or wider and at most 1.5rem, scrolling where they do not fit. A slot holds a bar as high as the sample's share of the brightest intensity, or stays empty as a gap. A bar takes its tier's colour: `--state-success`, `--state-warning`, the muted colour for below, a 40 % tint of it for unassigned, since an outline fills a bar that narrow, and `--role-reagent` for a role. Where the consensus is not settled the colours are series and not states, so the first formula takes the accent, the second `--state-info`, and neither the tint. A muted `--text-sm` line under the bars counts the samples over a legend of the colours drawn. It gives way, in the same space, to what the bar under the pointer or the focus is, in place of a tooltip on each. The strip is one Tab stop, a toolbar the arrow keys step through. The Why box adds the batch's holding-back readings, each as its badge and its line in `--state-warning`, and a plain sentence for where the tier comes from. Under it, three folded sections in the sample card's recipe (MAS-1322): *Across the batch*, each reading as its quiet badge beside its name at weight 500 and its whole reading at `--text-sm`, with a text button in `--p-primary-color` naming the group a reading spans, which opens the batch ledger's lens; *What the batch decided*, one row per batch stage that changed members, its count right-aligned in the muted colour, the row narrowing *Members* outlined in `--p-primary-color` while it does, and a muted line where a pin's changes go uncounted; *Members*, a `--text-sm` table with no outer border and a hairline between rows, in acquisition order, its header in the muted colour at weight 500, the formula in `--font-mono` after a muted *other:* where it is not the consensus (a state, no `--state-*` colour), and a muted pencil where the batch changed the member, scrolling sideways in a narrow column. The batch verdict bar is the sample bar's frame, sticky at the foot: the verdict badge and a muted *at batch level*, or *No batch-level verdict*, with *Judge the batch peak* (a secondary button) or *Change* (a text button) at its right, which opens the batch ledger's verdict form in a popover; a stale verdict outlined in `--state-warning` with its sentence under it, and the reason the bar is disabled under it with a lock, in the muted colour. Tab walks the sections after Why and the bar last. The card's heading takes the focus as it opens, and Escape gives it back to the row's m/z while the batch ledger lists the row, and is left to the ledger's lens otherwise. Closing the card does the same, or puts the focus on its tab. Built by MAS-1067 under `PanePeakAssign/card/` with three local sizes (`--card-text-lg`, `--card-text-base`, `--card-text-sm`), which are the tokens of section 1 under the card's names since MAS-160 |

## 10. Departures from the brand guidelines

Each is a measured choice, recorded so that nobody re-derives it and so that
the guide can be amended; the figures come from the PRs that made them
(the accent and state alignment of September 2026, and the dark-accent
damping that followed it) or from this note's own reading of the code.

| # | The guide says | Mascope does | Why |
|---|---|---|---|
| 1 | Body 16px, captions 12px, code labels 11px | Base 13px, small 11px, large 15px | A data UI shows a thousand ledger rows at once; the guide's scale is the website's. The 11px floor is kept. |
| 2 | Neutrals are the Grey 050 to 900 ramp; do not invent greys | Generated off-white and charcoal sweeps | Eight of ten steps agree within dE 2; adopting the ramp recolours every surface in both themes and waits for its own swatches and sign-off. |
| 3 | Charts follow the five-series palette in order | Glasbey for many-category charts; the five series where a chart has five or fewer | Dozens of simultaneous categories cannot be told apart with five colours. |
| 4 | An 8px spacing scale with 24px card padding | 4/8/16/24px, the 4px half step inside tags and between icon and label; 1px beside the cells of a ledger at its narrowest | Dense tables need the half step, and a ledger in a 1280px window fits only with the 1px step (section 4); everything else lands on the guide's steps. |
| 5 | Safety Orange `#FF6700` is the accent on dark | The damped sweep of the same hue, `#dd743b` | Full-chroma orange over a whole interface on near-black tires over a session; damping at a fixed lightness is contrast-neutral (5.4:1 either way). dE 8 from Safety Orange is the cost. |

Two more things are not departures but gaps in the guide, fed back with the
September alignment: it has no product-UI row in its Themes table (its dark
theme is scoped to web and social, its light theme to print and decks), and
its semantic states were never contrast-checked against the themes' grounds.

## 11. Using this note in a PR

Before a frontend PR is opened, its author checks: every colour comes from a
token in section 3 or a PrimeVue severity; every font size is one of the four
tokens; an icon-only button has label, `aria-label` and tooltip; a disabled
control says why; an empty list is a `BaseEmptyState`; a new toast type has a
title in the table; a new chip, tag or badge is one of the three kinds in
section 8; a departure from the brand guide is a row in section 10 with its
measurement; and a visual decision not covered here is added to this page in
the same PR. The review bot's findings on these points are answered by pointing
at the section, or by amending it.

**The literal counter.** `tests/unit/style-literals.spec.js` holds each file's
font-size and spacing literals (sections 1 and 4) to its entry in
`tests/unit/style-literals.baseline.json`:

- A new size or spacing uses a token. One that no token covers is a line in
  this note first, with the token it adds.
- A PR that lowers a count runs `npm run style:baseline` in `server/frontend`
  and commits the baseline with the change. The fall is then on record and
  cannot be spent on a new literal later.
- A PR never raises a total. The command refuses, writes nothing and exits
  non-zero when either total would rise; a rename or a split, which moves
  counts between files, goes through.
- A baseline edited upward by hand is a review finding.
