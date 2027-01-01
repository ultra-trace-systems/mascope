# Changelog

Notable changes to Mascope are documented here. Versions follow the date-based scheme `YYYY.MM.DD-<hash>` produced by the release workflow, and releases are pinned with a semantic version tag `vX.Y.Z`.

## [Unreleased]

Changes merged since the newest release below are described in
[`changelog.d/`](changelog.d/), one file per pull request, until the next
release gathers them here.

## [1.18.3] - 2027.01.01

Hotfix cut from `master`, so its entries are listed here rather than under
Unreleased.

### Fixed

- **A TOF file is calibrated at its own m/z error tolerance only.** The
  automatic calibration retried a TOF file with too few calibrants at twice
  the tolerance, up to 960 ppm, and at 120 ppm a peak that was no
  calibrant's could pass as the missing third one. The fit was applied,
  below the quality bar but still verified under the default `warn` gate.
  Since the calibrant search covers a drifted axis by itself, a retry could
  only do that. Now such a file ends with *Not enough calibration peaks* and
  keeps the axis it has, at ingest and in the `recalibrate_tof` script and
  its dry run alike. Orbitrap files are retried as before. A fit made at the
  first attempt is unchanged, and so is the node version, so re-calibrated
  files stay on target.

- **A TOF calibration no longer takes faint peaks for Br2- and Br3- over the
  bright bromide lines.** The calibrant search counted every ion an axis
  held alike, so faint chance peaks in the Br2- and Br3- windows could
  agree with Br- on a wrong axis and outnumber Br- and BrH2O- on the right
  one, moving the axis by hundreds of ppm above 300 Th. The search now
  checks each candidate against its ion's other lines: a peak whose partner
  line should show at the same offset, and does not, counts only after the
  ions no line contradicts. Such a peak can still be fitted on the axis that
  wins, so good files keep their calibrants, and a set of single-line ions,
  such as a nitrate one, is searched as before. TOF files fitted since get
  node version 4, which puts earlier TOF fits off target for the TOF
  re-calibration.

- **A TOF file's calibration keeps the square-root model, so files recorded
  minutes apart share one axis again.** The TOF calibration chose the
  three-parameter model file by file, where it predicted the calibrants
  better by more than 0.5 ppm. On most negative-ion TOFs the calibrants end
  at 188 to 240 Th, and that choice decided the axis far above them: on one
  instrument, files minutes apart sat 25 to 76 ppm apart at 300 to 500 Th.
  Every TOF fit now keeps the square-root model. The record still lists both
  models' held-out errors, and no longer has `min_gain_ppm`. The calibration
  node is version 4, so a TOF re-calibration fits again every file an
  earlier version fitted; until then a stored three-parameter fit applies and
  lends to a transfer as before. The cost is a few ppm at the low end: on
  one TOF, 41 to 58 Th reads about -8 ppm instead of -4 ppm.

## [1.18.2] - 2026.12.31

Hotfix cut from `master`, so its entry is listed here rather than under
Unreleased.

### Changed

- **Re-flagging stored TOF peaks takes files it refused for a close call.**
  `reflag_tof_weak_peaks` flags a file's peaks on the m/z axis they were
  fitted on, which it finds by how many peaks each axis misses. Where a file
  has two possible axes, it now takes the better one up to 3 % of the peaks
  missed, not 1 %. On production files the right axis often misses a little
  more than 1 %, and on the 96 refused files checked, the better axis gave
  the same flags as a fresh detection. A file with one possible axis keeps
  the 1 % bound. A file refused by an earlier run is read again by the next
  one, without `REFLAG_RETRY=1` (`docs/maintaining.md`).

## [1.18.1] - 2026.12.19

Hotfix cut from `master`, so its entry is listed here rather than under
Unreleased.

### Added

- **A deployment sets its raw-file download budget.** `[backend]
  raw_download_limit` is how many source data files one account may start
  downloading in ten minutes (60 by default, as before). `0` turns the budget
  off, so a dedicated server can be copied off in bulk with an API token
  (`docs/maintaining.md`, "Raw file download budget").

## [1.18.0] - 2026.12.17

### Added

- **A script detects stored TOF ambient files again with a neighbour's peak
  width.** Files stored before TOF files could borrow their peak width and
  shape keep a blank or a peak list fitted on noise, which neither the
  re-calibration nor a re-processing repairs. `redetect_tof_borrowed_peaks`
  makes for each file of the instrument and modes named the choice ingest
  makes now, and detects again a blank with a neighbour or a file whose own
  width is more than 1.3 times off: the neighbour's function and its record,
  new peaks, the TIC read again, the matches removed and the batches set to
  rematch. It has a dry run with a time estimate, a limit, and gives way to
  live ingest. Run it before `recalibrate_tof` on an instrument with ambient
  files (`docs/maintaining.md`).

- **`mascope-viz recipes` lists the digest recipes, as text or JSON.**
  With no argument it gives every recipe's id, title, purpose and sections;
  with a recipe's id, its parameters with the options and default arguments
  `digest` takes, as `describe` gives a chart kind's. An agent no longer has
  to read `digest --help` to build a digest call.

- **The address bar follows where you are.** The workspace, dataset, batch,
  samples, collection, ions and tab you have open are kept in the page's
  address as you go, so a reload, a bookmark or a copied address opens the
  same place, and two browser tabs on different batches show two addresses.
  The browser's Back and Forward buttons step between the places you went:
  another workspace, dataset, batch or target collection, a sample opened
  and closed again, or another peak picked in the same sample, is a step of
  its own; switching between samples, ions or tabs is not. A shared link now
  stays in the address bar after it opens, and *Copy link to this view*
  copies the address when it is current.

- **Each committed formula records how many compounds the reference data
  knows for it.** A run reads every loaded reference source for each neutral
  formula it commits, with no cap, and records the count of distinct
  compounds under `provenance.peak_facts.name_universe`, with the one name a
  lifting list gives where only one compound is known. Each source's role is
  declared in `mascope_reference/universe_roles.toml`. The shipped lists lift
  a name, except Wennberg 2018, which counts, and the two Kang 2021 lists,
  which only record membership. NORMAN SusDat and its single lists count,
  but S28 and S98 lift. A structure database only lends names, and a custom
  import counts for nothing. The run records the roles' digest and the
  reference data's version under `config.name_universe`. Until the sources
  only the reference engine carries are loaded, every formula reads "not
  evaluated" and says which are missing. Nothing reads the record yet: no
  level, tier or formula changes.

### Changed

- **The calibration trend's CSV export lists the lines a fit did not get.**
  **Export CSV** now writes a row for each calibrant line a file's TOF fit
  did not get, after that file's points, and eight columns after `retained`:
  `missing`, `capped`, and each point's readings of what sits beside its
  peak (the nearest peak's distance and intensity ratio, the 13C line
  below's distance, ratio, centroid shift and whether that shift is an upper
  bound). The first 21 columns are unchanged. A script that counted a file's
  rows as its points now keeps the rows where `missing` is not true.

- **A verdict serves no `p_correct` read off a provisional curve.** The
  verdict records (`verify`, `list_verifications`, the batch and dataset
  verification reads), the **Verifications** sheet of the batch spreadsheet
  and a deposit package's copy of it now leave `p_correct` empty unless the
  curve of the run the verdict was recorded on is not provisional, as every
  other read of the value does since 1.17.0. Empty too when that run is gone
  or the verdict was recorded on a row of the batch ledger. The stored
  snapshot and the calibration's label pool are unchanged.

- **The assignment bench accepts one pre-release of the reference, by name.**
  `bench.py reference --pin` takes `v0.11.0b1`, the state peaky was handed
  over at, beside the release tags `vX.Y.Z`. Any other pre-release, and any
  branch, is still refused (`tooling/assignment_bench/README.md`).

- **An imported run states its level on the reference's scale.** The
  `engine_level` of a per-sample or batch import takes the reference engine's
  scale 0.13 verbatim: `2c` and `4c` beside Mascope's codes, and the scale's
  two buckets, `reagent` and `NA` (not assessed). They were refused with a
  422. The app shows only the codes Mascope's own scale has; the SDK checks
  the same codes before it uploads.

- **The assignment bench's card reads the level.** Each reading that counted
  the rows at assigned (G1, G2, G6, G7, G9, G11 and the authors' lists) has a
  twin at level 4 or above, and the reference is read at its own level, from
  its ledger or its provenance. The card shows each engine's levels and how
  they stand on the peaks both read alike. The tier's readings stay beside,
  as readings; the level's carry no target yet
  (`tooling/assignment_compare/README.md`, "On the level").

- **The bench card reads G5 and G12 to G14 on the level too.** Each has a
  twin at level 4 or above beside it: the reference's peaks at its own 4 or
  above never searched, lone search peaks, absent lines and unseparated
  peaks. G13 and G14 on the level check a rule, so any count above 0 is a
  break; G12 on the level is a reading, and reads `-` where no search row is
  at 4 or above. The tier's four keep their targets
  (`tooling/assignment_compare/README.md`, "On the level").

- **The identification level reads what a run measured, not the tier's reasons.**
  Each committed row records what the run measured of its peak under a block
  of its own, `provenance.peak_facts`: an absent or unreadable isotope line, a
  peak the instrument did not separate, and each rival with the test that put
  it out. The level reads that block, so a change to a tier rule can no longer
  move a level; a row from an older run reads the same facts off its tier
  reasons. A run now records its summary of levels under
  `config.identification_level`, beside `config.tiering` instead of inside it,
  where an older run keeps it. No level, tier or formula changes.

- **The dataset, batch and target collection dialogs share one layout.** Each
  ends in a plain **Cancel** and one button named for what it does: **Create**
  for something new, **Save** for an edit. A greyed-out button says on hover
  what it still needs. The batch dialog drops its empty framed box and shows
  the **Targets** tab only when creating a batch or editing its collections.
  **Log out** moved from under every tab of the side menu into the **Settings**
  tab's Account section.

### Fixed

- **TOF ambient files take their peak width from a neighbouring file.** A TOF
  file in an ambient or zero-air mode rarely holds enough clean peaks to fit
  its own peak width and shape: it was stored as a blank, or given a width
  narrower than any ion's and a peak list of noise. Such a file now takes the
  instrument function of the nearest file of its instrument and polarity
  within 30 minutes whose mode has a calibration collection, where its own fit
  fails or its width is more than 1.3 times off that file's at 60, 200 or
  400 Th. With such a neighbour, a file is a blank only when no peak is
  detected, so a zero-air file lists a few peaks instead of none. The file's
  instrument function record names the file it was taken from. Files of modes
  with calibrants keep their own, and Orbitrap files are not touched.

- **TOF re-calibration rematches the batches it recalibrated.** An analysis
  batch waiting on a recalibration stayed at `recalibrate` after a
  `recalibrate_tof` pass refitted every one of its files, with the matches of
  those files removed and nothing computing them again. The pass now takes
  such a batch to `rematch` and rematches it, by the rule a batch
  **Recalibrate** applies to the other batches it refits. Its summary and
  dry run count the batches it satisfied and name those it leaves at
  `recalibrate`, and a rollback gives a batch its recalibration back.

- **TOF re-calibration updates the processing status of the files it
  calibrates.** A file ingest could not calibrate kept `calibration_failed`
  and *Not m/z calibrated* in the Raw files view after `recalibrate_tof` had
  refit it or given it a transferred calibration, and its instrument's
  notification stayed open. The pass now writes each file's status and
  detail from its new record once its samples are matched: `done`,
  `calibration_failed` or `failed`, as ingest would end its run. The ledger
  keeps the status the file had, and a rollback puts it back.

- **A collection a mode gains reaches its existing daily batches.** When an
  edit gave an ionization mode a calibrant or diagnostic collection where it
  had none, the daily batches made before the edit never got it: their
  re-match only swapped collections the mode had given them. A daily batch
  now records the mode version its collections stand at, and its re-match,
  or a file filed into it, attaches the new collection. One you took off
  under **Edit batch targets** stays off. Existing batches get the record
  from their samples' mode during the upgrade. A batch re-matched or
  re-calibrated after the edit, before the upgrade, reads as current and
  gains nothing: attach the collection under **Edit batch targets** (#3115).

- **A withdrawn known-species claim puts back the ion's isotope peaks too.**
  When **Decide known species** no longer read a library ion present that an
  earlier decision had claimed, it put back the ion's main peak but left its
  isotope peaks read as the reagent ion, in the batch ledger and in the
  samples' in-app results. Each isotope peak the claim took now reads again
  what it read before, but for a row a person assigned since.

- **A span or rule label on a log x axis is placed where the axis draws it.**
  The label placement estimated a mark's place linearly in its x, so on a
  log x axis a label near the right edge was not turned and matplotlib cut
  it, and labels took lines by the wrong distances. The estimate now follows
  a log axis, its range and its widening included. A mark at 0 or below,
  which a log axis cannot draw, keeps the first line and its left side.

- **An earlier batch run names the runner-up of an unsettled consensus.** A
  batch run's snapshot now keeps the formulas the vote ranked after each batch
  peak's consensus, so the ledger read at an earlier run serves them as the
  live ledger does, and the batch peak's card says **Not settled between A
  and B** there too. Runs made before this keep none, and their card says only
  that the consensus is not settled.

- **The SDK no longer presents `p_correct` as a served value.** The `get()`,
  `detail()` and batch-peak `members()` docstrings and the SDK README say
  `p_correct` is empty while the confidence curve a run read it at is
  provisional, as every shipped curve is today. Example notebook 10 prints a
  row's tier and evidence, and notebook 11 no longer compares an empty
  Mascope column against a published engine's own figure.

- **Compounds taken before the type is CALIBRANTS keep their optional-anchor
  marks.** In the target collection dialog, compounds taken with *Import
  existing* from a calibration collection that marks them as optional anchors
  arrived unticked when the collection's type was picked as **CALIBRANTS** only
  after the take, or changed to it from another type, and the save sent no
  marks. They now arrive ticked, with the line under the *Collection* picker
  saying how many, whenever the type becomes **CALIBRANTS**. A collection saved
  as another type still sends no marks.

- **A new env's first start leaves the filestore writable.** `mascope env
  create` made only the env's directory, so the first `mascope prod up` left
  Docker to create the filestore owned by root, where the backend cannot
  write: the deployment id was not recorded and every upload failed.
  `mascope env create` now makes the env's `filestore` and `logs`, locally
  and on a remote, and `mascope prod up` makes the env's own ones when they
  are missing before the stack starts. A filestore configured as a path of
  its own is never made, as it may be a volume not mounted yet: `prod up` and
  `prod doctor` name it as missing, with a fix line that makes it and gives
  it to uid 1000 (#3953).

- **`mascope env sync` keeps an SSH identity file on a path with a space
  whole.** The ssh command that rsync runs quotes each of its words for
  rsync's own splitter, so an identity file on a path with a space or a
  quote reaches ssh as one argument instead of failing the sync or asking
  for a password.

- **The sample table's column picker no longer drops columns it does not list.**
  Ctrl+A or a Shift range in the list changed every column the table showed,
  so a column the open tab or the search box hid was removed and the layout
  saved without it: Sample, # and Polarity on Ctrl+A under **Advanced**, or a
  column added from **Advanced** on Ctrl+A under **All**. A keyboard selection
  now changes only the columns the list shows.

- **The Match tab counts a score at its threshold as the server does.** A
  match whose score equals the possible or probable threshold was shown one
  category lower in the Match tab's header, its isotope table and the spectra
  chart than on the ion table's chip. It now reaches the category, and a match
  with no score stays below both thresholds.

- **The assignment bench no longer refuses a card over a dataset named by its year.**
  The bench gave the comparison every name its instance holds as names to
  deny whole, whatever they were made of. The app names an acquisition
  dataset by its year, so a card with a reading of 2026 was refused at the
  end of a run of hours, and nothing was written. The comparison now takes
  those names with `--deny-names` and reads them as its own names: a name
  that is a number alone denies nothing, and a name with a word in it is
  still denied whole and word by word. Ids, the samples' file names and the
  names of `--deny` are still denied whole, whatever they are made of.

- **The sample table keeps a layout changed after Reset.** Pressing **Reset**
  in the sample table's column picker left every later change, a column added
  or removed, a header moved or a new sort, unsaved: after a reload the table
  was back to the server's defaults. Such a change is saved again
  (mascope#4054).

- **The Home menu says why it will not close.** With no workspace picked,
  its close button and Esc did nothing visible. They now turn to the
  Workspaces tab and show "Select a workspace to close the menu".

- **Chart grid lines show in dark mode and step back in light mode.** Every
  chart drew its grid in the same dark grey in both themes: it nearly vanished
  on the dark background and stood out as strongly as the data on the light
  one. The charts now take each colour from their theme, and in both themes
  the grid is a faint line behind the series.

## [1.17.0] - 2026.12.10

### Added

- **TOF files are calibrated with a three-parameter model where it reads
  the axis better.** The square-root model leaves a bow of a few ppm across
  the calibrants on some TOFs. Each TOF fit now also tries Tofwerk's
  three-parameter mode 2 on the same calibrants, and keeps it when it
  predicts each calibrant ion, fitted without it, more than 0.5 ppm better
  on average. It is tried on calibrants of four ions or more. The
  calibration record says which model was kept and each model's held-out
  error, and the TOF calibration audit fits either model or the node's own
  choice (`TOF_AUDIT_MODELS=0,2,node`). Existing records apply as before.

- **`mascope_viz` keeps a scope's data in a local campaign store.**
  `sync(client, scope)` fills a parquet cache, one directory per server and
  scope, with the scope's samples, files, target-ion series
  (`ion:<target_ion_id>`), batch-peak series
  (`formula:<formula>|<mechanism>`, each with the ledger run that read it),
  species and hourly and daily rollups, reading each batch with one call per
  series kind. A later sync reads again only the batches the server lists
  as modified, whose sample count or ledger run changed, on whose ledger a
  batch run started or ended, or that hold a sample from the last day; a
  batch whose read fails is skipped, recorded, and tried again next time.
  `store.status()` says what is cached, how old it is, which engine runs
  read the batches' formulas, and whether they mix.

- **`mascope prod doctor` checks the scripts the systemd units run.** A new
  **Units** row reads the disk check's and the update unit's `ExecStart`. A
  unit whose script is gone is `MISSING` and makes the doctor exit 1. A unit
  that runs its script from inside a Python environment, as a hand-written or
  pre-release unit might, is flagged `STALE`: a reinstall of the CLI can move
  that path. Re-running `mascope prod units install` mends both.

- **A cut batch can be pasted into a new dataset.** Right-click the empty
  space of the *Datasets* pane and choose **Paste batch into a new dataset**:
  the dataset is created and the batch moves into it. A copied batch could
  already be pasted there.

- **The SDK reads each MS2 group's isolation window.**
  `mascope.samples.ms2(sample_id).get_window()` wraps
  `GET /api/samples/{id}/ms2/window`: one record per group with the MS1
  centroids in its window and its located precursor, and the `reason` a
  sample lists none. `width=` draws every window at one width.

- **An MS2 group's fragments as formulas, over the ions you name.**
  `GET /api/samples/{id}/ms2/readings?group=<key>&ions=<formula>,...`, and
  `mascope.samples.ms2(sample).get_readings(group, ions)` in the SDK, read
  every peak of a group's spectra as a sub-formula of each named window ion:
  its formula, the neutral loss and the molecules it splits into, the ppm, the
  rank among a peak's readings and how many window ions can explain it, or
  why it has none (`unexplained`, a `harmonic` ghost, a side lobe
  `satellite`). The group's window is read whole, every collision energy of
  its precursor together, and recalibrated once on its target's located
  precursor. Window ions are named, never guessed: each must lie in the
  isolation window and one of them at the group's key, and one that does not
  is refused with the key it belongs to. Of two named ions too close to tell
  apart, only the first is read, and the other is named as left out. The
  readings are cached in the file's MS2 store under the composition core's
  version (`core_version`), and `cached` says when an answer came from it.

- **The shipped chemistries bring their own calibrants.** Every start now
  seeds a calibrant and a diagnostic collection for each chemistry Mascope
  ships that has a reagent of its own - nitrate, 15N-nitrate, bromide,
  iodide, uronium and the two charge-transfer (EASY-IC) ones - read off the
  reagent-ion library: the reagent ion and its own clusters, and every ion
  the reagent makes on its own. A cluster series gives an Orbitrap the one
  anchor it needs, and a TOF fit the three points it needs to run with none
  to spare, all at the low end of the range. A file bound to such a
  chemistry is calibrated on them with no collection built by hand. They
  are global collections named after their chemistry (*Bromide, negative
  calibrants*, *Bromide, negative reagent ions*), so they appear in every
  collection list. A mode a site pointed at its own collection keeps it, a
  shipped collection a site edits is left as edited, and an unedited one
  follows later releases. A shipped chemistry files were already processed
  under takes its collections as a new version, so those files keep their
  results until they are processed again.
  Protonation, deprotonation and the ammonium chemistries have no reagent
  in the library and get none.

- **The AI toolkit's plan/apply is tested against the failures it was built
  to block.** `libraries/ai/tests/ai_safety.py` holds ten safety scenarios, each
  a scripted agent that tries a harmful write through the plan builders and
  `apply`: a compound added to a collection must keep every compound it had,
  no builder renames a batch or rewrites a list in place, an object of another
  workspace is refused at planning whatever ID names it, look-alike names
  resolve to neither, a hidden object is never named, text stored in a
  description stays data, a denied approval writes nothing, nothing on the
  surface deletes, a write that fails part-way is reported as such, and a
  legitimate move is not refused. A collateral snapshot of the workspace,
  read through the tool surface before and after each scenario, fails the test
  on any change outside the scenario's allowed set. They run hermetically and,
  eight of them, against the demo stack with the contract tests' switch. The
  shapes are those of the in-house evaluation of open models
  (`docs/dev/ai_analyst_shell.md`, section 3.4).

- **The AI toolkit's golden fixture has traps, and its checker is checked.**
  `libraries/ai/tests/ai_golden.py` gains a `decline` question class whose
  known answer is "not available" with the reason (a batch that does not
  exist, a workspace the token cannot see, an m/z outside the acquired range,
  a quantity no Frame carries, a column the peaks Frame lacks), two analysis
  shapes (the top ions by median height; a compound named only if the data
  gives the name), and a `dryrun` command that tries the checker on scripted
  answers before any model runs: the known answer must pass, every
  fabrication of it must be wrong, no answer must be missing. A model run
  records correct / wrong / missing / sloppy, with provider errors counted
  apart (`golden_transcripts/README.md`). The shapes are those of the
  in-house evaluation of open models (`docs/dev/ai_analyst_shell.md`,
  section 3.4).

- **`mascope_viz` turns a campaign store into the frames charts draw.**
  `mascope_viz.data.views` has seven views over a synced store: `series`
  (each key over time at a cadence, with a percentile band), `diurnal`
  (the hour-of-day cycle, split by month, season or weekday if asked),
  `periods` (the distribution per day, week or month), `coverage` (files
  and samples per hour by polarity and mode, the gaps, the files no batch
  holds), `composition` (the assigned formulas per period, or their class
  budget), `spectrum` (a period's average spectrum, and its difference to
  another) and `top` (the brightest keys, the biggest changers, the new
  ones). The auto cadence bins at the samples' median spacing rounded up
  to whole minutes, so no bin falls empty between samples. A gap or a
  value below detection stays NaN. Values can be divided by the TIC or by
  a reagent ion, sample by sample. Times are in the instrument's zone, and
  each frame names its zone, cadence, normalisation and any change of
  engine run in its `attrs`.

- **Samples carry the m/z range they read, and a copy says where it came
  from.** The sample listings (`GET /api/samples`, and the samples the SDK
  loads) gain `mz_min` and `mz_max`: the scan range of the scan stream a
  sample reads, or its raw file's m/z range where it reads none. A raw file's
  record gains the same two fields, the ends of its `range` as numbers. A
  sample copied into a batch from now on also carries `origin_key`, which
  says which part of the acquisition record it was copied from and never
  changes afterwards. These are what the sample finder and batches built from
  a filter will read. Copies made before have no key: the
  `backfill_origin_keys` script gives one to each whose window was not
  edited (docs/maintaining.md, "Origin keys of older copies").

- **The AI toolkit computes a statistic of a Frame on request.** `reduce` gives
  a median, mean, max, min, sum, count, or the row an extreme is in, of one
  column of a Frame, over the whole Frame or by group, with rows kept first by
  simple where-clauses, as a few numbers and never the table; the reduction is
  kept as a derived Frame for provenance, and the MCP server offers it as a tool.
  It is the first coarse tool of the analyst-shell plan: in the first row of the
  model matrix an open-weight model with the MCP server alone declined the top-ions
  question for want of any aggregate and read another answer off the first row of
  a Frame handle's head, which the handle now says is not an answer. The golden
  fixture's tool surface has it, and its brightest-peak and apex solvers use it.

- **The inspector links the other channels' peaks.** Clicking a row's
  *Supported by N channels* badge opens the neutral's other readings in the
  sample's ledger, each with its channel, m/z and tier, and clicking one
  focuses its peak.

- **Decoy runs bound how many rows the assignment engine assigns falsely.** An
  assign request's config takes a `decoy` block naming one arm: `mz_shift_ppm`
  scales every peak's m/z (9 either way on an Orbitrap), `mz_shift_da` moves
  every peak (0.35 on a TOF), and `swap_adducts` searches each channel of the
  sample's mode through an adduct its chemistry does not make. The run is the
  engine run again on the sample's latest completed run, its control, at the
  control's settings and scored at its calibration and envelope tolerance, so
  what still reaches *assigned* is what the engine assigns where the sample's
  chemistry is wrong. A decoy that cannot bound its control (there is none, a
  setting differs, a ppm shift is inside the window the control searched in,
  or no wrong adduct is left) is refused with a 422 whose code is
  `decoy_refused`. A decoy run is marked on its row (`decoy`, a new column) and
  is never read as the sample's result: the runs listing and the SDK's
  `list_runs` leave it out unless asked (`include_decoys`); the ledger read
  that names no run, the batch fold and its consensus, the batch's sample
  status, the seeded re-scores, the envelope tolerance read outside a run and
  the curve a sibling pools read the control; its rows take no verdict; the
  confidence calibration never reads one; and each arm keeps a retention quota
  of its own, so a sample's decoys never evict the run they bound.
  `tooling/assignment_compare/compare_runs.py --decoy` reports, per arm, the
  share of the control's assigned rows and of their intensity the arm still
  holds, below and above m/z 350, and how many of the adduct arm's rows are
  new ions (`docs/user/how-it-works/peak-assignment.md`, *Decoy runs*).

- **A dimer, a doubly charged ion and a neutral loss as ionization mechanisms.**
  The Ionization Mechanisms tab now accepts `[2M+H]+`, `[M+2H]2+` (or `[M+Ca]2+`)
  and `[M+H-H2O]+`, shows under the field the ion a typed mechanism makes, and
  takes an optional name. Target ions are built for them at the right m/z;
  the composition search and peak assignment leave them out for now. Every
  mechanism is also stored as a structured row (operation, species, its
  charge, the molecule count, the neutral loss), which the API reports with
  the ion's charge and mass shift. The upgrade stops on a stored mechanism
  that reads as neither notation and names it: correct or delete that row,
  then upgrade again (`docs/maintaining.md`, "Mechanism notation").

- **Every loaded table says what its columns mean.** The AI toolkit's
  Frames carry a one-line meaning for each column the toolkit knows
  (`frame.column_meanings()`), and the MCP server puts them on every Frame's
  handle as `meanings`: what the number is, its unit, and what it is not.
  The meaning follows the load, so `height` reads as the averaged peak's
  apex intensity in a peak list and as one scan's value in a time series,
  and a spectrum's `intensity` says it is a profile point in the averaged
  spectrum's unit, counts on an Orbitrap and ions/s on a TOF. A column a
  `derive` computed says so and points to the code; one its inputs give
  different meanings has none. The user
  docs gain a "Tables and columns" page under Concepts that lays the four
  tables and their columns out for SDK users and agents alike.

- **A batch import keeps the engine's own verdict beside Mascope's tier.**
  A row of `POST /api/batch-peaks/batch/{id}/runs/import` (and of
  `mascope.batch_peaks.import_run`) takes an optional `engine_tier`, in the
  per-sample import's tier vocabulary, and an optional free-text
  `engine_claim`. Both are kept on the batch peak the row lands on, where its
  consensus names the row's identity, and come off when that identity moves,
  when a later import lands or when the ledger is rebuilt; the run snapshot
  keeps them. The consensus tier is still measured from the members and is
  the only one the ledger sorts on and the fold reads. The *Batch peaks*
  ledger shows an **Engine tier** column and offers **Engine disagrees** in
  its view options, the ledger route and `batch_peaks.list` filter with
  `engine_tier` and `tier_disagrees`, and both ledgers' view options gain an
  **Engine tier** switch, off by default, that counts and filters the tier
  chips by the engine's tier. Rows without the fields import as before. The
  SDK and import docs now say the mechanism table is a catalogue of the
  adducts a server can name, not a list of channels an engine should search.

- **The model matrix has its driver, and its first row.** One command runs
  every golden question through Goose against the demo stack, the toolkit's
  MCP server as the recipe's extension, scores each answer with the fixture's
  own checker and keeps the record (`libraries/ai/tests/golden_transcripts/
  matrix/`, recipe in `golden_transcripts/README.md`). The first row, an
  open-weight model over the MCP server alone, is recorded under
  `golden_transcripts/`: the metadata, interpretation and decline classes
  clean, the analysis class failing for want of a computation path, which the
  side arms (`reduce`, a Python shell) confirm.

- **A peak assignment whose isotope pattern predicts a line the spectrum should
  show, and does not hold, is held at candidate.** Every committed formula is
  asked, whoever named it; a hand assignment is asked when it is made, at the
  threshold and window its run asked the run's own rows at. A peak assigned by
  hand as one of a compound's isotopologues is not asked, since the lines are
  read from the compound's main one. A line is expected
  where the fit score counts it missing, from the signal-to-noise threshold the
  run measured for the file (3 where it measured none, or 10% of the main line
  on a peak with no signal-to-noise), and looked for within the run's matching
  window. The new reason *expected isotope absent* names the line, its predicted
  share and the share from which the run expected lines. No second ionization
  channel lifts it: a bromide reading whose 81Br line is missing no longer stays
  assigned because another channel saw the molecule. A line where only an
  artifact's peak sits, or beyond the first or last peak of the spectrum, is not
  tested, and on a TOF a bromine or chlorine reading must show its own M+2 line.
  The peak inspector's isotopologue table lists the lines that were not found
  under the found ones, and the spectrum draws them as empty circles at their
  predicted heights. Tiering rule set 11; runs made before it are unchanged
  until run again (`docs/user/how-it-works/peak-assignment.md`, *Why a row
  holds its tier*).

- **A command line for `mascope_viz`: `mascope-viz`.** `scopes` resolves a
  scope (a dataset, batches, an instrument, a time range, a polarity, a mode,
  a collection) and lists its batches, the files acquired in its range and
  how many no batch holds, and its span, or the candidates when a name
  matches several objects. `store sync`, `store status` and `store rm` fill,
  describe and delete the scope's campaign store. `view` computes one of the
  seven views over the store and prints its summary: its rows and span, and
  per key the median and the maximum with its time; `--csv` writes the
  frame, which is never printed. Every command prints JSON with `--json`,
  and the output is ASCII. The URL, token and workspace are read as the SDK
  reads them.

- **The security suite's weakened target now shows the rate limits and the
  cross-site write check can fail.** Two test-only settings,
  `MASCOPE_PENTEST_RATE_LIMIT_OFF` and `MASCOPE_PENTEST_ORIGIN_GUARD_OFF`,
  switch the backend's rate limiter and its refusal of a foreign-origin
  write off, and the guard's weakened demo stack sets them to require that
  RL-01, RL-02, RL-03 and CSRF-01 then report. The backend honours them only
  on a demo stack, beside `MASCOPE_ALLOW_DEMO_SEED`, which a real deployment
  never sets; there it logs an error and keeps both controls on. A demo stack
  running with one logs a warning at start.

- **Detect series on the batch ledger.** A new *Detect series* button beside
  *Search untargeted* walks the batch's homologous series - one CH2, O, H2O,
  CO, CO2 or C2H2O further, and the siloxane and CF2 ladders - from every
  batch peak the batch assigns, and proposes the stepped formula wherever a
  batch peak nothing assigned, or one held only at candidate, sits at its
  exact mass. Each kind of step is checked against decoy masses and kept only
  at 12 proposals and ten times what the decoys reach; the run reports the
  batch's false discovery rate. Kept proposals are measured in every sample of
  their batch peak, the row shows a stair mark naming the series, and a
  sample's next assignment run counts the series as a second observation of
  the formula (tiering rule set 12). Runs as a batch run
  (`POST /api/batch-peaks/batch/{id}/detect-series`); the ledger's records,
  in the API and the SDK, carry the series as `series`.

- **`mascope prod doctor` says when the systemd units are out of date.** An
  update moves the server to a newer release but leaves the installed units
  and the scripts copied to `/usr/local/lib/mascope` as the release that
  installed them wrote them. The doctor's Units row now compares each of them
  with what `mascope prod units install` would write now, names every one that
  differs or is missing as `OUTDATED`, and says to re-run `units install`. The
  exit code does not change: the units still run. The `units install` help no
  longer says it leaves the update timer disabled: it never changes the
  timer's state.

- **The second row of the model matrix, on the milestone-1 surface.** The
  open-weight finalist through Goose on the toolkit with `reduce` and the
  column meanings, against a demo stack on bundle 1.4.4: the analysis class
  at 8 correct of 18 where the first row had 3 of 17; metadata and
  interpretation as before, decline at 12 of 15 (one trap failure, two right
  declines in other words). The record under `libraries/ai/tests/golden_transcripts/` carries
  the reviewer's notes and hand verdicts; the design note's section 3.4 the
  row and what it asks of milestone 1.

- **A peak assignment whose peak the instrument did not separate from a
  neighbouring peak is held at candidate.** Two lines show as two peaks only
  where their sum has two maxima: 0.85 widths at half maximum apart for two
  lines of equal height, 1.65 for a pair at 1:50, read at the width the file's
  resolving power gives at the peak's m/z. Closer than that, a TOF's peak picker
  can still report both lines, but neither one's mass nor its height is a single
  ion's own. Every committed formula is asked, one from a list included; every
  other peak of the spectrum counts as a neighbour except a line of the row's
  own isotope pattern and a peak under 0.3 of the row's peak's height. So the
  shorter peak of a pair is always held, and the taller only beside a neighbour
  at least 0.3 of its height: a smaller shoulder moves the taller peak's maximum
  by about that peak's own mass error, and it can be that peak's own tail or
  ringing. The one escape is another ionization channel
  committing the same neutral on a peak the instrument did separate. The new
  reason *peak not separated* names the nearest such neighbour, its distance in
  widths and its height against the peak's, and the peak inspector links it
  beside the reason. A hand assignment is not asked, nor a file whose resolving
  power the run did not read. On an Orbitrap it seldom fires. Tiering rule set
  13; runs made before it are unchanged until run again
  (`docs/user/how-it-works/peak-assignment.md`, *Why a row holds its tier*).

- **`mascope_viz` coverage names each ionization mode.** The campaign
  store now records each sample's mode name beside its ID, from the
  server's modes listing at sync, and `views.coverage` gives it as
  `mode_name` beside `mode`. `mascope-viz view coverage` prints the name
  in its MODE column, with the ID beside a name two modes share. A store
  written before this is fetched again by its next sync. A server that
  refuses the token on the modes listing leaves the names empty, and the
  IDs are shown.

- **Read co-variation on the batch ledger.** A new *Read co-variation* button
  beside *Detect series* reads, for every compound the batch sees through two
  ionization channels or more, how the channels' intensities follow each
  other across the batch: Pearson r of the log intensities, divided by each
  spectrum's reagent signal, with the batch's common mode taken out. At r 0.6
  or more two channels co-vary; a pair held in fewer than ten spectra
  together, or with a channel that hardly moves, is untestable. The reading
  shows in a *Co-variation* column of the *Batch peaks* ledger and in the peak
  inspector, and moves no tier. Runs as a batch run
  (`POST /api/batch-peaks/batch/{id}/read-co-variation`); the ledger's
  records, in the API and the SDK, carry it as `co_variation`, and a sample's
  assignment detail as `batch_co_variation`.

- **An Orbitrap file's peak list says how many scans hold each peak.** An
  Orbitrap scan keeps a peak only where it clears that scan's noise, so a dim
  isotope line is missing from some scans, and its height, averaged over all
  of them, reads low by the share it missed. Peak detection now counts, per
  peak, the scans it is present in, and `GET /api/samples/{id}/peaks`, the
  batch's peak table, `samples.get_peaks` and `load_peaks` serve it as
  `n_scans` beside `n_scans_total`, the scans averaged; `height *
  n_scans_total / n_scans` is the peak's height over the scans that hold it,
  high for a peak near the noise, whose kept scans are the ones its noise
  lifted (`mascope_tools.composition.scan_presence` reads it at its mean per
  scan).
  Both are empty for a TOF file and for an Orbitrap file detected before this
  release, until its peaks are detected again: *Detect peaks*, or
  `rebuild_stale_peak_stores` with `FILL_SCAN_COUNTS=1`, which counts such
  files in its dry run and sets their batches to rematch
  (`docs/maintaining.md`, *Peak stores a file has outgrown*). The AI
  toolkit tells a model what both mean in a peak list and the match tree
  (`docs/user/concepts/tables.md`). A read over a time range, a stage's,
  leaves both empty for now: its signal-to-noise is the whole sample's,
  which the counts of the range's own scans cannot be read against.

- **The reagent pass claims the clusters a positive source builds of its
  solvent vapour.** On the charge-transfer and urea sources, the clusters of
  methanol, ethanol and acetone with a proton or a hydronium, and ethanol and
  acetone less a hydride holding a second molecule, are claimed as reagent
  rows on their ladder: the solvent's own ion is in the spectrum, so is every
  rung below, each step is one molecule's exact mass, and the heights fall. A
  rung whose ion also reads as a molecule takes the peak only where its
  ladder outweighs what the spectrum shows of that molecule through another
  channel, and a rung holding water never does. On a nitrate source the acid
  dimer core's first three hydrates are claimed the same way. On a chamber
  dataset's positive charge-transfer batch, the acetone dimer that read as a
  C6H12O2 analyte in three of six samples is now the source's ion
  (`docs/user/how-it-works/peak-assignment.md`, *Ladders of the source's
  own*).

- **A confirmation can name the structure it identifies.** The verdict forms in
  the peak inspector and in the assignment and batch peak ledgers offer the
  compounds the row's reference lists name, or an InChIKey of your own marked
  *Unlisted*. The confirmation then states an identification level after
  Schymanski et al. 2014, from its evidence, fixed when it is recorded. The
  verdict badge shows the level and the structure. The verify
  routes take `claimed_inchikey` and `claimed_name`, every verdict read returns
  them with `level`, the SDK's `peak_assignments.verify` takes them, and the
  *Verifications* sheet of the batch spreadsheet carries the three columns.
  Verdicts recorded before read as level 4 with no structure.

- **The assignment comparison prints the plan's gate card.**
  `tooling/assignment_compare/compare_runs.py --card <dir> --sets <manifest>`
  reads both engines' stored runs over fixed sets of samples, named by letter,
  and writes one card per set and one pooled, as markdown and JSON: every
  metric of the assignment quality plan's table, G1 to G14, the mass error,
  the tier-reason coverage and, with `--decoy`, the decoy arms, each a function
  in `metrics.py`. `--gate` marks each reading against the stage targets of
  `thresholds.json` (the plan's, shipped beside it) and prints a pass-or-fail
  line; `--baseline <card.json>` lists the readings that moved since a previous
  card. Before anything is written the card's text is checked against a deny
  list (the manifest's workspace, batch and dataset names, the sample ids, the
  hosts, `--deny`), and a card that holds one is refused, naming the token
  (`tooling/assignment_compare/README.md`, *The gate card*).

- **The assignment bench builds its instance from a sets manifest.**
  `tooling/assignment_bench/bench.py init <manifest>` binds env `bench` to a
  free instance slot and starts a ref's backend there (develop by default).
  It seeds each set's ionization mode and collections through the API and the
  shipped reference lists, uploads the sets' files, and checks that every
  sample resolved its set's mode and has peaks. It records each sample's id
  under its set in `state.json`. A second `init` over the same manifest does
  nothing; `--rebuild` starts over, and `status` lists the sets. A set's files
  are demo bundle samples or fleet corpus objects.
  `manifests/demo.json` holds the public demo bundle's bromide and uronium
  samples as sets `Db` and `Du` (`tooling/assignment_bench/README.md`).
  `mascope_cli.instance.resolve_or_allocate` takes the env name of a new
  binding (`env=`), which the bench uses.

- **Ratio stability on the batch ledger.** A batch peak's isotope lines and
  the same compound's other ionization channels are now read against it
  across a time-ordered batch: the within-sample ratio of the two peaks, its
  spread and its drift over the acquisition time. Each pair is graded
  *stable*, *drift* (the ratio drifts while the two peaks' traces co-vary),
  *red* (it drifts otherwise, or jumps), *inconclusive* or *insufficient*, and
  each batch peak carries its most alarming pair's grade. Rebuilding the
  batch ledger grades the batch at its end, and
  `POST /api/batch-peaks/batch/{id}/recompute-continuity` grades it on
  request. The ledger's records, in the API and the SDK, carry
  `continuity_grade`, the pairs under `continuity`, and `continuity_stale`
  where a sample or a curation has moved the batch peak since. Display-only:
  no tier moves, and the ledger shows no column for it yet.

- **The batch ledger's member rows carry an imported engine's verdict.**
  Where a batch import gave a batch peak its engine's own tier and claim,
  the ledger CSV, the members read and `load_batch_ledger` show them as
  `engine_tier` and `engine_claim` beside `consensus_tier`. A sample shown
  from the batch ledger, with no run of its own, shows the engine tier on
  the monoisotopic row that reads the batch peak's consensus formula, so the
  sample ledger's **Engine tier** column, view and filters reach it too.

- **A batch identity is measured before you pin it.** In a sample served from the
  batch ledger, each close alternative in the peak inspector is now measured on that
  sample's peak first. It shows the fit, the tier the pin would give it there and how
  many of its isotope lines the spectrum holds, beside what the sample reads now. The
  pin records what was measured.

- **The target a peak was matched to reads as a candidate beside the reference
  list.** The peak inspector, the assignment ledger's **Compound** column and
  the *Batch peaks* ledger show *target* and the target compound's name beside
  the reference list's name. Where a list names the same structure (the same
  InChIKey) it is one candidate shown once with both labels; a structure no
  loaded list carries reads *unlisted*. The tooltip says which candidate is
  which: what the target stands for, not what the peak is. The verdict forms
  offer the target's structure first when a confirmation names one. The
  assignment reads' and the SDK's `reference_listing` carry it under `target`
  (`label`, `name`, `inchikey`, `listed`). No tier moves.

- **Stamp isotopologues on the batch ledger.** A new *Stamp isotopologues*
  button beside *Read co-variation* predicts the 15N, 18O, 34S, 29Si, 30Si,
  37Cl and 81Br lines of every batch peak whose consensus commits a formula,
  finds the batch peak at each line's mass, and in every sample holding both
  reads the line's height against the share the formula predicts, inside the
  envelope tolerance that sample's run fitted. A line whose height holds in at
  least eight of every ten samples that can tell, over three or more, is
  stamped as the batch peak's isotopologue: it folds under its main peak in
  the *Batch peaks* ledger with its isotope beside the offset, and the main
  peak's mark lists every isotope line predicted, found and stamped. No tier
  moves. Runs as a batch run
  (`POST /api/batch-peaks/batch/{id}/stamp-isotopologues`); the ledger's
  records, in the API and the SDK, carry it as `diagnostic_isotopologues` and
  `stamped_isotopologue_of`, and the member rows and the ledger export as
  `stamped_isotopologue_of` and `stamp_source` (`predicted`, or `picker` where
  the sample's own run had found the line).

- **The assignment bench publishes the reference engine at a pinned release.**
  `tooling/assignment_bench/bench.py reference --pin vX.Y.Z` installs peaky
  at the release tag into a tool environment of the bench's own. It runs
  `peaky assign` on every sample of every set with the set's profile and
  window, and publishes each run into the bench instance beside the in-app
  runs, under the engine badge `peaky`. A published sample is kept by pin,
  set, sample and `mascope-tools` version, and by the set's profile and
  window, so a second call publishes nothing. A new pin publishes every set
  again and lists the sets whose reference changed. A set whose profile the pinned peaky lacks is reported.
  `bench status` shows the pin and peaky's version string
  (`tooling/assignment_bench/README.md`).

- **Strip isotopologue rows on the batch ledger.** A new *Strip isotopologue
  rows* button beside *Stamp isotopologues* reads every batch peak whose
  consensus commits a formula against the 13C, 15N, 18O, 34S, 29Si, 30Si,
  37Cl and 81Br lines of every brighter one below it. Where a batch peak sits
  at such a line (within four times the batch's own mass scatter, at least
  1 ppm) and, over three or more samples, its height over the other's is a
  median 0.4 to 1.4 times the line's predicted share with fewer than one
  sample in ten above twice it, it is that compound's isotopologue: it folds
  under the compound in the *Batch peaks* ledger, with its line beside the
  offset, and in each sample its member and its row of the latest in-app run
  become the compound's isotope line, the reading they displaced kept as the
  row's first alternative. Batch peaks curated by hand, assigned by hand in a
  sample, or with a 13C line of their own are never stripped, and imported
  runs are never rewritten. A *Stripped rows* switch in the ledger's view
  menu keeps the compounds that took rows. Runs as a batch run
  (`POST /api/batch-peaks/batch/{id}/strip-isotopologues`) whose summary lists
  the stripped and the held pairs; the ledger's records, in the API and the
  SDK, carry it as `merged_isotopologue_of` and `merged_isotopologues`.

- **A verification queue in the sample ledger.** The **to verify** chip at the
  end of the tier strip counts the assignments worth a verdict next and shows
  only them, in order: verdicts a later run read differently first, then rows
  near a tier edge where the instrument holds few verdicts, with random spot
  checks between them. A column says why each row is asked, and the queue
  shows no probability or evidence beside the row.

- **Read batch checks on the batch ledger.** A new *Read batch checks* button
  beside *Strip isotopologue rows* records three facts only a batch can state
  of a batch peak's reading, in a new *Facts* column of the *Batch peaks*
  ledger and on the inspector. A **halogen lock**: a chlorine or bromine
  compound whose 37Cl or 81Br line *Stamp isotopologues* stamped, sitting at
  the exact spacing from it (within four times the batch's own mass scatter,
  at least 1 ppm); where a 30Si line could sit there instead, the 29Si line
  decides whether the line is silicon's. A **14N twin**: a labelled ion's
  impurity line one unit down, at the share the reagent's own ions show (the
  setup's label purity where the batch holds none), present or missing in
  the samples whose run would notice it absent. A
  **urea pair**: a uronium compound's protonated and urea-clustered peaks,
  established where *Read co-variation* reads them co-varying. The facts are
  display-only: no tier moves on them. Runs as a batch run
  (`POST /api/batch-peaks/batch/{id}/read-batch-checks`); the ledger, in the
  API and the SDK, carries them as `batch_checks`, and the ledger export and
  `batch_peaks.members` close each row with `halogen_lock`,
  `halogen_element`, `label_twin`, `neutral_pair` and `neutral_pair_r`.

- **The assignment bench runs a ref's in-app engine and cards it.**
  `tooling/assignment_bench/bench.py run <ref>` builds the ref into the
  bench's worktree, migrates the bench database forward with the ref's own
  migrations, and refuses a ref older than the database. It starts the ref's
  backend on the bench slot with four uvicorn workers (`--workers`), runs
  the in-app engine on every sample whose reference run is the pinned one,
  and with `--decoys` the decoy arms. It writes the gate card per set and
  pooled, scrubbed of every name and id the instance holds, under
  `cards/<ref>/<timestamp>/`. `--baseline` diffs the card against develop's
  rolling baseline, which a run of develop's head replaces; `bench baseline`
  shows it. One run at a time, with a time budget per set; the ref's backend
  and worktree are gone after the run (`tooling/assignment_bench/README.md`).
  A card now reads a decoy arm only where its control is the run the card
  reads.

- **Decide known species on the batch ledger.** A new *Decide known species*
  button beside *Strip isotopologue rows* decides each ion of the source's own
  library a sample's reagent pass claimed, and each compound a reference list
  tags as background (the cyclic siloxanes first), once for the batch. A
  species whose peak is in half the samples or more, and that one sample read
  as the species on its own evidence, is present: its member in every sample,
  and the sample's row in its latest in-app run, becomes the species, a
  library ion as the reagent pass's claim with its isotope lines, a listed
  compound as the list's reading at candidate (a sample that read it below
  candidate is lifted, its fit and lines kept), the reading it displaced kept
  as the row's first alternative. Samples assigned by hand, named by the
  target library, or reading the peak as another ion's line or claim are kept
  and listed with their readings, and imported runs are never rewritten. A
  checklist badge in the *Batch peaks* ledger's **Across the batch** column
  shows the batch's verdict. A sample's next run claims a present library ion
  on the batch's word. Runs as a batch run (`POST
  /api/batch-peaks/batch/{id}/decide-known-species`); the ledger's records, in
  the API and the SDK, carry it as `known_species`.

- **The security assessment report names the baseline file it read.**
  `pentest-report.json` gains a `baseline` field, and `pentest-report.md` and
  the console summary a **Baseline** line, with the file's name only. A runner
  that names the wrong file, or a suite copy that ignores
  `MASCOPE_PENTEST_BASELINE`, now shows in the archived evidence.

- **A batch peak whose samples split between two formulas along intensity or
  acquisition time is marked a probable blend.** Two compounds sharing one m/z
  part along an axis: one holds the bright samples or the early ones. After
  every consensus vote, the two leading formulas are tested, intensity by a
  Mann-Whitney rank test and acquisition time by an exact runs test, over the
  samples reading each at candidate or better; two formulas reading one ion
  are never a blend. A probable blend carries an intersect badge in the *Batch
  peaks* ledger's **Across the batch** column, whose tooltip names both
  formulas and says how they part, and **Probable blends** in the ledger's
  view menu keeps only those. The batch chart names such a trace by both
  formulas. Shown, never weighed: the consensus and its tier are unchanged,
  and splitting a blend into two traces is not built yet. The ledger's records
  and the SDK's `batch_peaks.list` carry the reason as `blend`.

- **A confidence for the untargeted stage's winners, on request.** A peak
  assignment run started with `stage_b_confidence` on measures the formula
  shortlist of the untargeted stage's most intense winners
  (`stage_b_confidence_peaks`, 200 by default) and records each winner's
  confidence and tie flag, which the peak inspector shows as it does for a
  database-stage row. Off by default while its cost is measured; no tier
  changes.

- **The assignment bench posts its card on a pull request.**
  `tooling/assignment_bench/bench.py run <ref> --post <pr>` posts the card
  as one comment on the PR: the gate line, the headline table and what moved
  since develop's baseline, with the whole card collapsed. A re-run edits
  that comment rather than adding one. A card the scrub refuses posts the
  refusal and the kind of name it held, never the name; a run that stops on
  an error posts the error's tail. A PR from a fork is refused, and a
  baseline older than the PR's merge base is not diffed against. The user
  units `tooling/systemd/bench-baseline.{service,timer}` make develop's
  baseline card every night (`tooling/assignment_bench/README.md`).

- **The batch's untargeted search takes a faint peak that recurs across the
  batch.** *Search untargeted* now also searches every batch peak present in
  more of the batch's spectra than the batch's own split of their occurrence
  distribution (Otsu's threshold, read per ionization mode and instrument
  type, held between 25 and 75 %; none under 10 spectra), however faint,
  beside the peaks the intensity threshold and the peak ceiling admit.
  Persistence says an ion is there, not which formula it is, so a batch peak
  taken on persistence alone holds the formula the search found at candidate
  at most (**persistence only**) until a line of its isotope pattern, the same
  neutral through another channel or a series of the batch sees it; a better
  fit does not lift it. A repeat badge in the *Batch peaks* ledger's **Across
  the batch** column gives the share of the spectra the peak is in and the
  split it cleared, a down arrow on the tier chip names what holds it, and a
  sample's inspector shows the share. At the default settings (no threshold,
  no ceiling) every batch peak is taken on its height. The ledger's records in
  the API and the SDK carry it as `persistence` and `tier_reasons`, a sample's
  assignment detail as `batch_persistence`.

- **The run selector marks a run whose peaks the sample no longer has.** Once a
  sample's peaks are found again (peak detection run again, an operator refit, a
  restored filestore), its earlier assignment runs name peaks it no longer has.
  The run selector now marks such a run *old peaks* before it is opened, and the
  runs listing says so in `peaks_current`, so an SDK client taking the newest
  completed run can tell too. Nothing is stored or pruned: the flag is computed
  when the runs are listed.

- **A Continuity column in the batch ledger.** Once a batch's ratio stability
  has been graded, the *Batch peaks* ledger shows each batch peak's grade
  after *Samples*: *stable*, *drift* and *unstable* as a badge, *inconclusive* and
  *insufficient* muted, and *Not graded* on a batch that is not time-ordered.
  A dashed badge is partial, some pairs left ungraded, and reads *Not graded*
  where none was graded; a clock marks a grade
  the ledger has moved past since. Clicking it lists the pairs behind the
  grade, each with its ratio, spread and drift. An isotope line shows its own
  grade when the isotopologues are unfolded. The column sorts, unstable first, and
  moves no tier.

- **The confidence curve can be refit from one reagent profile's verdicts.**
  `POST /api/peak-assignments/calibration/{instrument}/recalibrate` takes
  `profile=`, records on the curve the profile its verdicts share, and refits
  the curve's adduct corroboration weights from them, each a smoothed
  likelihood ratio. A run under another profile still reads the curve, with
  a warning, and records `profile_mismatch`. The answer adds the profile,
  the verdicts on rows the formula search assigned, and the weights refit.

- **`bench review` turns the engines' disagreements into verdicts.** It
  writes the in-app readings on the peaks where the reference's tier and
  this server's differ to a sheet for a person to judge, and
  `bench review --record` posts the verdicts and can refit the curve of
  each instrument class they hold.

- **A batch can place its targets' batch peaks at the target ions' m/z.**
  With the batch's new `seed_batch_peaks` setting on, a sample's peak that
  starts a new batch peak, and that its assignment matched to a target ion of
  the batch's collections as a candidate or better, starts it at the ion's monoisotopic m/z rather than
  where the sample measured it, so the target's trace sits at the ion's m/z.
  Such batch peaks are marked `seeded` in the ledger. A target no sample's
  peak was matched to gets no batch peak. Off by default; turning it on for a
  batch whose ledger exists moves no batch peak already there.

- **A batch peak whose trace holds a constant ratio to the source is flagged
  as likely background.** *Read co-variation* now also reads each committed
  batch peak's trace against the batch's reagent ions, or each sample's total
  ion current where the batch holds none (a normaliser that itself moves by
  0.25 or more is not divided by): a coefficient of variation under 0.25, in
  half the batch's samples or more, in a batch where at least a fifth of the
  traces vary, is a **flat series**, and where the source's own list of ions
  names the batch peak's ion the flag names it. The flag says where an ion
  comes from, not whether its formula is right, so it moves no tier. The
  *Batch peaks* ledger marks the formula and offers a **Flat series** switch,
  a sample's inspector shows the reading, and the ledger's CSV carries
  `flat_series`, `flat_series_cv` and `flat_series_source_ion` on every member
  so background can be filtered out. The ledger's records in the API and the
  SDK carry it as `flat_series`, a sample's assignment detail as
  `batch_flat_series`.

- **Measure the reagent ions' water ladders on a batch's own samples.** A
  soft-ionization source carries its reagent ions hydrated, and on a humid
  stretch of a batch the higher hydrates read as organics. *Measure water
  ladders*, a new batch operation in the **Batch peaks** ledger, reads each
  reagent core's ladder, Br-.(H2O)n, NO3-.(H2O)n and the like up to 45 waters,
  per stretch of acquisition. A hydrate that is in half the stretch's samples
  with every hydrate below it, three times as often as at the masses beside
  it, and on a TOF shows no carbon, is the reagent's ion. Its peak is claimed
  as such in that stretch's samples, in the batch and in each sample's latest
  in-app run, its isotope lines with it. Samples assigned by hand, named by a
  target or reference list, or read as another ion's line are kept. A hydrate
  claimed this way is the batch's word to *Decide known species*, which does
  not spread it over the stretches where it did not pass. A drop badge in the
  ledger's **Across the batch** column gives the rung and how often it was
  seen, and the run's summary reports how far each ladder reached, the rows
  that left the ledger as analytes, and the share of signal nothing explains
  before and after. `batch_peaks.list` serves the reading as `water_ladder`;
  POST `/api/batch-peaks/batch/{id}/measure-water-ladders` runs it as a batch
  run.

- **A possible in-source fragment is named among a row's reasons.** Where a run
  commits a neutral and, through the same channel and on a shorter peak, that
  neutral less a small neutral an ion sheds in the source (water, carbon
  monoxide or dioxide, formic acid, methanol, nitric acid, sulfur trioxide),
  the lighter row's **Why this tier** names the heavier one, the loss and the
  two peaks' height ratio, marked as a grouping that caps nothing. A
  neutral seen through two channels or more also has, on its brightest row
  of each channel, that channel's ratio to each of its other channels, read
  against the same ratio over five or more of the sample's other neutrals
  (`cross_channel.intensity_consistency`, served by the API and the SDK).
  Neither reading moves a tier or P(correct); both were measured first,
  and the measurement is in the assignment plan's step 4.16 (tiering rule
  set 14).

- **Peak assignment and the composition search read dimers, doubly charged ions
  and neutral losses.** A mechanism such as `[2M+H]+`, `[M+2H]2+`, `[M+Ca]2+` or
  `[M+H-H2O]+` on an ionization mode used to get target ions only; a run left it
  out and logged it, and the composition search refused it. Both now search it at
  its own mass: the molecule's mass is (|z| × m/z − shift) / n, the ion's
  formula is the molecules with the species and less the loss, and the isotope
  lines of a doubly charged ion are predicted half a mass unit apart. A
  mechanism that only removes reads its one H as the proton and the rest as the
  neutral loss (`[M-H-H2O]-` removes a proton and loses water); its spelling and
  the mass it is searched at do not change. Like any loss, it no longer reads a
  molecule that lacks what it loses: `[M-H-H2O]-` and `[M-CO2-H]-` read no
  formula without the oxygen, where they used to.

- **A dataset or a batch names the chemistry context its samples were drawn
  from.** **Chemistry context** in the dialog that creates or edits a dataset
  or a batch, and `chemistry_context` on their routes, names a context such as
  ambient air or a chamber. A peak assignment run on *Auto* searches under the
  batch's, else the dataset's, else its reagent profile's own, and records
  which; the launcher and the run selector say where it came from.

- **Chlorine and bromine are read from their twin line.** A peak whose 37Cl or
  81Br line sits unexplained at the exact offset and one atom's ratio is
  searched again over carbon, hydrogen, oxygen and that halogen, and the
  reading replaces the peak's where it explains the line and passes the run's
  gates. A certified mixture's chlorobenzene, which no charge-transfer grid
  reaches, is read this way. The row names the twin and leads its alternatives
  with what it replaced.

- **Nitrate runs read an organonitrate's carbon skeleton.** On an Orbitrap, in
  a context that makes organonitrates, the context's windows and the oxygen
  lattice signature also judge a formula with up to three nitrate or nitro
  groups taken off, so dinitrates and nitroaromatics the windows refused are
  read. A row only that reading admits is held at *candidate* (*organonitrate
  skeleton*).

- **The assignment ledger serves what the tiering rules recorded of each
  row.** `GET /api/peak-assignments/sample/{id}` and the SDK's
  `peak_assignments.get` now carry `tier_reason_rules`,
  `mass_gate_corroborated`, `envelope_absent_lines` and `peak_unseparated`
  on every row, each null where the row holds no such record. The gate card
  (`tooling/assignment_compare`) reads them off the paged ledger instead of
  one detail read per committed row, which took it about an hour over the
  gate sets; against a server from before these columns it still reads the
  details.

- **The assignment bench builds sets from files kept beside a private
  manifest.** A bench manifest can now name a file by its path in the
  manifest's own folder and its SHA-256 (`{"path": P, "sha256": H}`), and
  seed a set's ionization mode from a seed file in that folder
  (`{"file": "seed.json"}`). `bench init` hashes each such file and refuses
  one whose content is not the one the manifest names. It is meant for
  research data that is not the fleet's, which stays out of the fleet
  regression corpus (`tooling/assignment_bench/README.md`, "The manifest").

- **The peak inspector shows the batch's isotopologue stamp.** A peak *Stamp
  isotopologues* stamped in a sample now says so in that sample's inspector, in one
  line under the channel badge: whose isotope line the batch reads it as, and whether
  the stamp was predicted or found by the peak picker. Click it to select the parent's
  peak. The parent's own row counts its stamped isotope lines and lists them on hover.
  The assignment detail route and the SDK's `peak_assignments.detail` carry both as
  `batch_stamped_isotopologue_of` and `batch_diagnostic_isotopologues`. Display-only:
  no tier moves.

- **Detect series finds a siloxane or CF2 ladder nothing anchors.** The
  siloxane and CF2 steps start only from a batch peak assigned a formula
  carrying silicon or fluorine, so a ladder of column bleed or of
  perfluorinated acids that the batch does not assign went unfound. *Detect
  series* now also links those two units by mass alone among the batch peaks
  nothing assigns, or holds only at candidate or below assignability, against
  the same decoys and on the same terms (12 links, ten times the decoys'
  mean). A peak one isotope spacing above a brighter one is left out, so a
  ladder's own isotope lines do not count as further ladders. It does so in
  an ionization mode where nothing is assigned too. A kept ladder proposes no
  formula and marks no row: the run's summary lists its batch peaks and their
  m/z per mode, with its links against the decoys, and the run's message
  names it.

- **The bench card reads both engines against a set's authors' list.** A
  bench set drawn from a published or shared study can name the neutral
  formulas its authors assigned (`"truth": {"file": P, "sha256": H}` in the
  private manifest's folder). `bench init` checks the list's hash and keeps
  it in the bench's state, never in the instance, whose engine would read it
  as known targets. The card then adds, per engine, the share of its
  assigned monoisotopic formulas the list holds and the share of the list it
  assigns (at assigned, and at assigned or candidate), comparing formulas by
  element counts. The lists are not exhaustive, so these are readings that
  no target gates (`tooling/assignment_compare/README.md`, "An authors'
  list"). `compare_runs.py --card` takes the same `truth` in its sets file.

- **Every assigned peak says what you may state of it: its identification
  level.** Beside the tier, each committed row of an assignment run now
  carries a level in the scale of Schymanski et al. (2014), shared with the
  reference engine: 5b where the reading is refuted by its isotopes,
  implausible or untestable, 5a where a rival on the peak's shortlist was not
  excluded, 4b where the ion's formula holds but its split into molecule and
  adduct is open, and 4a where the neutral formula holds. Each row says what
  earned its level and what would lift it, and lists each rival with the test
  that put it out, by mass, by isotopes or by a second channel, or as open.
  The peak inspector shows it as a chip beside the tier; both ledgers gain a
  **Level** column and filter; the ledger export, the SDK's ledger frames
  (`peak_assignments.get(level=...)`) and the API carry `level`,
  `level_evidence` and `level_lift`; and a batch import can carry the other
  engine's `engine_level`, `engine_evidence` and `engine_lift`. The level never moves a tier. Runs made before it
  show none.

- **The SDK sets the chemistry context of a dataset or a batch.**
  `datasets.create`, `datasets.update` and `batches.update` take
  `chemistry_context`, the context a peak assignment run on `auto` takes
  before its reagent profile's default. An update that leaves it out keeps
  it; `chemistry_context=None` clears it.

- **A TOF instrument's calibration trend shows its calibrants over time.**
  In the **Raw files** tab, **Calibration trend** beside the instrument
  selector draws what a TOF instrument's calibration records say, file by
  file over 30, 90 or 365 days of one polarity: how far each axis was off
  before the fit, the fit's mean residual, how many calibrant lines it kept,
  and each line's residual, kept or left out. A dashed line marks each change
  of the calibrant collection: a new version of one, or another taking over.
  On a busy instrument each panel draws the median per hour or day over the
  middle half of the files, and a window of more than 5,000 files is summed
  up in the database, so a year of one is shown whole.
  **Export CSV** downloads it as a table, one row per line of each file.
  `GET /api/calibration/trend` and `GET /api/calibration/trend/export` serve
  both, for a guest of the instrument's acquisition workspace.

- **Re-calibrate a TOF instrument's stored files.** The maintenance script
  `recalibrate_tof` refits one instrument's TOF files with the calibration
  node as it is now, applies each fit as ingest would, and rematches what the
  applies cleared, a batch at a time and paced against the live ingest. A fit
  below the quality bar never replaces one that cleared it. A dry run, the
  default, reports how far each file's m/z axis would move per mass band. A
  ledger in the filestore records what every file had before, and a rollback
  puts a file or a batch back from it, every m/z axis bit for bit. A stopped
  run resumes where it stopped. `docs/maintaining.md` has the steps.

- **Assign a batch through the API and the SDK.**
  `POST /api/batch-peaks/batch/{id}/assign` and
  `mascope.batch_peaks.assign(batch_id, from_stage=None, fold="auto")` run
  a pass of the batch stages as one run, folding every sample first where
  the ledger cannot be a starting point: no batch peaks, an import current,
  a target collection or reference list changed, or another engine version.
  `.../assign/cancel` and `cancel_assign` stop it between stages, keeping
  what it wrote. The pass reports one progress entry, with each stage's
  start as a step of it.

- **The batch's readings and groups on an assignment's detail and the batch ledger.**
  An assignment's detail now carries four more of the batch's readings of its
  batch peak, as the batch ledger shows them: the homologous series with its
  root, the ratio-stability grade (partial or stale), the known-species and
  water-ladder decisions, and the probable-blend flag. It also lists the rows
  each reading spans (`batch_groups`): a series' batch peaks with their steps,
  the channels of one neutral, a co-variation reading's partners and the batch
  peak a batch check names, each with its formula, ionization, m/z, tier and
  this sample's own peak where it holds one. The batch-peaks read serves the
  same groups for the whole batch. The SDK's `peak_assignments.detail` passes
  them through.

- **Where a batch's assignment stands, in one read.**
  `GET /api/batch-peaks/batch/{id}/assignment-status` (the SDK's
  `mascope.batch_peaks.assignment_status`) says whether a batch has no
  batch peaks, holds known compositions only, is being assigned, stopped,
  is up to date or is behind its last pass, and why: samples added or
  removed, samples re-run, a target collection or reference list changed,
  another engine version, or a stage left stale. A pass in flight is named
  with its stage and who started it, so every user and tab sees the same
  state. Curations, verdicts and imports do not put a batch behind.

- **`mascope_viz`'s views normalise by the sum of a reagent's ions.** A
  reagent spread over clusters whose shares move with humidity, such as
  iodide and its water cluster, is now normalised by their total:
  `normalise=["ion:...", "ion:..."]`, or `--normalise` repeated on
  `mascope-viz view`. Dividing by one of the ions left that ion's diurnal
  share in every species. A sample's normaliser is the sum of the ions
  with a value in it, and a frame's `attrs` say which keys divided it
  (`normalise_members`) and in what share of the samples all of them had
  a value (`normalise_complete`). A tuple of keys among a view's keys is
  their sum as one series, so the reagent's total is drawn and binned like
  any other key. A sum whose ions are read in two polarities is refused.

- **A batch's assignment settings are saved on the batch.** The untargeted search's
  and the series detection's settings, and the tier bands, are now the batch's own:
  `assignment_settings` on `PATCH /api/sample/batches/{id}` and on the batch's read,
  and `mascope.batches.update(batch_id, assignment_settings=...)` in the SDK, which
  leaves them alone unless given. Every pass of the batch stages runs on them, whoever
  starts it, and the engine's defaults where a batch saved none. A pass records the
  settings in its run's `config`, with `settings_source`, and their hash in its
  summary. Saving changed settings marks the batch behind with `settings_changed` in
  its assignment status, and the next pass runs every stage on them. An unknown
  setting or a value out of bounds is refused with 422, naming the setting.

- **`mascope_viz` draws charts: one Figure spec, two renderers.** A chart is a
  `mascope_viz.charts.Figure`: a title, a subtitle, panels over eight
  primitives (`series`, `strip`, `heatmap`, `scatter`, `sticks`, `bars`,
  `box`, `table`), the numbers a caption may cite, and the frame behind it.
  Its context carries what the view behind it says (the cadence, the
  window, the time zone, the normalisation, a sum of reagent ions
  included, and the run changes) as data, and the subtitle is written from
  it. A series is shown by its display name, never by its key.
  `mascope_viz.render.matplotlib` draws it for PNG, SVG and PDF, and
  `mascope_viz.render.plotly` for HTML. `render.save(fig, path)` picks the
  renderer by the file's extension, in a light or a dark theme. Both draw a
  gap as a gap, never a line across it, and wrap a long subtitle whole. A
  spec is also a versioned JSON document (`Figure.to_json`,
  `Figure.from_json`) that names colours by theme token, so another
  renderer can draw it later. Names are drawn as written, never as markup
  or mathtext. A PNG is the same bytes on every run, and so are an SVG and
  a PDF once `SOURCE_DATE_EPOCH` is set. The palettes clear 3:1 contrast on
  both themes' grounds. `mascope_viz.data` and `mascope_viz.charts` import
  neither matplotlib nor plotly. `mascope_viz.charts.registry` is where
  the chart kinds will register.

- **Assign batch: one control that assigns a batch and says where it stands.** At batch
  level the Assignments bar shows whether the batch holds known compositions only, is
  up to date, is behind and why (new samples, a changed library, changed settings, an
  older engine), is
  being assigned, or stopped at a stage, and offers the one action that fits: *Assign
  batch*, *Update assignment*, *Re-assign*, *Retry* or *Cancel*. Its menu folds every
  sample again (*Re-assign from scratch*), opens the run history and exports the
  ledger. A pass is one entry in the progress strip, and ends in place or with one
  *Batch assignment* toast. The empty batch ledger offers *Assign batch* too.

- **A TOF calibration that extrapolates far past its calibrants is flagged.**
  A TOF fit now records how far the file's strong peaks reach (S/N 20 or
  more), and the calibration badge and dialog warn *extrapolated* when they
  reach more than 1.25 widths of the calibrant span past either end, on the
  square-root scale the TOF axis is linear in: "Calibrated on 41–148 Th;
  peaks to 450 Th are extrapolated." It marks the record below the quality
  bar, which the default gate only warns about. Files fitted before this
  release are not judged on it until they are re-calibrated.

- **TOF files in a mode without calibrants take their neighbours'
  calibration.** On a multi-scheme TOF, a file whose ionization mode has no
  calibration collection, such as an ambient or a zero mode, used to keep
  the acquisition software's axis and go unmatched. It now takes the
  calibration of the nearest fitted files of the same instrument and
  polarity within 30 minutes, the one before it and the one after it
  interpolated in time, and is matched on it. Its record says
  `status: "transferred"` with the source files and the time gap, and the
  badge and the calibration dialog say so. A file with no fitted neighbour
  that close stays unfitted, and a fit of the file itself replaces a
  transfer.

- **`mascope_viz` has its first chart kinds: `coverage`,
  `instrument_signal`, `scope_summary` and `top_species`.** `coverage`
  draws when the instrument acquired, by polarity and mode, with the gaps
  shaded and the files no batch holds marked. `instrument_signal` draws the
  TIC and the reagent ions named, with their sum and each one's share of it
  when there are two or more, and gives each trace's drift and largest
  step. `scope_summary` is a digest's cover table, a run change marked.
  `top_species` lists the brightest species, the biggest changers and the
  new ones. `instrument_signal` and `top_species` say in a note when the
  window's samples are of both polarities, which they pool. Each figure's summary holds the numbers a caption may cite, as
  JSON. `views.top` ranks only the keys present in at least half the
  samples compared (`min_present=`), and gives each key's detections and
  presence.

- **A maintenance script rebuilds the stored TOF isotope lines of older target ions.**
  `rebuild_tof_target_isotopes` computes each target ion's TOF lines again and
  replaces the stored ones that differ, so an ion made before the current
  grouping is matched and calibrated on the lines a new ion gets. It removes
  the matches of the TOF samples in the batches those ions reach and sets
  those batches to rematch; Orbitrap samples and their lines are left as they
  are. `DRY_RUN=1` reports first, per collection, with each calibration
  mode's isotope hash before and after; run it on an instrument's calibration
  collections before its `recalibrate_tof` pass (#3131).

- **The species charts: `species_series`, `diurnal` and `period_boxes`.**
  Three more `mascope_viz` chart kinds. Each turns a campaign store into a
  Figure with its data frame and a summary a caption may cite.
  `species_series` draws species over time, as small multiples or
  overlaid. `diurnal` draws the hour-of-day cycle, optionally per month,
  season or weekday. `period_boxes` draws a box per day, week or month.
  All three take species by key, name, formula or `top:N`, and draw
  normalised values by the TIC, a reagent ion or the sum of a reagent's
  ions. They label the y axis as the signal the server gives and mark a
  change of engine run. `top:N` draws an ion two species read once, and
  names the other. A chart whose species are of both polarities says so.
  The `diurnal` and `periods` views now also give `n_samples`.

- **A calibration collection can mark compounds as optional anchors.** An
  optional anchor is a background compound some instruments' spectra carry
  and others' do not. A TOF fit's share of its collection's lines counts an
  optional anchor's lines only where the fit kept them, so a file without
  them is held to the rest of the collection. The collection API sets the
  marks with `optional_anchor_compound_ids` when a collection is created or
  edited, and reads them back on the collection; a change of them flags the
  batches calibrated on the collection *recalibrate*. The shipped Uronium,
  positive calibrants mark their siloxanes and caprolactam, so a TOF uronium
  file that holds the urea series alone still clears the bar. A TOF record
  says how many lines of optional anchors it left out (`n_optional_lines`).

- **Edit a batch's assignment settings in the app.** *Assignment settings…* in the
  *Assign batch* menu, and *Change settings* in its Details, open *Edit assignment
  settings*: the batch's own chemistry profile and context, m/z precision, formula
  range, peak ceiling, intensity threshold and alternatives kept, which every pass of
  the batch runs on. *Save* writes them onto the batch and starts nothing; the batch
  then reads behind, *Assignment settings changed since the last assignment*. A
  viewer sees them read-only.

- **The assignment bench can card what a batch decides.** `bench run
  <ref> --batch` adds the batch arm: after each set's control runs, one pass
  of the batch stages runs on the set's batch, every sample runs again, and
  the card reads those runs beside the control. It shows every reading in
  both and the rows that moved, counted by the batch decision each cites
  (the known species, a water rung, a listed compound, an isotope strip, a
  series). The gate still judges the control. A set whose pass fails or ends
  with a stage stale has no arm, named with why. The run dumps the bench
  database first and puts it back after, so no later run reads a decision a
  pass left. Without `--batch` a run and its card are as before
  (`tooling/assignment_bench/README.md`, "The batch arm").

- **`mascope_viz` draws a campaign's composition: a spectrogram, a period
  spectrum and a Van Krevelen.** Three tier-1 chart kinds register in
  `mascope_viz.charts.registry`. `spectrogram` is a heatmap of time by
  m/z on a fixed grid, 1 Th rows by default: a cell is the mean over its
  time bin's samples of the sum of the assigned peaks in its row, so a bin
  with more samples is not brighter for it. A bin without samples is drawn
  as a gap, and the colour runs on a log scale between the cells' 1st and
  99th percentiles. `period_spectrum` draws a period's mean spectrum at the
  ions' m/z, labelled with the neutral formulas. Against a second period it
  mirrors the two and draws their difference by sign, a peak seen in one
  period only marked. `van_krevelen` places the assigned formulas at their
  neutral O/C and H/C, sized by median signal, coloured by carbon number,
  class or amplitude; candidates are drawn hollow only when asked for.
  Each chart says what it was drawn from: the variable (peak area or
  height, or the normaliser), a change of engine run, and how often a
  stick's peak was seen. A chart with nothing to draw says why: the store
  holds no assigned peak, as when no batch has a ledger, or the window
  holds none. Its summary is plain JSON, with each period's
  tallest peaks, the increases and decreases apart, and the weighted and
  bulk mean ratios. The views gain `spectrogram` and `amplitude`;
  `spectrum` and `composition` give `n_samples` beside `n`, and
  `composition` each formula's tier. A heatmap panel takes `rules`, and
  sticks take a `hover` text.

- **The centroid route serves a sample's own scans on request.**
  `GET /api/samples/centroids?scans=sample`, and
  `mascope.samples.get_centroids(..., scans="sample")` in the SDK, return
  only the scans the sample's peak list is read from: the MS1 scans of its
  own scan stream, or of each stream that owns some m/z of a stitched
  sample, each stream's outlier first scan left out. They are the scans the
  sample's axis fingerprint lists in `item.scans`, so a client no longer
  joins the two by scan number. Each sample's entry then says
  `scan_selection: "sample"`, and the SDK raises when a server older than
  the parameter answers without it. The default, `scans=all`, still serves
  every scan of the sample's window, MS2 scans and every stream's included.

- **Start a formula range from the profile's grid.** A **Use profile grid**
  button beside the **Formula range** field, in Peak assign, in a batch's
  assignment settings and in the composition search, fills the field with the
  grid the chemistry profile implies, as a value to edit. Left untouched, or
  emptied again, the field still follows the profile.

- **Optional calibration anchors in the collection editor and the SDK.** A
  CALIBRANTS collection's compound list has an **Optional anchor** checkbox
  per compound, loaded from the collection and saved with it, so a
  calibration collection built in the editor from a shipped one can keep its
  background marks. Saving a change of the marks asks first, since the
  collection's calibrated batches are flagged recalibrate. The SDK's
  `collections.create` and `collections.update` take `optional_anchor_ids`,
  and `collections.get` documents `optional_anchor_compound_ids`.

- **See the rows a reading spans together.** In the batch ledger, a series,
  co-variation or batch facts badge, or the new `×N` pill beside an ion, now
  narrows the ledger to the group it is about. The rows come in the group's
  own order, a Step or Channel column labels each one, and a series step
  with no batch peak stays greyed in the list. A bar above the table names
  the group and offers **Plot the group**; its × or Escape gives the ledger
  back. In a sample's ledger the `×N` pill does the same from the batch's
  groups, listing the members the sample does not hold as *not in this
  sample*. The inspector's member lists gain **Show in the ledger** and
  **Plot them**. **Show › Group by** now draws collapsible group lines, by
  compound in both ledgers and by series in the batch's, with the rest under
  *Ungrouped*. It replaces the sample ledger's head row with its channels
  under it.

- **Level 1 is a person's statement, scoped and open to refutation.** A
  confirmation now says what its evidence showed, and the level it states
  carries the shared scale's letter. A reference standard on this instrument
  with an independent line beside it (MS/MS, a separation or another
  instrument) is level 1, and without one 2b. MS/MS is 2a, 2b, or for one
  loss 3b, a class named without a structure. Orthogonal evidence is 2b or 3a
  to 3d, and the isotope/adduct pattern 4a or 4b as the split of molecule and
  reagent is pinned or open. A level-1 verdict on a batch peak names the time
  window its standard covers, and a sample acquired outside it keeps the
  verdict on the formula but names no structure and reads the engine's
  level. Rejecting on a reference standard records the claim it
  refutes. The verify routes take `evidence_detail`, `independent_line` and,
  on a batch peak, `window_start_utc` and `window_end_utc`. Every verdict read
  returns `level_letter`, the SDK's `peak_assignments.verify` takes the two
  fields, and the assignment bench's review sheet takes two columns for them.
  Claims recorded before keep their level and read without a letter.

- **The assignment bench's card says which measurement model each set's runs
  scored at.** Each set counts its samples by the model version their run
  recorded: v1, the v2 refit, or from before the record. Each decoy arm's held
  share is split by its control's version, and a decoy at another version
  than its control is counted. They are readings, with no target (#3370).

- **A registry of typed metadata fields.** One registry for the whole
  deployment names the fields acquisition metadata will be recorded under:
  each with a stable key, a label, a type (text, number, date and time, one
  of a list, or tags), a unit and its allowed values, so "site" is one field
  on every instrument. Editors manage it in Settings > Data > Metadata
  fields and through `/api/metadata/fields`; a guest reads it. A field in
  use is retired, not deleted, and Mascope ships one, `environment`. An
  attribute template can now select registry fields beside its free-form
  labels, which stay batch annotations.

- **A per-sample import states its engine's identification level.** A row of
  `POST /api/peak-assignments/sample/{id}/runs/import` takes an optional
  `engine_level` beside `engine_tier`, in the level scale (`5a` to `2b`;
  anything else is a 422, level 1 included), stored on the row and served by
  the sample ledger and the detail read. The row's own `level` stays Mascope's. The SDK's
  `import_run` sends it, a ledger read with `peak_assignments.get` sends its
  `level` as `engine_level`, and the peak inspector shows the engine's level
  as a chip beside the run's own. A batch import already took the field.

- **A pinned formula can now say one functional group (3b) or its one
  plausible structure (2b).** A peak at identification level 4a reads 3b
  where the adduct it was read through says a class of molecule, from a class
  table each reagent profile carries (a nitrate reagent's deprotonation: "an
  acid of this formula"), and 2b where a cited reference list marks its
  formula as having one plausible structure, such as trifluoroacetic acid.
  The evidence line names the class or the structure, the list and the work
  each entry cites; a peak that earns both reads 2b and names the class. A
  list species gains an optional `one_structure` mark, a citation with its DOI
  or ISBN, which the list checks hold to a named species listed once. The
  shipped profiles and lists carry no entries yet, so no peak reads 3b or 2b
  until they do. A 4a peak's lift now reads "a context list for the run's
  chemistry; MS/MS". Runs record level rules version 3.

- **The sample ledger shows an imported engine's own level.** On a run
  imported from another engine that stated identification levels,
  **Show > Engine tier and level** draws the engine's level as a second,
  outlined chip in the **Level** cell, as the *Batch peaks* ledger does; the
  switch was **Engine tier** and is now offered for a run with levels alone
  too. A sample shown from the batch ledger carries a batch import's level
  on the row that carries its engine tier, so the chip and the peak
  inspector show it there as well.

- **A registry of environments, and where each reference list applies.** An
  environment says what a sample was drawn from: a key, a label, the
  chemistry context it reads under, and the regimes whose reference lists
  it reads, from the vocabulary the lists declare theirs in. The registry's
  keys are the values of the shipped `environment` field. Mascope ships a
  starting set, seeded at each start where a server lacks it; editors
  manage the registry through `/api/environments`, and a guest reads it. A
  list's regimes (`applies_to_contexts`) and `always_active` are now
  recorded on its source row by `reference seed` and `reference sync`, and
  the list checks hold the regimes to the vocabulary. Nothing selects lists
  by them yet.

- **The assignment bench can say whether a head already has a card without
  making one.** `bench.py run <ref> --check`, with the request's `--sets`,
  `--decoys`, `--batch`, `--baseline` or `--post`, prints the head's engine
  digest and its three parts and the complete card a run would be served:
  its folder, ref, commit, when it was made and its verdict. It writes,
  records and posts nothing, and takes no lock, so it answers in seconds
  while the bench's queue is long. It exits 0 when there is such a card, 1
  when the head would run and 2 when it cannot tell
  (`tooling/assignment_bench/README.md`, "Asking without a run").

- **A way back from a sample's assignments to the batch's.** A sample's
  Assignments ledger has a **Batch peaks** button in its header line, once the
  batch has batch peaks. It returns to the batch's ledger with its filters,
  sort and selection as they were, and when the sample was opened from a batch
  peak's row, that row comes back selected and scrolled into view. The step is
  one of the browser's history, so its Back and Forward buttons move between
  the two ledgers too.

- **From a batch row's level to the samples it comes from.** A click on the level chip
  of a row in the *Batch peaks* ledger opens a popover: how the samples split over the
  levels, why the shown level holds and what would lift it, the best level any sample
  states, and how many samples state none and why. **Open a sample** opens the brightest
  sample at a level with the peak in focus and the inspector card stepping through that
  level's samples. The row's own arrow still opens the brightest sample of all, and its
  tooltip now says so. The samples come from a new read,
  `GET /api/batch-peaks/batch/{id}/levels/{batch_peak_id}`, asked on the click.

- **Every member of one batch peak, with what the batch changed.** A new read,
  `GET /api/batch-peaks/batch/{sample_batch_id}/members/{batch_peak_id}`,
  lists each member of a batch peak, brightest first, on the consensus formula
  or another: its sample, intensity, its run row's formula, ion, tier, role and
  level with that level's evidence and lift, and why it states no level of the
  consensus. Per member it names the batch stage that rewrote its run row (the
  known-species claim, the water ladder, the merged-isotopologue strip), the
  batch decisions the sample's own run read onto the row, and the stage whose
  mark the member carries. No screen reads it yet; the batch card will.

- **The assignment bench can card a run option that is off by default.**
  `bench run <ref> --config '<json>'` (or `--config-file <path>`) asks
  every in-app run of the card with that run config: the control, the
  batch arm's runs and each decoy arm. A run whose recorded config lacks
  an option asked for is let go at once as failed, so a typo never cards
  the defaults under the config's name. The run log, `run.json` and the PR
  comment say the config. Such a card is reused only for the same config,
  and is never develop's baseline. Without `--config` a run and its card
  are as before (`tooling/assignment_bench/README.md`, "A run config").

- **A batch peak states an identification level of its own.** *Assign batch* ends with
  a new stage, *Identification level*, which reads the batch's isotope checks: a halogen
  lock, or a stamped 34S, 29Si or 30Si line, puts out the rivals that cannot make it
  (5a to 4), the label twin read present pins a labelled ion's split (4b to 4a), and a
  peak stamped as another peak's 37Cl or 81Br line under a reading holding no such
  halogen reads 5b. The *Batch peaks* ledger's **Level** column shows the batch's level,
  with the members' split in its hover, and the level chip's popover shows it first,
  with its evidence and lift, above the samples' own split; the peak inspector shows it
  beside a sample row's own level where the batch moves it; the batch data export
  carries it as `batch_level`, `batch_level_evidence` and `batch_level_lift`. No tier
  moves.

- **A main peak assigned by hand claims its isotope peaks.** When you assign a
  peak as a compound's main peak, the isotope peaks the spectrum shows for it,
  where the run left them unassigned, are assigned to the compound too. They
  fold under the main peak in **Assignments**, with its tier and level.
  Assigning the compound again moves them to its new tier. A peak is claimed
  only as a run's match would take it: the nearest peak to the isotope's
  predicted m/z, with a mass error and a height that fit. The inspector says
  such a peak was claimed, not assigned by hand. A peak that another row holds,
  or that you or an earlier change left unassigned, is left as it is. The
  message lists the peaks claimed and the ones left, with what each reads now.
  Replacing the main peak's compound unassigns the peaks it claimed, and the
  undo puts them back. **Use** and **Assign** both do this. The message and
  its help page say *isotope* or *peak*, not *line*.

- **A batch peak has a card of its own.** Click an m/z in the *Batch peaks* ledger, or
  press Enter on it, to open the card beside the batch chart. It shows the batch's
  formula, tier and level, how many samples agree and what the others read, the
  samples the level comes from, and why the batch peak holds its tier. A strip shows
  each sample of the batch in acquisition order: a tick opens that sample's card,
  where **Open the batch peak** comes back. The arrow at a row's end still opens the
  brightest sample.

- **Stored raw Orbitrap files can be converted again in place, keeping their
  samples.** Only a file's conversion reads its scan events, so a file an
  earlier reader misread kept its wrong polarity, range and scan streams, and
  one whose MS1 scans store centroids alone stayed a blank. The only repair
  was to delete the file and upload it again, which lost its uploader and its
  samples. `reconvert_raw_files` converts it again from the raw file the
  server keeps. It takes the files by id, or with `BLANK_CENTROID=1` every
  blank whose MS1 scans store centroids. The file keeps its id, its uploader
  and every sample. The samples' matches are removed, and their batches are
  set to rematch. A sample that reads a polarity or a scan stream the file no
  longer has is kept and named in the report. A file that fails before its
  new peaks are stored is put back as it was. `DRY_RUN=1` shows what would
  change and writes nothing (`docs/maintaining.md`, *Raw files an earlier
  reader misread*).

- **The batch peak's card shows the batch in full, and records its verdict.**
  Under *Why*, three folded sections: *Across the batch* gives each of the
  batch's readings of the peak in full, and a reading that spans other rows
  narrows the *Batch peaks* ledger to them; *What the batch decided* counts
  the samples each step of the batch changed, and a click narrows *Members*
  to them; *Members* lists every sample that holds the peak, in acquisition
  order, with its formula, tier and level, and a row opens that sample's
  card. A verdict bar pinned at the card's foot records the batch-level
  verdict with the ledger's own form, and a verdict set in either place
  shows in the other at once.

- **TOF peak stores written before the baseline rule can be flagged by it in
  place.** The maintenance script `reflag_tof_weak_peaks` flags weak the TOF
  peaks that are only a fit to the baseline, as a detection does now, with
  no new detection: the peaks keep their ids. It reads each file's cached
  summed spectrum on the axis its peaks were fitted on, which for a file
  calibrated after its peaks were detected is the axis its `data.h5`
  recorded, and checks that axis against the peaks' own heights. A file it
  cannot read for certain is refused and listed with the reason, and keeps
  its flags. It writes only the stores whose flag changes, removes the
  matches of the changed files' samples and sets their batches to rematch.
  It leaves each file's calibration as it was fit, so run it before
  re-calibrating a TOF instrument's files. Run it with `DRY_RUN=1` first: it
  lists how many peaks each file would turn weak and writes nothing.
  `docs/maintaining.md` has the details.

- **The bench card counts each decoy arm's rows per tier.** With the decoy
  arms, the card gives each arm's committed rows at assigned, candidate and
  below assignability as counts, the main peaks and the rows with their
  isotope lines, beside the share it already gave. A diff against a baseline
  card lists each arm's counts per set and tier with the change, and the PR
  comment names the tiers whose count changed. A move of one row now shows.
  No target gates the counts (`tooling/assignment_compare/README.md`).

- **Target collections in an instrument's workspace.** The workspace scope of
  a new target collection now offers an instrument's workspace to anyone who
  edits it, so its acquisition batches can get targets without a global
  admin. The dialog no longer starts from a scope it does not list: Save waits
  until one is picked, and a collection of a workspace you cannot edit shows
  that workspace's name (#1909).

- **Download a batch's raw files.** Right-click a batch and choose
  *Download > Raw files* to get the raw file of every sample in the batch, as
  one zip, without selecting the samples first. A file several samples were
  cut from is in the zip once.

- **A bench card on a PR says when develop's baseline is not at the PR's
  merge base.** The comment adds one sentence under its "Since develop's
  baseline" line: how many develop commits lie between the baseline and the
  merge base, and on which side, since what develop changed in them reads
  on the card as the PR's. `diff.json` records it as `baseline.merge_base`.
  The gate's verdict is unchanged (#3362).

- **A target collection says which reference list it was built from.**
  `GET /api/target/collections` and `GET /api/target/collections/{id}` give
  each collection's `reference_source_name` and `reference_source_version`,
  both null for a collection someone built, and `reference_update_available`,
  true when another version of that list is loaded now. Only building a
  collection from a list will set the pair: a create or update request that
  sends it is refused with a 422. One migration adds the two columns.

- **The sample table says which samples have MS2.** A sample whose file holds
  fragmentation groups carries an MS2 tag beside its name, the *Samples*
  pane's header says how many of the batch's samples hold MS2, and an
  **MS2 groups** column, hidden by default, gives each sample's group count.

- **A bench card with the batch arm shows the batch peaks' level.** Under
  the arm's table, each set now gets one row: the batch peaks the pass gave
  a level, their split by level, the lifts by the fact that made each (a
  halogen lock, a stamped line, the label twin), the refutations by a
  stamped halogen line, and the members moved. `run.json` keeps every batch
  stage's counts, numbers only, beside its status and minutes. A ref whose
  pass has no level stage prints nothing new
  (`tooling/assignment_bench/README.md`, "The batch arm").

- **The batch peak reads serve each member's own reading and the vote's
  runners-up.** The members read of one batch peak serves, beside the
  formula, ion and role of each member's run row, the member's own:
  `member_formula`, `member_ion_formula` and `member_role`, which the
  batch's vote reads and which differ from the row's where a batch stage or
  a pin rewrote the member and left the row alone, and `pinned`, whether the
  member reads the identity the batch peak is pinned to. The series read
  serves each member's role in `roles`, beside `tiers`, also off an earlier
  run's snapshot. The batch ledger and series reads serve `alternatives`:
  the formulas the vote ranked after the consensus, by evidence, each with
  its evidence share and its members. No existing key changes.

- **`mascope-viz list`, `describe` and `chart`.** `list` names every chart
  kind with its tier and the question it answers; `describe CHART` gives
  its parameters (options, types, defaults, allowed values), the series it
  draws and its summary fields, and with `--json` the arguments that pass
  each default. `chart CHART` draws one kind over a scope's campaign store
  (`--sync` brings the store up to date first), writes it as PNG, SVG, HTML
  or the Figure's JSON, with its frame as CSV beside it, and prints its
  summary, its notes and the paths written as JSON. A list parameter is the
  option repeated and a window `FROM..TO`. A wrong parameter, a species the
  store does not hold, a chart limit passed, a normaliser it cannot divide
  by and an empty store each exit 1 with JSON that names the parameter.

- **A Density setting: Comfortable or Compact.** Settings in the Home menu
  has a **Density** switch beside the theme. Compact gives the tables shorter
  rows and the input fields less padding, so more fits on a laptop screen;
  text keeps its size in both, and the choice is kept in the browser.
  Comfortable is the default and looks as before. The composition search's
  m/z precision and formula range fields no longer cut off their placeholders
  at 1280 px wide: in a narrow pane the formula range takes a line of its own.

- **`mascope_viz` draws a digest into a bundle, and `mascope-viz digest`
  makes one.** A recipe names the charts of a digest and their parameters;
  four ship: `campaign` (every tier-1 chart), `weekly` (this week against
  the week before), `qa` and `composition`. `mascope-viz digest RECIPE`
  draws one over the scope's store into a new directory: every chart as
  PNG, SVG and interactive HTML, the data behind each as CSV,
  `summary.json` with the numbers a caption may cite, and `manifest.json`
  with the scope, the parameters, the store, the versions and what became
  of each section. A chart that fails is recorded and the rest is drawn,
  and a re-run never writes over a bundle. The report and the dashboard
  over a bundle come next.

- **A TOF calibration names the calibrant lines it did not get, and reads
  what sits beside each one it did.** The record lists every line of the
  collection the fit had no point for (`quality.missing`): not matched, or
  left out by the brightest-calibrant cap. Each point also reads its nearest
  other peak, in peak widths and intensity, and the 13C line of the peak
  1.003 Th below: how far it sits, in peak widths, and the centroid shift
  it would cause if unresolved, an upper bound where that peak is no line
  of the collection. The calibration dialog lists the
  missing lines and shows the readings as columns; the calibration trend
  says in what share of the files each line was matched; the calibration
  audit reports the readings per calibrant beside its presence. They are
  readings only: nothing is flagged by them, and the fit is unchanged.

- **A digest's report, `report.pdf`.** `mascope-viz digest` and
  `mascope_viz.digest.build` now write an A4 report into the bundle: a
  cover with the recipe, the scope and the server's provenance, the
  authored findings, one page per chart with its caption, a methods page
  and an appendix of the data files. A chart that fails is a page that
  says so, and the rest of the report is drawn. The same digest gives the
  same bytes. `--dpi` sets the charts' resolution, 200 by default, for a
  smaller file.

- **A digest's bundle holds its dashboard, `dashboard.html`.** One page
  that needs no server: the cover, the contents, the findings as the lead
  when there are some, every chart interactive (zoom, pan, hover values,
  a range slider under a series longer than a week) with its caption, and
  the manifest as the footer. It follows the reader's light or dark
  setting and reflows to a phone's width. plotly.js is inlined so the page
  opens offline; `mascope-viz digest --plotlyjs cdn` makes a file of well
  under a megabyte, and `--static` embeds the SVGs with no script, for
  mail. Names from Mascope are shown as text, never as markup. A chart
  over 5,000 marks is drawn at a coarser cadence, and its subtitle says
  so.

- **Find acquisition samples by a filter, across instruments and days.**
  `POST /api/samples/search` returns a page of the acquisition samples a
  filter selects, and `POST /api/samples/facets` counts them per instrument,
  chemistry, polarity, month, rounded m/z range, instrument type and method.
  The filter is one versioned JSON object (`{"v": 1, ...}`) with the clauses
  `datetime_utc` (a half-open range on the sample's start, `to: null` for no
  end), `instrument`, `chemistry`, `polarity`, `mz_range` (`covers` or
  `overlaps`), `instrument_type` and `method`. Every clause must hold, and a
  list inside a clause is any-of. A person finds the samples of the
  instruments whose workspace they belong to; an analysis copy is never
  found. Both routes take an API token, for the SDK.

- **TOF re-calibration transfers a calibration to the files of modes without
  calibrants.** `recalibrate_tof` gives an instrument's ambient and zero mode
  files a calibration transferred from their neighbours, once the refit of
  its reagent modes is done, from neighbours that are on target. The dry
  run counts what the step would do, a rollback undoes a transfer as it
  does a refit, and a second run does nothing.

- **The API counts each raw file's samples and lists them with their place.**
  Every row of `GET /api/sample/files` and `GET /api/sample/files/recent`
  carries `sample_item_count`: how many samples were made from the file in
  workspaces the caller can open. That is the workspaces they are a member
  of, or every workspace for a superuser. A global admin still sees every
  file, but is counted only their own workspaces' samples.
  `GET /api/sample/files/{sample_file_id}/items` returns those samples, one
  row each with its batch, dataset and workspace, the caller's own work
  before the acquisition workspaces. This is the backend of the coming
  Samples column in Raw files.

### Changed

- **TOF calibration finds its calibrants when the acquisition axis has drifted
  past 100 ppm.** It no longer looks for each calibrant within 100 ppm of where
  the file's own m/z axis puts it. It takes the axis on which the most
  calibrant ions agree within 15 ppm, looking 250 ppm either side of each
  calibrant, and 500 ppm when fewer than three ions agree within 250 ppm. A
  file whose axis had drifted past 100 ppm used to fit on too few lines, or on
  neighbouring peaks; it now fits on its calibrants. The record still measures
  the drift against the file's own axis, and says how the calibrants were found
  under `search`. The calibration dialog's refine window no longer limits a TOF
  search. TOF fits are made by version 3 of the calibration step.

- **The scheduled production security run now checks Turnstile.** `AUTHN-06`,
  which checks that a site with Turnstile on refuses a sign-in with no token,
  is now a non-mutating control, so the `--non-mutating` production run
  assesses it. Until now no scheduled run did: staging runs with Turnstile
  off. It is the one failed login the non-mutating set sends, and only on a
  site with Turnstile on: one request of the per-address login budget per
  run, for an account that does not exist.

- **The shipped charge-transfer chemistries are named for what they are.**
  The two shipped modes named *Ambient, negative* and *Ambient, positive*
  are now *Charge transfer (EASY-IC), negative* and *positive*, as the
  assignment profiles name them: read as an Orbitrap's, their electron
  transfer is the EASY-IC source, and "ambient" means an APi-TOF's own ions
  with no reagent. A start renames them in place under the same ids, unless
  another mode already holds the new name or acquisition batches are named
  for either.

- **The weekly weakened-target guard covers 13 controls, up from 8.** It now
  also serves the API docs and the static OpenAPI document at the paths
  `RECON-01` and `RECON-02` probe, drops HttpOnly and SameSite from the auth
  cookie (`JWT-04`), lets a client's own `X-Real-IP` reach the backend's
  limiter (`IDENT-01`), and raises `[meta] tus_max_upload_gb` above what
  `UPLOAD-02` declares. The last is made in the demo env's config layer and
  restarts the backend, so a run takes about a minute longer. The env's layer
  is put back when the healthy stack is restored, and on the backend's next
  start if a run was cut short. No configuration edit is left unwritten.

- **Each security assessment target reads its own accepted findings.**
  `run-assessment.sh --production` gives each deployment
  `PRODUCTION_BASELINE_DIR/prod-<NAME>.json` (default
  `/opt/pentest-runner/baselines`) in the new `MASCOPE_PENTEST_BASELINE`, and
  a missing file accepts nothing. Staging's origin pass now reads
  `baseline-origin.json`, which holds the `IDENT-02` acceptance, and its CDN
  pass `baseline.json`, now empty. Before, one `baseline.json` decided every
  run: an acceptance made for one target or vantage would have accepted the
  same finding at the others, and turned stale where the control passes.
  Update the runner together with the suite copies.

- **The demo dataset is now bundle v1.4.4**
  ([10.5281/zenodo.23984343](https://doi.org/10.5281/zenodo.23984343)),
  the raw files and reference data of 1.4.3 rebuilt with this release's
  isotope matching: an Orbitrap isotope line's ratio is read over the scans
  it shares with its ion's most abundant line. 607 dim isotope lines now
  read outside the isotope ratio tolerance and 27 lines score anew, for
  42,424 golden peaks against 43,004; every golden peak the two bundles
  share keeps its m/z and height. 56 ions change category and one is gone,
  for 17,394 against 17,395. The MS2 spectra keep their m/z and intensity.
  1.4.3 stays registered so a pinned run still resolves.

- **Peak assignment reads an isotope line's height at a tolerance each run
  fits from its own confirmed envelopes.** The fit score held every matched
  line to 5% of its predicted share and charged a missing line from an
  expected signal-to-noise of 3. On an Orbitrap a weak 13C line reads low, or
  is missing, because each scan keeps a peak only where it clears that scan's
  noise: on the assignment gate's sets a median 0.72 to 0.92 of the share at
  an expected signal-to-noise of 3 to 10, with most such lines absent. A run
  now measures, on the envelopes its target library and reference lists
  confirmed, how far below its share a 13C line reads at each
  signal-to-noise and how often it is there; a line costs nothing between
  that reading and its full share, and a missing line counts only where the
  file's lines are usually present. A file with too few such lines takes the
  measurement pooled with the files of its batch acquired at the same
  microscans and resolution, then the defaults. A TOF run fits one offset and
  one spread of its lines' reading instead. Stage A's rows, the untargeted
  search and its re-score all read the fitted tolerance, and a formula
  measured on its own afterwards reads the one its sample's latest run
  recorded, or the defaults where it has none. The run records what it fitted under `envelope_tolerance` in its
  configuration (`docs/user/how-it-works/peak-assignment.md`, *The fit
  score*).

- **What a list names a formula folds to one short line in the ledgers.**
  The name is cut short, with the list's tags beside it, and the name, the
  list and how many more names the run matched show on hover, so the ledger
  fits a narrower browser column. **Write listed names in full**, under the
  **...** menu, writes it out, in the sample's ledger and the *Batch peaks*
  ledger both.

- **A formula read through a secondary channel needs its molecule named
  elsewhere to reach assigned.** The formula search's reading through a
  channel the ionization mode treats as secondary, such as carbonate on a
  nitrate source or ammonium on a uronium one, is held at *candidate* unless a
  loaded reference list or the target library names the molecule, or the
  sample commits it through one of the mode's own channels. Its own isotope
  lines no longer lift that hold: a 13C line gives the ion's carbon count, not
  which molecule clustered, and benzene and methanol read through carbonate
  reached *assigned* on that line alone. The lines still count toward the
  row's evidence. A list's own reading through a channel the run opened keeps
  its rule. The tiering rule set is 11.

- **A settled same-ion record names the rival the sample shows.** Where a
  row's ion reads as several molecules and nothing is left in doubt, the
  `same_ion_settled` record now names a reading the sample also shows before a
  sharper one it does not, with the partners' `ratio` and what settled it, and
  the run's `shown_rival_weighed` counts it. No tier moves.

- **A batch of Orbitrap and TOF files keeps a batch-peak ledger per instrument type.**
  An Orbitrap's intensities are heights and a TOF's areas, so the fold no longer puts the
  two in one batch peak: each type's samples fold into batch peaks of their own. The
  *Batch peaks* ledger then offers **Orbitrap** or **TOF** and shows one at a time, and the
  batch chart draws only that type's selection. The ledger route and the SDK name each
  batch peak's `instrument_type`. A batch of one instrument type folds as before; an
  older mixed batch separates on *Rebuild batch ledger*.

- **An ion's rows are its lines, said where a model reads it.** The column
  meanings of the matched ion and compound say that their rows are the
  ion's isotope lines; `reduce` answers `lines_mixed` when a statistic of
  an intensity by ion or compound, or filtered to one, took several lines
  together, and its tool text says how to rank ions without mixing them (a
  sum by sample and ion, then a reduce of that Frame by ion), how to keep one
  ion's line, and how to see groups past `top`; the `session` tool says it runs nothing, so a model with no
  shell computes with `reduce` instead of asking it for Python. The second
  matrix row named the wrong top ion three times this way, and spent calls
  on the session tool.

- **Peak assignment reads a dim Orbitrap isotope line at its mean per
  scan.** A scan keeps a dim line only where it clears the scan's noise, so
  the peak list reads it low by the scans it missed, and the scans that keep
  it read it high. On a file whose peaks carry their scan counts, the fit
  score estimates the line's mean over every scan from its count and its
  signal-to-noise (the censored-normal estimate), reads it against the main
  line read the same way, and holds it to its share; the untargeted search's
  40% window reads the same share, and its lower end does not follow the
  file's fitted response for such a line, since the estimate has already
  taken that loss out. A missing line counts against a formula as before,
  from the presence the run measures from its own envelopes; that
  measurement, and the low reading it fits, stay the reading of every line
  of a file without the counts
  (`docs/user/how-it-works/peak-assignment.md`, *The fit score*).

- **Confirming on a reference standard, MS/MS or orthogonal evidence needs a
  structure.** Those are statements about a structure, so the verify routes
  answer 422 to such a confirmation without a `claimed_inchikey`, and the SDK's
  `peak_assignments.verify` raises before sending it. One MS/MS loss, or
  orthogonal evidence for a class, names a class instead, with no InChIKey. A
  confirmation on the isotope/adduct pattern or a visual check needs none.

- **A shifted decoy run opens the channels and claims the reagent lines its
  control did.** A decoy moved 0.35 Da (`mz_shift_da`) looked for the source's
  own ions on the moved axis and found none there: it searched only the mode's
  own channels, and offered the source's brightest ions to the stages as
  analytes. The secondary channels' carriers and the reagent pre-pass's lines
  are now looked for on the axis as stored, so a shifted arm differs from its
  control only where the sample's formulas sit. The arm's record says so
  (`source_ions` in `decoy_arm`).

- **Recalibration weighs verdicts by their evidence.** A refit of the
  confidence curve from verdicts counts a reference-standard or MS/MS
  confirmation in full and an orthogonal, pattern or visual one less, in the
  fit and in the calibration error it reports before and after. The curve
  records the weights it was fit under.

- **A fleet rollout names the servers whose units are outdated.**
  `tooling/fleet/update.yml` prints a note for a server whose doctor flags its
  systemd units or their copied scripts `OUTDATED` after the update, and says
  to re-run `mascope prod units install` there. The rollout carries on as
  before: the flag does not change the doctor's exit code.

- **One spelling for a doubly charged ion, and no misleading ones.** The
  Ionization Mechanisms tab saves `[M+H+H]2+` as `[M+2H]2+`, so the same ion
  cannot be added twice. It refuses `[M+H]2+` and `[M+H2]2+` with a message
  that names `[M+2H]2+`: a proton, an alkali metal, a halide, ammonium, nitrate
  or silver carries one charge. It also refuses a removed proton beside an
  added species (`[M+H2O-H]-`), which is not a neutral loss. `[M+Ca]2+`,
  `[M+H+H+Na]3+`, `[M+H-H2O]+` and `[M-H-H2O]-` read as before.

- **The Orbitrap m/z calibration leaves out its brightest calibrants, and
  reports the offset its calibrants carry.** A calibrant line carrying more
  than 28 % of the ion current reads 0.6 to 4 ppm above the weaker lines of
  its file on the assignment gate's Orbitrap sets, and a fit that is the
  median of its lines lands between them. Such a line is now left out of the
  fit; on a file calibrated range by range, by its share of its own range's
  ion current. Two new optional fit parameters set the cap,
  `calibrant_tic_share_max` (28 % on an Orbitrap by default, off on a TOF)
  and `peak_intensity_max` (off), and a line over either is left out. A cap
  that would leave too few lines for a fit is set aside, and the fit made on
  every line as before. The fit's quality block records the cap, how many
  lines it left out and whether it was set aside (`calibrant_cap`), and an
  Orbitrap fit's block also reports, without applying it, the offset in mDa
  beside the factor over the calibrants it kept (`offset`), or why the
  calibrants span too little to tell the two apart. Peak assignment's mass
  gate leaves a source line over the same cap out of its calibration, and its
  record counts them (`reagent_capped`).
  A new fit moves only a file whose calibrants include such a line; a file
  already calibrated keeps its axis until it is fitted again
  (`docs/user/how-it-works/calibration.md`, *The brightest calibrants are
  left out*).

- **Sulfur and odd nitrogen need corroboration in an atmosphere.** In ambient
  air, chamber and indoor air, a searched formula with sulfur, or with two or
  more nitrogens and fewer than two oxygens per nitrogen, stays at *candidate*
  until a second channel, a series of its batch, or its own 34S or 15N line
  sees it (*needs corroboration here*); uronium asks it of sulfur. Tiering rule
  set 15.

- **A TOF searches within its own measured width.** Where a run measured a TOF
  sample's mass-error width, the untargeted window narrows from 10 ppm to the
  sample's offset plus six widths. A window set for the run stands.

- **Fewer false probable blends in the batch ledger.** The probable-blend
  test now skips two formulas when the smaller holds under 3% of the batch
  peak's samples at candidate or better, or the two together under 60%. A
  parting in acquisition time must also step the peak's level by 1.25 times
  where the reading switches. On a copy of real batches the flags fell from
  92 to 57. The ledger's `blend` record carries `shares` and the time
  reading's `level_step`. A batch shows the new flags after
  *Rebuild batch ledger*.

- **Peak assignment reads one formula's isotope lines the same way
  everywhere.** Stage A, the re-score of the search's readings, the
  composition fit and every isotope-line check now predict a target ion's
  lines at the file's own resolving power, as the untargeted search predicts
  a candidate's. Before, Stage A read a TOF file's lines merged at a fixed
  resolving power of 10,000 and an Orbitrap file's lines one isotopologue at a
  time, so one reading could be ranked on one envelope and tiered on another.
  A list compound's own isotope lines now count against a rival where their
  mass error follows the compound's within three mass widths, the bar the mass
  gate reads an isotopologue at, and at the expected signal-to-noise the run
  counts an absent line at. A reagent ion's isotope line takes the nearest peak
  in its window rather than the brightest.

- **Peak assignment holds an isotope line's height to the search's cut.**
  Stage A and the re-score of the search's readings take a peak for an ion's
  line when its height is within 40 % of the line's share, opened downward on
  a file with a measured response, the cut the untargeted search reads a
  candidate's lines by. Before, they held it to the match parameters' isotope
  ratio tolerance (0.2 on an Orbitrap), so a merged Orbitrap line that read
  low, such as a siloxane's silicon lines, left its ion and was read as a
  compound of its own. Target matching keeps the isotope ratio tolerance.

- **Every way a sample's peaks are assigned runs the same stages.** An
  assignment run, the ingest fold into the batch ledger, the batch's *Search
  untargeted*, the measurement of a batch decision on each sample (the
  search's, *Detect series*' and an import's), and a person's choice by hand
  or with *Use this* on a batch peak now go through one declared list of
  stages, from reading the sample's chemistry to keeping the result. An
  assignment run's output is unchanged. The batch ledger's tiers move: a
  peak the batch search reads or measures, a series or an import measures,
  or the ingest fold assigns now holds the tier an assignment run of its
  sample gives the same reading, the tiering rules' caps included, where it
  used to take its fit's band alone. A lone faint reading is held at
  *candidate* (*one peak only*) in each sample, as a run holds it.

- **A bench card on a PR tells the branch's gate misses from develop's.**
  Against a card of develop, the gate line splits the misses into new ones,
  develop's, which develop's card misses too, and the ones the branch fixed,
  and passes with no new miss: `GATE stage3: PASS for this ref - 0 new, 5
  develop's (...), 0 fixed`. A shared miss the branch makes worse counts as
  new. Develop's own card, and one with no baseline, keep the absolute line.
  A PR whose merge base is newer than develop's rolling baseline is compared
  with the newest card of develop behind its head, named by its commit,
  instead of getting no diff (`tooling/assignment_bench/README.md`, "The gate
  against develop"). `compare_runs.py` takes `--absolute-gate` to judge a
  card alone while it diffs.

- **The batch's steps run as stages of one fixed order.** Water ladders,
  known species, the untargeted search, the isotope lines (strip, then
  stamp), the series, the co-variation, the ratio stability, the batch
  checks and the probable blends now run in that order, so the order the
  buttons are pressed in no longer changes the batch ledger. Each step's
  button starts the stages at its own, or at an earlier stage that is not
  up to date, and the stages after it run again on what it wrote.
  `POST /api/batch-peaks/batch/{id}/run-stages` starts them at a named
  stage, or at the first stage that is not current, and the batch ledger
  read says where every stage stands (`stages`, `stale_stages`): a sample
  folded in again, a rebuild, an engine's batch result imported, or a pin
  on a batch peak and its release makes every stage that ran stale, and a
  stage that stops partway is stale itself. While the stages run, every
  step's button, a rebuild and an import are refused, naming the stage. A
  pass started from another button runs the search, and the series, on the
  settings each last ran with on the batch. Running the stages again brings
  a sample folded in since up to the batch's readings: its rungs and
  known species claimed, its rows stripped to their parent's line, and the
  search's compositions measured on its members that read nothing.

- **What a batch stage writes in a sample is judged as a run judges it.**
  After a stage rewrites a sample's members, the sample's readings are
  judged again through the same stages a run of the sample goes through,
  and each member the batch wrote takes the tier the run's rules give its
  reading: a reading another channel of the same compound corroborates is
  lifted, and the mass gate and the other caps apply to a known species'
  claim, which a step used to put at candidate directly. A series that
  proposes the formula a member already reads now lifts the member right
  after *Detect series*, with no new run. Each member a stage rewrote
  carries the stage's mark, and the ledger's records carry the version of
  the stage run that wrote them.

- **A pass of the batch stages is one batch run.** Each step's button on the
  *Batch peaks* ledger starts a pass at its stage, and the pass is now one
  run in the run selector, with one snapshot, where it used to add up to
  eight. The history keeps the last five passes before the current one, not
  the clicks of one. The run lists every stage it ran, with its status,
  start, end and result, and a pass that a cancel or a server shutdown
  stops is closed as cancelled instead of holding the batch until a restart.

- **Peak assignment reads "the same ion", "a second channel" and "the
  sample shows this molecule" one way everywhere.** Two list compounds that
  make one ion through two channels are one candidate on their peak, not two
  tied rivals, and a target library's rows show the other readings of their
  ion as a reference list's do. Such a row's identification level is then
  4a, its split pinned by the library, where it read 4b when its ion could
  hold another channel's reagent unit. A reading through a secondary channel
  is held at *candidate* by one rule, read once after the partner gate has
  settled the readings: a partner is the same molecule committed at
  *candidate* or better through one of the mode's own channels, from either
  stage, where the search's rows used to count any tier of their own stage
  alone. The fragment claim reads what the sample shows after the mass
  gate's check, as the other passes do. Tiers can move on samples with
  secondary channels.

- **One mark, one meaning in the assignment views.** Each batch reading in the
  *Batch peaks* ledger's **Across the batch** column, and on the inspector's
  batch lines, is now a small square badge: its glyph says which reading it
  is, no two readings share one, and its colour says what it does to
  confidence - green supports, amber holds back, teal drifted, grey moves
  nothing, an outline is a person's change. The tier chips show a dot in place
  of an icon (filled, half, a ring, a dashed ring for *unassigned*), the
  reagent and artifact chips a purple that reads on both themes, and an
  unjudged row no verdict mark at all. A batch-level verdict that reaches a
  sample is its own icon with the batch's **#**. The tier help card has a
  legend of the marks.

- **Peak assignment reads one measurement model per run.** The centre a mass
  error is read from, the width it is judged in and the tolerance a line's
  share is read at are one model, fitted after Stage A and again on the run's
  corroborated readings. Where the second fit moves the centre or the width
  by more than a quarter of a width, every row is scored again at it before
  any cap, its P(correct) and its stored alternatives' fits with it;
  otherwise the run stays at the first. A row's fit score and its
  *mass z* are now read at the same centre and width, and the search's
  readings are re-scored at the run's model instead of one fitted on the
  readings themselves. A run whose readings are too few for the second fit
  now caps at the first, where its mass gate used to stand down. The run
  records the model once, as `measurement_model` in its configuration, in
  place of `pattern_scoring` and `mass_calibration`; an older run is read
  at what it scored at. A decoy scores and caps at its control's model,
  and a decoy of a control from before the record is refused.

- **The peak inspector answers first.** The card opens with the answer - the listed name
  and its list, the formula, the ion line (mechanism, ion, m/z, line) and one row of
  chips for the tier, the level and the verdict - then a **Why** box titled for the tier.
  The box draws the row's evidence against the run's own tier bands, gives the product
  of fit and plausibility, and lists the reasons in one line each, those that hold the
  tier back first, with the number each turned on; a click shows the run's sentence. A
  second channel or a series lists the batch's rows it spans, each m/z a link to its
  peak. Four tiles say the mass error, the isotope lines found, the confidence (a tie
  written out) and the batch. The isotope pattern (now a stick plot over a list that no
  longer scrolls sideways), the alternatives (with *Use* always shown), the batch's
  readings and the identification level fold under one line each, and the verdict bar
  stays at the card's foot. A change by hand reads as one line with its action
  (*Undo*, *Release*), its full account on hover. *Find more* is now *Find other
  formulas for this peak*, and the search pane carries the same title.

- **The peak inspector says which run it reads, and offers only what you may do.**
  On an earlier run or a decoy, a notice under the answer names the run or the arm,
  the verdict bar is disabled with its reason, and *Use* and *Undo* are hidden. A
  viewer sees the recorded verdict and no controls, checked before anything is
  offered rather than after the server refuses. The sections show placeholder lines
  while the detail loads; a peak with no ledger row says so, with its m/z and
  intensity, and offers *Find other formulas for this peak*; and a card opened from
  the *Batch peaks* ledger names the sample it shows, with *Other samples* to step
  through the others that hold the batch peak.

- **A pass given no settings runs on the batch's, not on each stage's last run.** A
  pass of the batch stages started without settings used to run the search and the
  series on whatever their own last run on the batch recorded, so who pressed the
  search last decided the next pass. It now runs on the batch's saved settings.
  Settings sent with one request still override them for that pass, and its run
  records that they did.

- **The nine batch-stage buttons are gone.** *Rebuild batch ledger*, *Search untargeted*,
  *Detect series* and the other per-stage buttons are replaced by *Assign batch*, which
  runs the stages in their fixed order as one pass. Starting the pass at one stage moves
  to *Advanced › Run from a stage* in its menu, shown with the new setting *Show
  assignment stages* (off by default). The untargeted search has no dialog of its own
  any more: like every stage of the pass, it runs on the batch's saved settings. The
  per-sample *Assign peaks* is now *Assign sample*.

- **Assign batch's Details and Run history replace the batch run selector.**
  **Details**, beside the batch's assignment status, shows the pass the
  batch stands on: its stages under the four phases, each done, running
  with its share done, failed with its error, out of date with why, waiting
  or not run, a one-line result for each finished stage, the change the
  pass made to the tier counts, and the settings it ran under. **Run
  history** names each run as a person meets it: *Assignment*,
  *Assignment from a stage (Detect series)*, a stage's own name for a pass
  its API route started, *Import*, *Rebuild* or *Folded samples*. Picking an
  earlier run shows its ledger read-only, and the bar then says *Viewing run
  #N · read-only* with **Back to current**.

- **Editing a calibration collection asks for a recalibration.** Changing the
  compounds of a collection an ionization mode calibrates on now marks the
  batches of that mode's files "recalibrate", not "rematch", as pointing the
  mode at another collection does, so their status icon offers to
  re-calibrate them. A collection used only for matching still marks its
  batches for rematching. The calibration column marks a TOF file fitted on
  an older version of its calibration collection in amber.

- **The sample and batch ledgers read alike.** The *Assignments* ledger of a
  sample and the *Batch peaks* ledger of a batch are now one ledger in two
  scopes, with the same column names in sentence case and formulas in the
  monospaced face. An empty cell is blank in both, with no dash and no
  *unassigned*. An unfolded isotopologue line is named by its substitution,
  such as *[13C]* or *[81Br]*, wherever the run, the batch's stamp, its strip
  or the compound's record of its lines names it; *M+1* only where nothing
  does. The tier chips filter by several tiers at once in both ledgers, and
  the batch ledger's Tier column loses its filter menu. The Verdict column
  sorts in both. A ledger that fails to load says so in place of its table,
  with the tier chips still usable, and its count moves into its header
  line in place of its own breadcrumb.

- **The assignment ledgers have a filter bar, and remember it.** A search box
  above both the *Assignments* and the *Batch peaks* ledger finds a formula, a
  listed name or an m/z: within the run's own mass gate in a sample's ledger,
  within 5 ppm in the batch's. A thin tier bar draws each tier's share over
  the tier chips; a tier with no rows has no chip, and the reagent and
  artifact chips sit apart. **Show** replaces the cog: isotopologue lines,
  roles, stripped rows, the batch's flags with one badge kind at a time,
  engine readings, the verdict filter, now in the batch's ledger too, and
  **Group by**. **Export ledger (CSV)** and **Write listed names in full** are
  under **...**. Every choice, the search and the chips included, is kept per
  ledger through a switch between the sample and the batch and a reload;
  before, all but the listing switch reset on every switch. The batch's
  Formula column loses its filter menu to the search.

- **The shipped Uronium, positive chemistry calibrates files whose scan window
  starts above the urea series, and searches ammonium adducts.** Its calibrant
  collection carries, behind the protonated urea monomer, dimer and trimer, the
  cyclic siloxanes D3 to D8 and caprolactam, which a uronium source's
  background carries: a siloxane is fitted on as its protonated ion and its
  urea adduct, caprolactam as its urea adduct (m/z 174.124). A file is fitted
  on the ones it holds. On the demo dataset's 81 uronium files of a window from
  m/z 122, which hold no usable urea line, none calibrated under the shipped
  chemistry before. The chemistry also declares `[M+NH4]+`, which 27 % of the
  demo's uronium golden rows are. A server brings its existing Uronium,
  positive mode onto the new mechanisms at its next start, as a new version
  where files were processed under it, and those files keep their results
  until they are processed again. The same start brings the shipped
  calibrant collection up to date, so every batch holding Uronium, positive
  files is flagged *recalibrate* after the upgrade. Caprolactam ships as a reference list of its
  own, tagged `background` as the siloxanes are.

- **Assign sample opens on the batch's settings.** The per-sample launcher used to
  open on each user's own remembered settings, shared with the composition search.
  It now opens on the settings of the sample's batch every time, and a change made
  there is that one run's, recorded in the run and not remembered. Settings the
  batch saved that the dialog does not show, such as its tier bands, go into the
  run as well. The composition search keeps its own remembered m/z precision and
  formula range, and resolves an empty field with the batch's chemistry profile
  and context; a profile or context remembered from the old launcher is dropped.

- **A mode's diagnostic collection edit no longer flags analysis batches.**
  An analysis batch is matched against the collections a person gave it, so
  changing only a mode's diagnostic collection leaves it as it was and flags
  only the daily acquisition batches for re-matching. A change of the mode's
  mechanisms or calibrant collection still flags every batch with samples of
  the mode, and re-matching or re-calibrating an analysis batch still moves
  its samples onto the mode's new version while its collections stay.

- **Assign a sample again before searching its batch, where its run is from
  1.16.1 or earlier and measured nothing.** Such a run recorded the centre
  and width it scored at apart from the calibration its mass gate capped at.
  The batch's untargeted search reads it at the first alone, so where its
  known compounds matched too few library ions to measure the sample (a TOF
  sample with a thin library is the usual case), the search caps none of
  its rows off calibration and gives them no mass z. Run *Assign sample* on
  such a sample once after the upgrade; *Assign batch* alone does not
  replace the run. `docs/maintaining.md`, "Samples assigned before the one
  measurement model", has the query that lists them.

- **The series may move a batch peak with isotope lines to another reading of its ion.**
  Since the series yielded to the isotope lines, a batch peak whose lines were
  stripped or stamped kept its reading against every series proposal. Its lines
  are predicted from its ion alone, though, so a proposal of the same ion through
  another ionization (C6H6O with formate and C7H8O3 deprotonated are both
  C7H7O3-) leaves nothing for the isotope lines to read again. The series now
  measures such a proposal as any other. If the peak moves, its isotope-line
  records and its lines' records stay and name the reading it holds now. A
  proposal of another ion still yields, and a completed *Assign batch* still
  leaves every stage current.

- **One set of rivals per peak, measured at the model the run caps at.** A
  committed row's rivals are now the other ions the run measured on its peak,
  each measured once the way a list compound is, and read at the measurement
  model its caps read. Its confidence, its tie, the count of formulas its
  evidence could not separate (*rivals left standing*), the shortlist share of
  the `stage_b_confidence` option and the rivals its identification level
  lists all come from that one set (`provenance.rival_set`). A run that takes
  its second model reads a list compound's confidence, tie and density at it,
  and a list compound's rivals from the formula search are measured beside its
  own. With `stage_b_confidence` on, the option is no longer reported only: a
  shortlist formula that the evidence cannot separate from its winner counts
  among the winner's *rivals left standing*, which can cap the winner at
  candidate. The identification level's rules version is 2.

- **A TOF calibration is held to a tighter quality bar, judged by its
  model.** A TOF fit is now flagged below the bar when its mean m/z error
  after calibration is above 7 ppm, where the limit was 10 ppm. It must also
  keep one calibrant ion more than its model has parameters: three for the
  square-root model and four for the three-parameter one, where any two
  ions were enough. The limits come from the fleet's TOF baseline. The bar
  stays warn-only unless a server sets `calibration_quality_gate` to
  `enforce`.

- **The assignment ledgers show one column set per scope, and quieter rows.**
  A sample's **Assignments** ledger and the batch's **Batch peaks** ledger now
  share the columns Plot, m/z, Compound, Ion, Intensity, Tier and Level, and
  the batch's adds Samples and **Across the batch**. Compound
  writes what a list or a target names the formula under it, in place of the
  *Listed as* column. Ion is the mechanism, with a **×N** pill where the
  sample reads the neutral through N channels, or the batch peak's ion.
  Intensities read as compact numbers (`8.31k`, `1.20M`) beside a log-scale
  bar. The batch's readings, whose co-variation, facts and continuity columns
  are gone, are at most three badges in Across the batch, the ones that hold
  the reading back first, then `+n`. A rule that holds a tier down is a mark
  on its chip, and an imported engine's tier and level are a second, outlined
  chip behind **Show › Engine tier** rather than columns. Both ledgers open
  sorted by intensity, brightest first. A caret with the line count unfolds
  one isotopologue family, and its lines are sub-rows with their label, m/z
  and intensity only. Clicking an m/z opens the peak in the inspector, in the
  batch's brightest sample there. A row's action (Curate, or the brightest
  sample) shows on hover, on focus and on the selected row. A narrow ledger
  drops the level, the samples, the badges and the bar, in that order.

- **A reference standard alone now states level 2b, and MS/MS says what it
  showed.** A confirmation on a reference standard states level 1 only with an
  independent line beside it. A confirmation on MS/MS or orthogonal evidence
  needs an `evidence_detail`, and the verify routes answer 422 without one; a
  pattern confirmation without one states 4b. A batch import whose
  `engine_level` is 1 is refused: level 1 is assigned in review, never by an
  engine.

- **A re-run sample is behind its batch only when it read older decisions.** The
  batch's assignment status counted every sample re-run since the last pass as
  re-run, even one whose run read the pass's own decisions. It now compares the
  batch stage versions each sample's newest run recorded with the stages' versions
  now, so a sample re-run after the pass that read the current decisions no longer
  makes the batch look behind. A run from before runs recorded what they read
  still counts by its time.

- **The Batch peaks notice names an earlier run as Run history does.** Viewing an
  earlier run, the notice over the ledger gives the run's number and Run history's
  label, such as *Showing the ledger as run #4, Assignment from a stage (Detect
  series), left it, read-only*, in place of its own words for each kind of run
  (#3420).

- **A batch series no longer lifts a faint lone peak to assigned.** A
  homologous series of the batch still counts as a second observation of a
  formula found on one peak, but only on a peak with a signal-to-noise of 4
  or more. Under 4 the row stays a candidate, and its reason names the
  series, the floor and the peak's signal-to-noise. A row with no
  signal-to-noise recorded is lifted as before. The tiering rules are now
  version 16.

- **The demo dataset is now bundle v1.5.0**
  ([10.5281/zenodo.24526135](https://doi.org/10.5281/zenodo.24526135)),
  1.4.4's raw files rebuilt with this release's peak detection and a
  corrected seed. Every Orbitrap peak store now says how many of its averaged
  scans hold each peak (`n_scans`, `n_scans_total`), which 1.4.4's stores left
  empty. Five uronium targets that read a lighter oxygenate's urea adduct as a
  nitrogen-bearing neutral's ammonium adduct now name the oxygenate (C9H18O to
  C9H18O4, C9H20O3), m/z 171.1492 is C9H18N2O through `[M+H]+`, and C9H15NO
  and C6H17NO4 (triethylene glycol's ammonium adduct written as a neutral) are
  gone. 41,425 golden peaks against 42,424 and 17,435 ions against 17,394:
  every row that left or arrived is one of those compounds, and every golden
  peak the two bundles share keeps its height. The seed now carries the
  shipped reference lists, so the Docker demo's rebuild reads them as
  `mascope demo --rebuild` always did, and takes about three times as long;
  the reproducibility workflow gives it 90 minutes. 1.4.4 stays registered so
  a pinned run still resolves.

- **The inspector card's four measurement tiles are titled.** Each tile names what it
  measures: *Mass error*, *Isotope peaks found*, *Confidence* and *Batch*. The batch
  tile shows the samples its batch peak is in and the batch's readings as two labelled
  lines, and a tile with nothing to show says why on hover instead of a bare dash.

- **The peak inspector says when a sample has no run of its own.** A sample served from
  the batch ledger shows a note under the answer, with **Assign sample** beside it. The tier's
  reasons, the other channels, the identification level and the isotope lines not found
  each say in their place that they come from a run of the sample. In the Sum spectrum,
  the predicted isotope pattern is placed by the inspector's measurement and its hover
  says it is predicted and not measured in this sample, instead of circles sitting on
  the measured peaks.

- **The ratio-stability hover says which pair's grade it shows by the grades' order.**
  It used to call that pair the batch peak's "most alarming" one. The inconclusive
  grade now reads as neither flat enough to be stable nor drifting or jumping enough
  to be drift or unstable, and the batch pass's summary counts unstable pairs by that
  name instead of "red".

- **The inspector card names the batch's consensus when the batch ledger opens it.**
  Opened from a *Batch peaks* row, the card's line under the chips now names the batch's
  formula, its tier and how many samples hold the peak with the share of their formulas
  that agree, then the sample shown and whether its own run agrees, reads another
  formula, reads none, or meets a consensus that is not settled. Before, a sample whose
  run read another formula headed the card with no word of what the batch settled on.

- **Across the batch's "+n" opens the row's badges.** In the **Batch peaks**
  ledger, a click on **+n** (or Enter on it) opens a popover with every badge of
  the row, each followed by its reading in words, in place of a text-only
  tooltip. A badge there does what it does in the row: ratio stability opens
  its pairs, and a series, co-variation or batch-facts badge opens its rows.

- **A peak assigned by hand as an isotope line folds under its compound.** When the
  sample's run holds the main line of the same formula and adduct, the line is linked
  to it: it folds under that row in **Assignments** and shows its level, and keeps
  the tier its own evidence gives it. A main line assigned by hand later takes such
  lines too. When the run holds no such main line, or more than one, the line stands
  on its own, and the message says which case it was. Replacing the main line's
  compound no longer unassigns a line assigned by hand: it keeps its formula and
  stands on its own until the compound comes back.

- **Assignments shows the row a hand assignment wrote.** After **Use** on a
  close alternative or the hand button of the formula search, the ledger opens
  the family the row folds into, selects the row and scrolls to it, without
  shutting a family you had open. An isotope line folded under its main line
  carries the hand mark when a hand edit wrote it, and its hover says whether
  a person assigned it or the hand assignment of its main line claimed it.
  When a tier chip, the search, the **to verify** chip, the lens or a choice
  under **Show** hides the row, a note under the filter bar names that filter.
  The ledger's rows carry `manual_action`, the hand edit that wrote a row.

- **Peak assignment reads each formula-shape rule from one table, and only a
  reference list spares a row a cap on its composition.** No element ratio
  rejects a formula any more: the composition search now proposes sulfur
  formulas under ten carbons, chlorine and bromine formulas under twenty
  wherever its element grid holds them, and formulas with no carbon at all,
  which the carbon-free cap holds at candidate. The chemistry context's ratio
  windows weigh a formula down instead of rejecting it, and do not judge a
  compound a reference list names or a formula you assign by hand. A compound
  only your target library names is now capped like any other row, and still
  shows its match; a radical is capped whoever names it. Runs record tiering
  rules version 17. See "Why a row holds its tier" in
  `docs/user/how-it-works/peak-assignment.md`.

- **The bromide and iodide profiles no longer search chlorine or bromine.**
  Their element grids held them, and read the reagent's own ion as a
  halogenated molecule: a molecule seen through `[M+Br]-` has the mass of that
  molecule with HBr added, seen through `[M-H]-`. A halogenated compound in
  those runs is read from a list, or from its chlorine twin line on a bromide
  source.

- **Group by draws its group lines as headers.** A group line in the assignment ledger
  is now bold on a shaded ground of its own, its count in a badge, and no longer shows a
  tier: a group has no tier of its own. The count reads as the ledger's header does: in
  batch peaks in the batch scope, in peaks in a sample. Every row under it carries a bar
  on its left edge, so it is plain which rows a group holds.

- **The peak inspector reads a reagent or artifact row.** Such a row commits no
  formula, and its card was nearly empty. It now says what the row is and which
  claim took the peak, shows its mass error, intensity, isotope lines, the run's
  calibration anchors and the batch, and gives one line for each reading it has
  none of: no tier contest, no rivals, no identification level.

- **A compound only your target library names keeps its peak, not its word.**
  The library is yours to write and can hold anything, so naming a compound
  there no longer counts as a second observation of it. Such a row now
  helps measure the run's calibration, and escapes the distance cap, only
  where an isotope line of it tracks its mass error. On one peak with no
  second line, no second channel and no series it is held at candidate
  (*one peak only*), and it no longer carries the *on a list* reason. On an
  assigned neighbour's isotope line it is read as that line. Otherwise it
  still shows its match, and still keeps its peak against the search's rivals, the
  source's ladders and the batch's claims. A compound a reference list
  names too is treated as the list's. Tiering rules version 18.

- **A sample with no run of its own shows its batch peak's level, marked as the batch's.**
  The sample ledger's Level column and the inspector's Identification level section
  read the level from one rule: a live verdict's (the sample's own, else a batch-level
  one that reaches the row), else the run's, else, on a row the batch ledger serves,
  the batch peak's own. Every level
  from the batch now wears the batch's `#` mark, a batch-level verdict's included, with
  a hover that says whose it is. Where such a row shows no level, the card says the
  true reason: the sample has no run of its own, not that the batch states none. The
  API serves the batch peak's level on such a row as `batch_level`.

- **The inspector's Why box says what holds an isotopologue once.** The line above
  the evidence bar reads only *Held at candidate with its M0*: the M0's reasons are
  in the list below. Where a rule caps the M0, the hover of the tier chip on the card
  also names what holds it. *follows its M0* now reads *inherits from its M0*, and
  *expected line absent* reads *expected isotope absent* and names the isotope the run
  looked for: *[81Br] at 97.3%*.

- **The inspector card says why an isotope was not asked for.** The Isotope
  pattern section gives the abundance under which the run asked for no isotope
  at this peak, with the M0's signal-to-noise and the threshold behind it. Each
  isotope's hover gives its outcome and the numbers it was asked at. A row with
  nothing asked gives the signal-to-noise threshold beside its M0's own. The
  isotope tile, *Isotope peaks found*, counts the peaks found of the isotopes
  asked. The tile and the section call them peaks or isotopes, not lines.

- **The calibration dialog labels its signal-to-noise column *SNR*.** It read
  *S/N*. The app and its user docs now abbreviate signal-to-noise one way.

- **The hand mark stands right of the tier and the level.** In a sample's
  **Assignments** and in the inspector, the hand of a row assigned by hand
  came between the two chips. An isotope peak's hand no longer has an outline.

- **After Assign batch, a sample with no run of its own states identification levels.**
  The batch already stated a level for each reading when it folded a sample or judged it
  in a pass, but did not keep it. It now keeps the level with the sample's peak. The
  sample ledger and the inspector show it with its why and what would lift it, marked
  with the batch's `#`. The why says the fold or a pass stated it. The batch ledger's
  split over its samples counts these levels, and the level popover says how many are
  the batch's. They count in no consensus vote and move no tier. The batch peak's own
  level still reads only the samples' runs. A sample folded before this update gets its
  levels when a pass next judges it or it is folded again. In the API, a derived row's
  `batch_level` says in `about` whether it is of this sample's peak (`member`) or the
  batch peak (`batch_peak`), and the level and member reads carry `level_source`.

- **A second channel no longer counts when both peaks are isotope lines of
  the same other compound.** Two compounds of one mass overlap in every
  ionization channel, so the second match is no independent evidence:
  C7H12O8, for example, weighs the same as the siloxane C6H18O3Si3 with one
  30Si atom. A line counts only where the run finds it and the match keeps it
  on that peak. The two rows stop supporting each other, so one can drop from
  assigned to candidate; the rule raises no tier. The peak inspector's **Why**
  box lists **channel not counted** with the other compound, its line on each
  peak and the channel, and `provenance.uncounted_partners` records them. The
  tiering rules are now version 19.

- **A peak's rivals are every formula the search scored for it.** A row's
  rival set held only the formulas the search's own ranking could not
  separate from the reading, at the first measurement model. A formula it
  ranked further behind was never a rival, even where it tied the reading at
  the model the run's caps read. Every formula the search scored beside a
  reading is now measured at that model, and those that tie there count as
  *rivals left standing*, so more crowded peaks are held at *candidate*. A
  reading's confidence is its share among all of them, so it reads lower
  where there are many. Batch decisions measured on a sample weigh the same
  rivals. Tiering rules version 20.
- **A formula whose line fails its match limits is no rival.** A formula the
  search had named as a rival counted even where its own line on the peak was
  turned away, such as a two-bromine ion on a peak whose pattern shows one.
  It now counts only where that line passed, the rule every other reading
  already followed.
- **The identification level no longer calls measured rivals untested.** A
  rival set names ten rivals. It now also says how many more it measured
  (`rivals_unlisted`) and how many of those fit within the tie margin of the
  reading (`rivals_unlisted_tied`). The level counts the tied ones as open
  and the others as out by mass. A set no longer keeps a separate `fit_tied`
  list: those formulas are rivals like the others. Level rules version 7.

- **A match parameter the server does not know is refused.** A request whose
  `match_params` holds an unknown key, such as a misspelt `mz_tolerence` or
  the `min_isotope_abundance` of older versions, is answered 422 with the key
  named, where the key used to be dropped and the default used without a word.
  This covers the matching routes under `/api/match/aggregate/`, the formula
  matching query and saving an ion's parameters (`PATCH /api/target/ions/{id}`).
  Send only the keys `/api/params` lists for the instrument type: correct a
  misspelt key, and drop one the server no longer takes. The web app now sends
  only those keys, also for an ion whose saved parameters hold an older one.

- **A reference-list match no isotope line was read for stays a candidate.** A compound
  matched from a reference list used to reach *assigned* on its mass and the list alone,
  though no line of its isotope pattern could be read. It now stays a *candidate*, with
  the reason *no isotope line read*, unless a second ionization channel or a series of
  its batch corroborates it. This holds on every instrument. A match only the target
  library names meets *one peak only*, as before. Its identification level does not
  change.

- **A row's isotope line found on another molecule's isotope line is not
  counted.** The check for missing isotope lines took any peak in a line's
  window as the line, whoever's it was. Now, when that peak is an isotope line
  of another molecule the run committed, found there and kept by the match,
  the run reads the next peak in the window, and with none left the line
  cannot be read. It is never called missing. On a reference-list hit with no
  other line read, that holds the row at candidate; a line that cannot be read
  also keeps the identification level at 5a at most. The card's isotope table
  names the other molecule's line. Rule set 23.

- **An edit no longer moves a sample to another batch.** An update of a
  sample through the API (`PATCH /api/sample/items/{id}`, the SDK's
  `samples.update`) that names another batch is refused with 422, and the
  message names the move route, `POST /api/sample/items/move`. Such an edit
  changed only the sample's batch: the batch it left kept counting it. A
  rebuild of a batch's ledger (**Re-assign from scratch**) now takes out the
  members of samples an earlier edit put into another batch, and counts those
  batch peaks again.

- **A space in a name filter is a space again.** The `filename` filter of
  `GET /api/sample/files`, `/api/sample/files/recent`, `/api/samples` and
  `/api/instrument_configs`, the latter's `method_file` filter and the
  `ionization_mechanism` filter of `GET /api/ionization_mechanisms` no
  longer rewrite every space to `+`, so a name that holds a space can be
  found by it. A hand-written query string that leaves a plus in these
  fields bare now matches nothing, and the route answers an empty list:
  send the plus as `%2B`. The app and the SDK always do. A bare `+` in
  `polarity` and `ionization_mechanism_polarity` is still read as the
  plus sign (#1076).

- **Compounds taken from another calibration collection keep its optional
  anchor marks.** In a **CALIBRANTS** collection's editor, compounds picked
  with *Import existing* from a collection that marks them as optional
  anchors arrive ticked, and a line under the picker says how many and from
  which collection. Untick those you do not want; a compound the collection
  already holds keeps its own mark. Before, the marks were dropped and had to
  be ticked again by hand (#3532).

- **A pin of the assignment bench's reference installs the release's locked
  dependencies.** `tooling/assignment_bench/bench.py reference --pin vX.Y.Z`
  installs peaky with the tag's own `uv.lock` as constraints, so
  `mascope-tools` and `mascope-sdk` are the versions the release was cut with,
  not the newest in peaky's ranges, and `--reinstall` reproduces the same
  environment. A tag without a `uv.lock` is refused. An install made before
  this change is installed again, locked, and every set is published again
  (#3158).

- **The identification level's "would lift it" no longer names steps no one can take.**
  A row whose rivals past the stored shortlist were not tested now reads *the rivals
  past the stored shortlist measured: this run did not measure them*, and one with
  candidates past the formula search's limit reads that the limit is fixed: raising
  **Max alternatives kept** tests neither. A row at 4a or 3b names MS/MS first, and
  says runs do not read a context list yet. Rows from older runs show in the new
  words. No level moves.

- **A query value a route's own check refuses now answers 422, not 400.**
  A spectrum or peak query whose `mz_max` is not above its `mz_min`, a
  calibration query with neither a sample nor an instrument, or a role range
  that runs backwards was answered 400 with the validation library's raw
  text: a copy of each value sent and a link to the library's docs. It is
  answered 422 now, as a refused request body already is: the error names the
  route and the check's own message, and neither the answer nor the server's
  log carries the library's copy of the values. The SDK raises
  `ValidationError` for both codes; only its `status_code` changes.

- **The batch ledger's Samples column reads n/N.** N is the number of samples folded
  into the batch peak's ionization mode and instrument type, so a batch of both
  polarities or both instrument types, or one with samples not yet folded, no longer
  needs the batch's sample list as a guess. The batch-peaks read serves each
  partition's count as `partition_samples`, on the live ledger and on an earlier run's.

- **No P(correct) is served while its curve is provisional.** The API, the
  Python SDK and the batch ledger CSV keep their `p_correct` fields, but they
  are empty on every row whose run read the value at a provisional
  confidence curve, as every curve that ships is today;
  `p_correct_provisional` still says why. This covers a sample's
  assignments, the assignment detail, a batch's member rows and the
  *Export ledger (CSV)* column. Tiers, levels and evidence do not move, and
  a run read at a curve that is not provisional serves its values as before.

- **`GET /api/params` no longer answers `cheminfo_config.BASE_URL` and
  `cheminfo_config.REQUEST_TIMEOUT`.** Neither had any effect: the composition
  search runs in Mascope and asks no outside service. A client that read them
  gets nothing.

- **Re-processing a file says what it removes.** With peak assignment on, the
  **Re-process** confirmation now says that assignments made by hand and
  verdicts on the files' samples are deleted with them, and that a batch peak
  only these files had is removed with its pin and verdict. The import and
  peak assignment pages say the same (#3777).

- **The sample table's column picker keeps internal ids apart.** Its **All**
  list no longer offers the database keys of a sample record, such as
  "Sample file id" or "Filter"; a new **Advanced** tab lists them for support
  use. A saved table that shows one keeps showing it.

- **An empty Raw files list links the import guide.** When all time shows no
  raw files, on a new server or for an instrument with none, the empty list
  now offers **How to import raw files**, which opens the import guide's
  section on getting raw files in.

- **A TOF fit flagged only for extrapolating now lends its calibration to a file in a mode without
  calibrants.** Before, a calibration transfer took its sources only from fits that cleared the
  whole quality bar, and the coverage check flags most negative-mode fits, so most ambient and zero
  files would have found no source. Any other quality issue still keeps a fit from lending. Where
  a source extrapolates, the transferred record carries an `extrapolated` issue that names the
  source and the m/z span it was calibrated on, and the badge's tooltip, the calibration dialog
  and the file's processing detail say that this file's axis outside that span is not checked. A
  transfer from sources that cleared the bar reads as before. (#3512)

- **Error reporting runs on sentry-sdk 3, and keeps more of a request out
  of GlitchTip.** The backend and file converter report the same WARNING
  and ERROR records as before, grouped the same way, python-socketio's and
  python-engineio's errors among them. What an event carries around them is
  filtered more closely. The value of any request header, query parameter
  or stack-frame variable whose name reads as a credential, a client address
  or a whole request (`token`, `key`, `session`, `password`,
  `CF-Connecting-IP`, `X-Forwarded-For`, `request` and the like, matched
  anywhere in the name) is sent as `[Filtered]`. sentry-sdk 2 filtered a
  fixed list of names: it sent the query string whole, and the client
  address in Cloudflare's header. The traceback keeps the variables of
  Mascope's own frames only, since the web framework's frames hold the
  request whole, headers and body included, under names no filter can tell.
  The client address in the rate limits' Redis keys is filtered from the
  breadcrumbs. An exception is reported once however often it is logged,
  where sentry-sdk 2 reported it again once another event had come between.

  Performance tracing (`MASCOPE_SENTRY_TRACES_RATE`) now sends streamed
  spans, which GlitchTip stores from 7.0; GlitchTip 6 accepts and drops
  them, so the **Performance** tab stays empty until the monitoring box runs
  GlitchTip 7. Tracing stays off unless the variable is set, and no
  sessions, profiles or logs are sent.

### Performance

- **Downloading one raw file no longer stalls the server.** The copy for a
  single-file download is made beside the server's request handling rather
  than in it, so other pages keep answering while a large raw file is
  prepared. Two downloads of the same file no longer remove each other's
  copy halfway: each is written under a name of its own and then moved into
  place whole.

- **A scope with a time range resolves without reading the batches outside
  it.** The batch listing (`GET /api/sample/batches`, `batches.list` in the
  SDK) now gives each batch `first_sample_datetime_utc` and
  `last_sample_datetime_utc`, the earliest and latest start of its samples'
  files, and `sample_instruments`, those files' instruments. `mascope_viz`'s
  `resolve`, and so every `sync` of the campaign store, lists the samples
  only of the batches whose span reaches the range, where it listed those of
  every batch of the dataset. A batch with no span, and every batch on an
  older server, is read as before.

- **Downloading one sample file starts at once.** The raw or h5 file is sent
  straight from where it is stored, instead of being copied into the user's
  temp directory first. A multi-gigabyte file no longer waits for its copy,
  nor takes its size a second time on disk for a day. Several files still
  come as one zip.

- **`mascope_viz`'s `series` view bins hourly and daily series from the
  store's rollups.** At `cadence="1h"` in UTC or a zone a whole number of
  hours from it, and at `1D` in UTC, the view reads the hourly and daily
  rollups the store computes at sync instead of every sample's values:
  about six times faster on a synthetic month, and a year no longer reads
  a year of rows. The frame is the same either way. Where the rollups would
  give another answer (normalisation, another statistic or band, a window
  that cuts a bin, a formula two batch peaks carry, two engine readings in
  one bin, a sync that stopped before its rollups), the view bins the rows
  as before. The frame's `attrs["source"]` says which (`rollups` or
  `rows`).

- **The assignment bench gives a head its card in seconds when its engine
  inputs did not change.** `bench.py run <ref>` first hashes what a card can
  depend on: the ref's tree but for the paths that cannot move it (the
  frontend, docs, Markdown, changelog fragments, CI, the File Agent, tests and
  tooling other than the bench and the comparison), the caller's bench and
  comparison, and what the bench holds. A complete card of the same digest,
  sets and decoy arms is reused without the lock, a backend or a run, and
  `--post` posts it with a line naming the commit it was made at; a develop
  card serves a frontend-only branch. `--fresh` runs regardless, and the
  nightly baseline always does. `bench.py status` shows each card's digest
  and whether it was run or reused (`tooling/assignment_bench/README.md`,
  "A card without a run").

- **A filtered Batch peaks ledger loads faster.** The ledger's identification
  levels are read for the rows the filters keep, not for the whole batch: a
  ledger narrowed to a tier on a batch of several hundred thousand members
  loads 3.5 to 13 times faster, and an unfiltered one as fast as before.

- **A pass of the batch stages keeps what it measured of each sample.** After
  each stage that writes in a sample, the pass judges the sample again. A
  later judging now fits only the readings a stage wrote or changed, and
  takes the rest from the earlier judging, with the same tiers. That saves
  about a quarter of each later judging. While a stage judges its samples
  again, the pass's progress bar moves sample by sample, and the batch's
  status read reports the same progress. The stage's result line counts the
  readings fitted and kept, and names the samples whose run recorded no
  measurement model, which are fitted whole every time. (MAS-1073, #3364)

- **A peak assignment run no longer stalls every other request of its
  worker.** The run's CPU-heavy steps (the targeted matcher's match, Stage
  A's fit, the envelope fit, the seeded re-score, the election, the judging
  rounds and the identification level) run in a worker thread instead of on
  the server's event loop. On a demo uronium sample the loop was held for
  9.5 s of a 27 s run, 6.7 s of it at once in the tiering pass; it is now
  held for about 1 s in all, no stall over 0.2 s. Pages and sign-ins stay
  responsive while runs are in flight. The targeted Match tab's matching
  runs off the loop the same way.

- **A campaign store's sync no longer rewrites its manifest after every
  batch and every day.** `mascope_viz`'s `sync` writes `store.json` at most
  every two seconds while it fetches and rolls up, and at once for a failed
  batch, for whatever stops the sync, and at the end. On a local store a
  year of daily batches wrote it 731 times, for 5 to 6 of its 33 seconds;
  it now writes it about 14 times, for a tenth of a second. A sync stopped
  between two writes fetches the batches since then again, and a batch
  whose tables it had rewritten is fetched again as `unsaved`, so no rollup
  is left older than its tables. The store's format is unchanged.

- **Assign batch judges a sample again in about two seconds.** A pass judges each
  sample again after every stage that writes in it. A later judging now reads
  the file's resolving power and the sample's lists once for the whole pass,
  predicts each ion's isotope envelope once, and elects one reading per peak
  without going through the peaks row by row. It took about 10 s and takes 1.3
  to 2.5 s on the demo's uronium batch, and one pass over the batch's 81
  samples took 31 minutes instead of 52 or more. A sample's run elects its known set faster
  too. The tiers are the same as before.

- **The calibration trend no longer holds up other requests while it is built.**
  The per-file trend parses its records and builds its answer in a worker
  thread, and **Export CSV** streams its table a few hundred files at a time
  instead of building it whole in memory: on 20,000 synthetic files the
  export's peak memory fell from about 520 MB to about 4 MB, and a light
  request sent to the same worker waited at most 0.08 s instead of 4.9 s.
  An export that fails part way ends with a line that says so, which the
  SDK's `read_export_csv` refuses, rather than look like a whole table.

- **The calibration trend marks a collection change without walking the
  instrument's history.** To tell whether a collection version in the window
  is new, the trend looks back at the files acquired before it. A version or
  a collection never used before, the very one that gets a change mark, made
  that look read every earlier record of the instrument: seconds per version
  on a busy TOF, for the trend and again for its export. Two partial indexes
  on `sample_file` now answer each look in one read. The upgrade builds them
  while it holds off writes to `sample_file`: well under a second on a
  history of small records, about 25 s per 100,000 TOF records of 40 lines.

- **A batch pass no longer searches again the batch peaks its last search
  found nothing for.** The untargeted search remembers each batch peak it
  searched in vain and leaves it out while nothing it read for that peak has
  changed: the settings, the library, the ionization chemistry, the engine and
  Mascope versions, the peak it searched on and whether the peak recurs across the
  batch. A sample left with nothing to search is not searched, so a pass after
  a fold-in searches little more than the new sample. Nothing is left out
  under a peak cap (`docs/user/how-it-works/peak-assignment.md`, "Searching
  untargeted").

- **Assign batch spends less time predicting isotope lines.** Turning an
  ion's fine structure into the lines a file of its resolving power shows
  took half the CPU time of a pass. It now reads the resolving power once per
  m/z, groups each line with only the lines near it, and reads the lines of
  one member all at once, about twice as fast. The lines it gives are the
  same to the last bit, so nothing the engine decides changes.

- **Peak assignment no longer resolves the reference lists' lines where it
  only asks what they list.** With reference lists loaded, the batch stages
  and the batch search read each sample's lists for the compounds they name
  and the ions they hold, and every read resolved all of the lists' lines at
  the file's resolving power: about a second a read for the shipped lists,
  several times per sample in each pass after an arrival. They now read the
  ions alone, so a pass costs what it costs without the lists. Stage A, which
  matches the lines, reads them as before, and the assignments are the same.

- **A sample's peak assignment no longer works out the isotope lines of
  reference-list compounds that have no peak near them.** With the shipped
  reference lists loaded, Stage A predicted the lines of every list ion at the
  file, about 30,000 lines a demo sample, though about four in five of the ions
  have no peak within the match window of any line. It now sets those aside
  first, and the arrival's fold and its neighbours' reads run faster. The
  assignments are the same.

- **A batch decision measured on a sample asks the formula grid only where its
  rivals can still lower a tier.** Measuring a batch decision on a member (the
  batch search's propagation, Detect series, an import and the batch's own
  judging again) asked the grid of every reading it elected, and only the
  member's tier is kept of that measurement. A search reading that reads
  *candidate* or below before the caps, and owns no *assigned* isotope line,
  is now not asked: the density rule only takes an assigned row's tier. Nor
  is one a second channel corroborates or a batch series anchors, which the
  rule spares. No tier moves; the batch's stages spend less time on the
  rivals.

### Fixed

- **A small TOF cluster read as one ion no longer cuts every peak's
  signal-to-noise.** Since 1.16.0 one ion's height, measured over a TOF
  spectrum's empty stretches, floors the noise of every peak. When it was
  read from only a few runs, and one of them was a small cluster of ions
  too weak to be fitted, the floor was several ions high, and every peak
  over a dense baseline lost signal-to-noise, calibrants included. The
  height now floors every peak only once it is read from at least 30
  single ions; read from fewer, it floors only the peaks over an empty
  baseline, as before 1.16.0. A file's stored peaks keep the old values
  until its peaks are detected again.

- **The SDK retries a write the server did not act on.** A create, a save, a
  delete or a run import answered 429 or 425, or whose connection could not be
  made, is sent again after the backoff instead of raising at once, so a
  script or `mascope_ai`'s `apply` making many writes backs off from the rate
  limit rather than stopping part-way. A read timeout, a connection lost after
  the send, a 408 and a 5xx still raise after one send. Every retry now waits
  at least the answer's `Retry-After`, and one over a minute is raised at once.

- **A Redis outage that lasts is reported to GlitchTip again.** Since
  Redis blips stopped filing errors from the web socket storage, a Redis
  that stayed down showed only in the log files. Each backend worker's
  heartbeat now files one warning once Redis has been out of reach for
  about a minute, and one more when it is back.

- **A TOF agent acquisition event without an instrument no longer logs an
  error.** The acquisition started, progress and finished events need an
  instrument to know whom to notify. One that names none is now dropped with a
  single warning, grouped per event in monitoring, instead of an "Unexpected
  socket error" with a traceback each time.

- **A demo refresh that drops the MS2 or ion goldens deletes their file.**
  When every file the goldens covered has left the raw set,
  `mascope demo snapshot --update` writes the manifest without the block and
  now also removes `expected/ms2.parquet` or `expected/ions.parquet`, so the
  published bundle zip no longer ships a golden its manifest does not name.

- **A calibration fit's calibrant share of the TIC no longer shrinks with
  the file's length.** Each calibrant's share, and their sum in the fit's
  summary and stored quality block, was its scan-averaged intensity over the
  TIC summed over every scan, so a file of twice the scans read half the
  share. It is now over the mean TIC per scan, of the file or of the
  calibrant's own scan stream; a file fitted stream by stream weighs each
  stream's share by the stream's summed ion current. On TOF the share is
  also a true fraction of the ions now: a peak area carries the sample
  interval in ns, which the share divides out. Stored calibration records
  keep the old share until the sample is refitted.

- **`mascope-ai` no longer adds a stray "the object" to a refusal.**
  A 403 on an operation without an object read "Refused to list the target
  collections the object." or "Refused to apply plan ...: samples.move the
  object.". The message now names the object only when there is one.

- **A raw Orbitrap file's first scan 1.5 to 5 times the rest of its
  experiment is now left out, not only one five times or more.** Thermo raw
  files often open on a scan whose whole spectrum reads a fixed factor above
  the scans that follow, and the factor is not one value: on one customer
  instrument's 92,600 acquisitions it ran from a few percent to 25 times, and
  the bound of five kept every first scan below it, plain spikes in the peak
  timeseries of their files at up to 4.98 times. The first scan is now also
  left out where, among its own experiment's scans (the same scan filter,
  method segment and scan event), it stands at least 1.5 times above both
  their median and the very next of them, and ten robust standard deviations
  above them. The spread keeps the first scan of a signal that moves, the next
  scan that of a signal opening on a plateau, and the floor of 1.5 times sits
  above the 5 to 40% excess some methods open every file with, where a lower
  bound would keep the first scan of one file and leave out the next. A first
  scan five times the median of the others is left out as before
  (`docs/user/how-it-works/peak-detection.md`, *The First Scan (Orbitrap)*).
  On that instrument the rule leaves out 4,669 first scans more than the 3,188
  it did; applied to each file's second scan as a control, it left out one
  of 92,620, a spike of its own.

  The peak store of a file whose first scan is now left out holds a scan its
  file no longer reads, and every read that divides its sums by the file's
  scans refuses it as stale, as a store of the 1.15.0 change was. So did, and
  still do, the stores of 403 files on that instrument built while the reader
  kept a first scan of five to 25 times the rest that it leaves out now, a
  spike in each of their samples. A re-processing refuses a file
  a person made a sample from, which every file copied into a workspace's
  batch is, and *Detect peaks* repairs one file at a time. The new
  `rebuild_stale_peak_stores` script rebuilds every stale store in place:
  each file's peaks are detected again by the decision and on the m/z
  calibration it has, every sample in every workspace keeps its definition,
  their TICs and the file's MS2 store are read again, and the batches holding
  its samples are set to rematch with their matches removed. It replaces
  `report_stale_peak_stores`, which listed the files for a re-processing
  (`docs/maintaining.md`, "Peak stores a file has outgrown").

  Operators: after the upgrade, run
  `DRY_RUN=1 mascope prod db script run rebuild_stale_peak_stores`, then
  without `DRY_RUN`, then rematch the batches it set to rematch. Cached
  averaged profiles move to a new generation (`...-g7.zarr`), since one
  averaged before can hold the first scan: every raw Orbitrap sample is
  averaged anew on its first view. Reclaim the space the old caches take with
  `python -m mascope_backend.db.admin.filestore delete-stale-sum-signal`.
  The MS2 store moves to version 4, since an older store's index can hold
  that first scan. Run `backfill_ms2_store` again (`docs/maintaining.md`,
  "The MS2 store"); until then those files' MS2 routes read the raw file.

- **A side lobe's peak no longer gets a resolution of millions.** Read
  without the vendor library, an Orbitrap file's summed spectrum took each
  peak's resolution from its centroids in the scans, and the instrument can
  write a side lobe's centroid at hundreds of times its real resolution. One
  such centroid made the peak far too narrow: its area shrank by as much,
  and it was never recognised as the side lobe it is. A centroid now counts
  at most twice what its scan resolves at that m/z, and on the demo files no
  peak reads more than three times the vendor library's resolution.

- **A TOF fit kept on a few of its collection's lines no longer verifies.**
  When a TOF's acquisition axis read further off than the refine window,
  three peaks beside sample-ion lines could fit each other and be stored as
  a verified calibration hundreds of ppm off. A TOF fit must now keep at
  least 40% of the distinct lines its calibration collection offers; one
  below that is stored below the quality bar with a `lines` issue, and its
  record counts the collection's lines (`n_lines`).

- **No edit lowers a batch's pending recalibration to a rematch.** Editing
  a target ion's match parameters, changing or deleting a target compound,
  copying samples into a batch and changing a batch's target collections
  flagged the batch `rematch` even when it waited for an m/z recalibration,
  so its status icon offered a rematch only. They now leave a batch at
  `recalibrate`, as the ionization-mode and target collection edits already
  did. A rematch forced on such a batch that fails puts it back at
  `recalibrate` rather than `rematch`.

- **Targeted matching no longer drops dim Orbitrap isotope lines.** An
  Orbitrap scan keeps a peak only where it clears that scan's noise floor, so
  a dim isotope line is missing from some scans, and its stored intensity
  divides its sum by all of them. The matcher read the line's ratio to the
  ion's most abundant line from those diluted intensities, and a line missing
  a fifth of the scans or more fell outside the isotope ratio tolerance and
  scored zero. The ratio is now read over the scans where both lines are
  present, and the Match tab's isotope table shows the measured ratio and the
  number of scans it was read over. TOF files are unchanged.

- **The chemistry detection audit reads TOF files whose axis sits up to
  300 ppm out.** It found a TOF's reagent ions only within 200 ppm of their
  masses, on the axis as acquired, so a TOF whose axis had drifted past that
  stored no call for almost any of its files. The window is 300 ppm now,
  rules version 2, stored with every call. Orbitrap files read as before,
  and the audit still binds nothing.

- **A Redis restart no longer files errors from socket sign-in and sign-out.**
  Socket sign-in, the socket events and signing sockets out log Redis out of
  reach as a warning kept out of GlitchTip, as the socket storage already
  did. The login rate limits and MFA still file an error, now without a stack
  and saying it failed open (or closed) because Redis was out of reach.

- **An ion's intensity no longer halves in files where an isotope line misses
  its ratio.** A matched isotope line outside the isotope ratio tolerance lost
  its intensity as well as its score, so the ion's intensity in that file was
  the sum of its other lines alone. For an ion with two near-equal lines, such
  as a bromide adduct, that halved it in every such file, and the batch time
  series jumped between 1x and 2x from file to file. The line now keeps its
  intensity whenever it is on its mass; its score, and so the match category,
  still drops. A line outside the m/z tolerance loses both, as before. Batches
  matched before the change keep their old intensities until an operator runs
  the `reaggregate_ratio_gated_intensity` maintenance script once, which
  writes the new ones from the stored matches without matching again
  (`docs/maintaining.md`).

- **A run whose peaks the sample no longer has says so.** When a sample's
  peaks are found again after a run, the run's rows name peaks that are gone,
  and clicking one did nothing. The ledger now dims those rows and says above
  the table how many there are, and the inspector lists such a reading
  without a link (#2025).

- **Faint 13C lines on Orbitrap files are found, not counted as missing.**
  Untargeted assignment took a line read more than 40% under its share for
  another compound's peak, and charged the formula for a missing line. On a
  file whose run measured a response curve, its own or its batch's pooled one,
  the cut now opens down to that curve's low reading at the line's expected
  signal-to-noise, so a dim line censored scan by scan is matched. Above the share, and on files without a
  curve, the 40% cut is unchanged.

- **The batch's *Search untargeted* ranks a sample's candidates at that
  sample's own mass offset.** It ranked them at no offset at all. A run of the
  sample ranks at the offset it scores the sample at, so on a sample whose
  mass axis sits beyond the instrument class's width, a run and the batch
  search could pick different formulas for the same peak. The search now
  ranks its candidates at the offset the sample's latest run scored at, or at
  its reagent ions' where it had no run, as the run's own search does.

- **The sample and batch isotope aggregates now carry each line's stored
  signal-to-noise.** The query read it, but the frame dropped the column
  before it was returned, so the isotope aggregate routes had no
  `signal_to_noise` and the v2 match score
  (`MASCOPE_MATCH_SCORE_VERSION=2`) scored every ion read from the database
  in its no-SNR mode. With the default v1 score no score changes.

- **A peak detection asked for while the file converter stops now ends in an
  error, not a progress that stays pending.** A stopping converter takes no
  new peak detection request, but stays connected while a conversion in flight
  finishes, and a request the backend sent it in that time was queued and lost
  with the process. Each such request is now answered with an error saying the
  converter stopped, and can be repeated once it is back.

- **A batch update with a null name answers 422.** `PATCH /api/sample/batches/{id}`
  with `"sample_batch_name": null` used to fail with a server error on the
  database's NOT NULL column; it is now refused as invalid input. A null
  description is still stored, as before.

- **A collection update that sends `sample_batch_ids` with an empty
  `target_compound_ids` is now refused, not run.** `PATCH
  /api/target/collections/{id}` refuses a request that changes a collection's
  compounds and its batches together, but it took an empty
  `target_compound_ids` for an absent one. The update then removed every
  compound from the collection and set its batches to rematch. Such a request
  now answers 422 and changes nothing. An empty `target_compounds_create`
  still creates nothing and is let through beside `sample_batch_ids`.

- **A forced rematch keeps a batch's pending recalibration.** A rematch
  forced on a batch that waited for an m/z recalibration ended at `rematch`
  when some samples failed, and at `ready` when it succeeded, so the
  pending re-fit was lost. It now ends at `recalibrate` whatever its
  outcome, as a failed one already did: a rematch does not re-fit the m/z
  axis.

- **A faint isotope line one peak cannot separate is no longer dropped from the predicted envelope.**
  Where a file's resolving power is known, the untargeted search, the check that reads a
  peak as a neighbour's isotope line and the reagent clusters' isotopologue claims add a
  line under the envelope's floor to a kept line less than one FWHM away, instead of
  dropping it. The 15N line beside a 13C line was lost at some resolving powers, so the
  M+1 peak was predicted up to 10% low, and lower on a file of higher resolving power
  than on one of lower (#2591).

- **Collection update schema says that `sample_batch_ids` replaces the batch
  list.** On `PATCH /api/target/collections/{id}`, the batches the request
  names become the collection's whole batch list: a batch it leaves out is
  detached and marked for rematch. The schema and the operation description
  now say so, so a client that wants to add one batch sends the current ids
  too.

- **A guest of a workspace is no longer offered a paste into a new dataset
  or batch.** *Paste batch into a new dataset* for a copied batch, and
  *Paste samples into a new dataset and batch* and *Paste samples into a new
  batch*, were shown to a guest, whose paste then failed with a 403: creating
  a dataset or a batch takes the editor role in the workspace. They now
  appear only in a workspace you may edit, as the cut-batch paste already did
  (`docs/user/guides/import-files.md`).

- **A peak-detection request tells you when it was requested or failed.**
  Asking for a sample file's peaks again now reports the outcome to the
  user who asked. Before, the notification found no recipient and was
  dropped, and each request logged a warning to error monitoring.

- **A runtime home whose secrets the published images cannot read is now
  named before the stack stops on it.** `mascope init` writes the secrets
  readable by their owner alone, and the published images read them as uid
  1000, so a home made by any other user stopped in `db_init` with a bare
  `Permission denied`. `mascope init` and every `mascope prod up` now warn
  when a secret the backend mounts is closed to that uid, naming the files,
  their owner and the `chown` that fixes them, and `mascope prod doctor`
  flags them `UNREADABLE` on a row of its own. It warns without refusing,
  since an image built with its own `MASCOPE_UID` reads them as that uid
  (`docs/maintaining.md`, "Health at a glance").

- **Log lines go to stderr, so a command's stdout holds only its output.**
  A `--dry-run` plan saved with `> plan.txt`, or a `--json` report piped
  into `jq`, no longer starts with the coloured `Running at env` line. The
  backend, the file converter and the File Agent log to stderr too; their
  container logs, journals and consoles show both streams as before.

- **A whole-file calibration fit of a polarity-switching file takes the
  calibrant share of the TIC of the fitted polarity's scans alone.** The
  calibrants' intensities were averaged over that polarity's scans, but the
  mean TIC they were divided by was read over every MS1 scan of the file,
  so the other polarity's ion current moved the share. A file fitted
  stream by stream was not affected. Stored calibration records keep the
  old share until the sample is refitted.

- **A campaign store sees a batch ledger edited by hand.** A batch peak
  curated by hand, or a sample folded again into an older batch, changed the
  batch ledger without moving anything `mascope_viz` compared, so a synced
  store kept serving the old batch-peak series until it was removed. The
  current batch run now carries `ledger_utc_modified`, when its live ledger
  was last written (`GET /api/batch-peaks/batch/{id}/runs`,
  `batch_peaks.runs`), and the next sync fetches a batch whose stamp moved
  again, reporting it as `ledger edited`.

- **A capped `rebuild_stale_peak_stores` run gets past files it cannot rebuild.**
  With `REBUILD_LIMIT` set, a file whose rebuild failed used up a slot of the
  cap and stayed at the top of the list, so enough of them stopped every later
  run before any older stale store. Failures no longer count against the cap,
  and a run left with nothing but failures says so instead of advising another
  run.

- **A sample no longer stores a TIC of NaN.** Three TOF samples on a
  production server stored a NaN TIC, and the sample listing, which cannot
  send one in JSON, sent it as null and logged a warning on every listing of
  their batch. The likeliest source is a TOF file that recorded no signal:
  its reader rescaled each scan to the file's total, and 0/0 is NaN. Such a
  file now has a TIC of 0, and a TIC that still reads as no finite number is
  stored as none. The database upgrade clears the NaN and infinite TICs
  stored before (`docs/maintaining.md`, "Sample TIC as the mean per scan").

- **The chemistry detection audit no longer calls nitrate on a TOF's
  ambient-ion spectra.** The air's own nitrate can dominate a thin ambient
  spectrum, so it passed every guard and was stored as a nitrate call. A
  nitrate call on a TOF now needs its reagent ions at an area of 100 or more,
  far above the air's and far below any nitrate source's: rules version 3,
  stored with every call. Orbitrap files and other reagents read as before,
  and the audit still binds nothing.

- **A file whose chemistry was chosen by hand is no longer matched when its
  m/z calibration finds no calibrant.** **Choose chemistry** ran the file's
  calibration so that a fit with no calibration peaks counted as verified:
  the file ended **Done**, matched on its uncalibrated axis, and its status
  said nothing of the calibration. Such a file now retries at wider
  tolerances as an uploaded file does, ends **Calibration failed** when none
  finds a calibrant, and is not matched. A calibration that ends without a
  verdict at all no longer counts as verified either.

- **A mode's new collections reach the batches made before the edit.** A
  daily acquisition batch keeps a copy of its mode's calibrant and diagnostic
  collections, and matching reads that copy. After an edit gave the mode
  another collection, the batch's re-match still matched against the old
  one. The re-match, and a file reprocessed into the day's batch, now swap
  the collections the earlier version gave the batch for the new version's,
  and flag the batch for a re-match where reprocessing changed them. A
  collection attached to the batch by hand stays, and an analysis batch
  keeps its collections.

- **A target ion's TOF lines start at the most abundant isotope.** The
  library a TOF sample is matched against grouped its isotopes from the
  lightest one. On a nitrogen ion the window started at the 15N line could
  take the 13C line and leave the 2H line a few mDa over it as a line of its
  own, though one TOF peak holds them all. It now groups them as the
  untargeted envelope match does: from the most abundant isotope, half the
  peak width either side. A line under 1 % that one TOF peak cannot separate
  from a brighter line is added to it, so a light ion's 15N line joins its
  M+1 line too. Ions created earlier keep their lines until they are created
  again.

- **A batch search takes a list's word for a secondary-channel reading.**
  The batch's *Search untargeted* held a reading through a secondary
  channel, such as ammonium on a uronium source, at *candidate* even where
  the target library or a loaded reference list names its molecule. A run
  of the same sample lifts the cap for that reading, and the batch search
  now does too.

- **A secondary-channel reading a reference list names is no longer capped
  again when the partner it was swapped in on goes.** The partner gate can
  turn an opportunistic reading of an ion into another opportunistic reading
  whose molecule the sample shows. It recorded the second channel as that
  reading's corroboration even where a list names the molecule, so a later
  round of the gate that lost the partner held the row at *candidate*. It now
  records the list, as the minor-channel cap itself does, and a list does not
  go away (`docs/user/how-it-works/peak-assignment.md`, *minor channel only*).

- **A small ion's M+1 peak on a TOF is no longer predicted a few percent low.**
  The predicted envelope now takes in isotope lines down to a thousandth of its floor
  when it adds up the lines one peak holds. A small ion's 2H and 17O lines fall under
  the old depth of a tenth of the floor, so they were left out of the 13C peak they sit
  in: by 2.6% for C4H8NO+. The untargeted search, the check that reads a peak as a
  neighbour's isotope line and the reagent clusters' isotopologue claims all read it
  (#3024).

- **Two faint isotope lines one peak holds together are no longer dropped from the predicted envelope.**
  Where a file's resolving power is known, two lines each under the envelope's floor,
  less than one FWHM apart and over the floor together, are now predicted as one line.
  Before, one of them could be added to a brighter line and the other dropped: the M+1
  peak of C6H12N2O2S+ was predicted 9% low at a resolving power of 40000 but not at
  35000. The untargeted search, the check that reads a peak as a neighbour's isotope line
  and the reagent clusters' isotopologue claims all read it (#3027).

- **A collection edit naming unknown compound ids is refused.** Creating or
  updating a target collection with a `target_compound_ids` entry that no
  compound in the library has now answers 422, listing the unknown ids, and
  changes nothing. Such ids used to be dropped quietly, so an update naming
  only stale ids emptied the collection and sent its batches to rematch.

- **The last results the file converter sends as it stops now reach the
  app.** A peak detection that was running when the converter was told to
  stop, and a conversion that finished while it stopped, sent their result
  just before the converter disconnected, and most such results were lost:
  the peak detection's progress stayed pending, and the upload's success was
  never shown. The converter now waits, up to 5 s, until the backend has
  received every event it sent before it disconnects.

- **The batch's *Search untargeted* ranks a sample's candidates at that
  sample's own mass width.** It ranked them at the instrument class's width
  (0.3 ppm on an Orbitrap, 3 ppm on a TOF). A run of the sample ranks at the
  width it measured on the sample, which can be far from the class's, so a
  run and the batch search could rank close candidates differently. The
  search now ranks at the width the sample's latest run measured, and at the
  class's only where that run measured none or the sample has no run.

- **SDK listings parse a datetime column also when some of its times have no
  fraction of a second.** The server writes a whole-second time without its
  fraction, and a column that mixed both forms stayed text, so comparing it
  with a `Timestamp` failed. The listings now read these columns as ISO 8601.

- **A batch edited while its rematch runs keeps the edit's flag.** A rematch
  that finished wrote its own outcome over a flag set meanwhile, such as a
  target collection, target ion or compound edit, or a calibration apply, so
  the batch showed as up to date over matches that predated the edit. Now the
  edit's flag stays, and a recalibration the run still owes is kept over a
  rematch flag. A second rematch asked for while the first still runs is
  refused as locked, even after an edit took the batch's processing status,
  so the older run can no longer write its outcome over the newer one's.

- **The `mascope` commands that hand off to another program now keep its log
  off stdout.** `mascope prod docker`, `mascope backend`, `mascope agent`,
  `mascope cert` and the other passthrough commands sent the program's
  stderr, where its log lines go, to stdout with its output. Redirecting one
  of them to a file, such as a script's `--json` report run through
  `mascope prod docker exec`, saved the log lines too. The program's stderr
  now goes to stderr, as it does for the CLI's own commands.

- **A log line no longer leaves its colour reset on the next line.** The
  console log wrote each line's newline before its reset code, so the next
  line on stderr began with `ESC[0m`. A reader matching a whole line, such as
  a marker or a JSON object printed beside the log, missed it. The reset now
  ends its own line.

- **`mascope-viz` flags a run change only where the drawn formulas join
  two readings.** A view's `mixed_runs` and `run_changes` now follow the
  batches of the window's samples, kept by their middle time, in the
  polarity the formulas are read in. A change of reading between the other
  polarity's batches no longer warns on a chart, and a window that starts
  inside a batch's last file now sees that batch's reading. A store's
  `status().mixed_runs` follows the polarities the same way, a `+-` batch
  counting in both, and `mascope-viz store status` says "one reading per
  polarity" when each polarity is read by one run
  (`libraries/viz/README.md`).

- **The batch ledger opens each batch of both instrument types on Orbitrap.**
  The type picked on one batch, or the type of the rows selected on it, no
  longer carries over to the next batch opened, which could open on TOF with
  nothing selected.

- **The batch ledger export names each row's instrument type and intensity unit.**
  On a batch of Orbitrap and TOF files, *Export ledger (CSV)* and the SDK's
  `batch_peaks.members` wrote both instrument types' batch peaks with nothing to
  tell an Orbitrap row's peak heights from a TOF row's peak areas. Each row now
  carries `instrument_type` (`orbi` or `tof`) and `intensity_variable`
  (`sum_peak_heights` or `sum_peak_areas`), as the ledger route already did.

- **The match tree no longer counts an isotope line off its ratio by 100 % or
  more in its ion's intensity.** Such a line, whose peak reads at twice its
  expected share or more, or a minor line of an ion whose most abundant line
  has no peak, now loses its intensity as well as its score. The batch chart
  never counted it, since a batch match stores no line that scored 0, so the
  live and the stored intensities agree again. A smaller ratio miss still
  keeps the line's intensity (#3000).

- **A batch rematch that fails on an unexpected error no longer leaves the
  batch locked.** The batch went back to *rematch*, or to *recalibrate* when it
  waited for one, only when the error was one the app reports itself. Any
  other error, or a cancelled run, left it at *processing*: every later
  rematch answered that the batch was locked, and calibrating it was refused,
  until the server restarted. It now goes back whatever the error.

- **A refit worse than the confidence curve in force no longer replaces it.**
  The recalibration route kept the new curve whatever its held-out
  calibration error; it now keeps the curve in force and says why. Verdicts
  that make no usable curve are reported rather than failing the request,
  and a verdict on a formula-search row of a run before engine 0.5.0, scored
  on the older scale, no longer reaches the refit.

- **A bench run of a branch with a migration of its own no longer leaves the
  assignment bench refusing develop.** `bench.py run` dumps the bench database
  before it migrates for a ref whose head is not on develop, and restores the
  dump once the ref's backend has stopped. A run stopped before the restore
  leaves a record, and the next bench command that migrates restores it
  first (#3171).

- **A database restore no longer gives up after ten minutes.** Restoring a
  large dump with `mascope prod db restore`, `mascope dev db restore`,
  `mascope env sync` or the demo seed runs for as long as it takes, where it
  used to end in a traceback after ten minutes while `pg_restore` went on
  inside the Postgres container. A restore interrupted with Ctrl-C now stops
  `pg_restore` in the container and says the database is incomplete.
  `mascope prod db restore --jobs N` restores with `N` parallel jobs.

- **An Orbitrap ion's fit score read from a stored match now agrees with
  the one computed from the file.** The fit score (match score version 2)
  reads a dim isotope line at its mean per scan, from how many of the scans
  averaged into its peak hold it. Peak assignment and the instant compound
  match had those counts, but the stored match did not keep them, so the
  batch and sample views scored the same ion without them, and differently
  wherever a line was missing from some of the scans. Each stored line now
  keeps its peak's `n_scans` and `n_scans_total` (two nullable columns on
  `match_isotope`, added without a backfill). A match stored before the
  upgrade scores as before until it is matched again.

- **Launched runs no longer stall the rest of the app.** A request kept its
  database permit until the work it launched had ended, so a few assignment
  runs, batch runs or rematches started at once held every permit of a worker,
  and every signed-in request on it waited for a run to end. The sign-in
  session now closes when the request has its answer (#3240).

- **A thin Orbitrap file's pooled envelope curve no longer depends on which
  files of its batch ran before it.** A file with too few 13C lines for a
  curve of its own (under 20) pooled them with the lines its batch siblings'
  latest runs had recorded, so a sibling not run yet added nothing: two runs of
  one batch on the same data gave the first files other fits and tiers, and
  files run at the same time saw none of each other's lines. The pool is now
  the six files of its batch nearest it in acquisition time that share its
  acquisition settings, have a peak list and that the engine would run, each
  read afresh by its own Stage A first pass under the reading run's config and
  match parameters, never from a run of its own. A thin file folded into the
  batch ledger at ingest pools the same way. The run's record
  (`config.envelope_tolerance.pool`) names the files pooled, the lines each
  gave and the time span they cover. A thin file's run takes about a minute
  longer for the six reads; thin files run at the same time share the reads
  they have in common (`docs/user/how-it-works/peak-assignment.md`).

- **A sample read from the batch ledger shows the target its peaks' identities
  were matched to.** A sample with no run of its own is shown from the batch
  ledger. Where a member of the batch was matched to a target compound with a
  peak's identity, **Compound** and the inspector now show *target* and the
  compound's name, as the batch ledger does.

- **The smoke test no longer fails at random on a page it was served.**
  `tooling/smoke-test.sh`, the release gate and the packaged-smoke check,
  piped some pages into `grep -q`, which could cut the download off and fail
  the check. Each check now reads the whole page first and then matches on it.

- **Adduct corroboration lifts `p_correct` by a likelihood ratio.** The
  built-in Orbitrap weights by which a compound seen through another adduct
  raises an assignment's `p_correct` were odds ratios, which overstate the
  update. They are now the log likelihood ratios of the same measured rates:
  bromide 1.63 instead of 2.28, ammonium and urea 0.49 instead of 0.83 and
  0.70. Tiers do not change. The corroboration benchmark prints the
  likelihood ratio and names the odds ratio as such. (#3161)

- **A peak read as an assigned neighbour's isotope line keeps a lower tier
  the run held it at.** In-app peak assignment reads a peak on an assigned
  neighbour's isotope line as that line, at *candidate*. A peak the run held
  below assignability came back at *candidate* that way, whether its own
  evidence held it there or the *off calibration* cap did; it now stays below
  assignability (*read as a neighbour's line*,
  `docs/user/how-it-works/peak-assignment.md`). The checks that judge a run's
  rows now make every change of reading first and only then apply the caps,
  which only lower a tier, so the order of the caps decides which one a row
  names, never its tier. The ingest fold without a run reads the lists'
  compounds in the partner rule as a run does.

- **Applying an m/z calibration to one file no longer drops its batch's
  pending recalibration.** The apply set every batch it touched to rematch,
  so a batch waiting on a recalibration lost the flag, and a refresh then
  cleared it without its other files being recalibrated. Such a batch now
  stays at recalibrate, and so does one a forced rematch flagged for a
  recalibration while the apply ran.

- **A copied batch keeps its chemistry context.** Copying a sample batch now
  carries the chemistry context the original names, so peak assignment runs
  on the copy search under the same context instead of the dataset's.

- **The hosting guide's egress allow-list names Docker Hub and Turnstile's
  host.** `mascope prod update` pulls every image in the compose file, the
  Postgres and Redis images from Docker Hub as well as the release images
  from GHCR, so a site that allowed only the listed names had every update
  fail at the pull. The list now gives Docker Hub's registry, token and
  layer-download hosts, with a pointer to Docker's own list, since the
  download host has moved before. It also names `challenges.cloudflare.com`
  for a server with Turnstile on, and the runbook's "Turning Turnstile on"
  now says the server must reach it: the backend checks every password
  sign-in there and refuses the sign-in when it cannot reach it.

- **The pen-test's client-address controls no longer fail on a backend that is down.**
  `IDENT-01` and `IDENT-02` counted every login an edge answered, such as
  nginx's 502 page or a gateway's 403, as one the backend let through
  unthrottled, and reported a high-severity spoofable rate limit against a
  healthy one. They now count only the backend's own refusals of those logins,
  and a burst the backend did not answer is reported as not assessed.

- **A stale peak store that cannot be rebuilt no longer resets its batches.**
  `rebuild_stale_peak_stores` now detects a file's peaks before it sets the
  batches holding its samples to rematch and removes their matches. A file
  with no instrument configuration, or whose detection fails, keeps its
  batches and matches, however many runs fail on it (#3095).

- **The pen-test suite warns about a probe resource the target refused to delete.**
  Teardown counted a resource as left behind only when its delete raised, and
  httpx does not raise on an error status. A delete refused with a 401, 403 or
  5xx passed as removed, so a throwaway peer account or probe workspace could
  stay on the assessed deployment with no warning. Any answer but a 2xx or a
  404 now raises the `left probe resources on the target` warning, with the
  status it got.

- **The assignment's calibrant cap reads a stitched sample's lines against
  their own scan range.** The mass gate leaves a source line brighter than
  the calibrant cap out of its anchors, by its share of the ion current.
  On a sample stitched from several scan ranges that share was taken of
  the polarity's ion current pooled over every range's scans, where the
  line is averaged over its own range's: a bright reagent line read as
  several times its share and a line of a narrow window as a fraction of
  its own. Each line's share is now of its own range's ion current, as the
  m/z calibration already measures each range's calibrants.

- **A target's TOF isotope lines hold two faint lines one peak holds as one
  line.** Two lines each under 1 % of the brightest, between half and one peak
  width apart, that together reach 1 % are now one line, as the untargeted
  search predicts them (#3163). It applies to target ions created or changed
  from this release on.

- **A batch pin is asked whether its isotope lines are there.** *Use this*
  on a batch peak is judged as an assignment by hand on one sample is: a line
  the pinned formula predicts that the sample's spectrum lacks holds the pin's
  reading at *candidate* in that sample, and the measurement shown before the
  pin says so. A sample is asked at the threshold and window its assignment
  run asked its own rows' lines at.

- **The batch's untargeted search reads chlorine and bromine from their twin
  line**, as an assignment run does, and sets aside the source's reagent
  lines and the detector's ringing before it searches.

- **The ingest fold reads a labelled reagent's lines at the purity of the
  sample's ionization setup**, not the element's default, as a run of the
  sample does.

- **A decoy run searches under its control's chemistry context.** A decoy of
  a run on *Auto* reads the context the batch or dataset named when its
  control ran, so renaming it in between no longer puts the decoy under
  another context; one whose reagent profile or context would still differ
  is refused.

- **The peak inspector's close alternatives are measured through every
  channel the row's run searched**, the secondary channels it opened
  included, so a formula that fits the peak only through an opened channel
  is placed instead of reading *could not be placed*.

- **A mechanism that removes an atom no longer reads a molecule without it.**
  The composition search and *Detect series* read C6O6 through `[M-H]-`, and
  any molecule without chlorine through `[M-Cl]-`, naming an ion one atom off
  its own m/z. They now refuse such a molecule through every mechanism, as
  target ions and neutral losses already did.

- **The assignment bench queues its runs and ends cleanly when it is
  stopped.** Runs waiting for the bench's lock now take it in the order they
  asked, and each says its place and who is ahead. SIGTERM, SIGHUP, Ctrl-C,
  or a starter that goes away end a run through its cleanup: the backend
  stopped, the database put back, the lock freed, and a `stopped` `run.json`.
  A backend that an earlier, killed run left on the bench's port is stopped
  at the next start instead of refusing it. A run with no card adds one line
  under the PR's bench comment instead of replacing its card, and
  `bench.py post <ref> --pr N` posts a card that a run made but could not
  post (`tooling/assignment_bench/README.md`, "One run at a time" and
  "Asking for a card on a PR").

- **Peak assignment labels name things in words, and the help names what is on
  screen.** The batch ledger's tier filter listed the API's keys
  (`below_assignability`), and the batch chart's hover and the hovers of an
  imported run's engine tier (in both ledgers and the peak inspector) printed
  them; all now name the tier in full (*below assignability*). The run
  selectors show a run waiting for its task as *queued* rather than `pending`.
  The peak inspector's line under the formula names where the row came from
  (*list match*, *formula search*, *by hand*, *reagent*, *artifact*) instead
  of the source's value, and the Peak Browser's source mark says it on hover.
  The batch ledger's help names the **Rebuild batch ledger** button by its
  label, the Peak Browser's help says the chip carries the evidence rather
  than the fit score, and plotting a species the batch ledger has not loaded
  says to open the *Batch peaks* ledger from the sample ledger's header
  instead of a tab that does not exist. The **Assignment Runs** help describes
  the *Copy* and *Batch ledger* engine chips. The API's tier bands are
  described as the evidence (fit x plausibility) they are read against, not
  the fit score, and the API, the SDK and their docs list all five assignment
  sources (`database`, `untargeted`, `manual`, `reagent`, `artifact`).

- **Ratio-stability grades no longer depend on the order of *Read
  co-variation* and the ratio pass.** The ratio stability runs after the
  co-variation in every pass, so a drifting channel pair whose channels
  co-vary reads `drift` whichever step was pressed first.

- **A later known-species decision that reads a species absent withdraws the
  earlier claims.** The members and in-app rows it rewrote read again what
  they read before, but for rows a person assigned by hand since; a water
  ladder rung that no longer passes withdraws its claims the same way.

- **A water-ladder claim stays the batch's after the ladder's record comes
  off.** The mark lives on the member, so *Decide known species* no longer
  counts such a member as its file's own test.

- **Detect series after an interrupted detection measures every sample.** A
  proposal on a batch peak that already reads its formula is measured on the
  members that do not read it yet, and a sample folded in while a detection
  runs no longer takes the series' records off.

- **A stamped isotope line pairs in the ratio stability with the row it is
  drawn under.** The batch ledger and the ratio pass read one owner link per
  isotope line (`line_owner_id` on the ledger rows), so the Continuity badge
  describes the pair the row is shown in.

- **No in-source fragment pairs through a multimer channel.** Two compounds read through
  a channel such as `[2M+H]+` are no longer marked a possible in-source fragment pair:
  their ions are the loss twice apart, not once, so the reason named a gap they do not
  have.

- **A sample only folded into the batch ledger is read at the model its
  fold fitted.** The ingest fold and *Rebuild batch ledger* keep the model
  they scored a sample's rows at, so the inspector, *Use this* and the
  batch's *Search untargeted* read the sample there rather than at the
  instrument class's width and the default line tolerance.

- **The batch search reads a sample's width, centre and line tolerance from
  one run.** It read each from its own query for the latest run, so a run
  completing mid-search could mix two runs' numbers.

- **A sample assigned again keeps what its batch decided about it.** A
  sample's run now reads every decision the batch stages made about it, not
  only the known species and the series. A rung of a reagent ion's water
  ladder that the batch passed in the stretch of acquisition the sample was
  acquired in is claimed as the reagent's ion, in a sample assigned again and
  in one folded in for the first time alike; a sample acquired outside every
  stretch the rung passed in claims none. A listed compound the batch
  decided present is committed on its peak at candidate, the decision named
  among the row's tier reasons, where the run read the peak another way or
  not at all. A row the batch stripped as another row's isotope line is read
  as that row's line before the run judges it. Until now a sample assigned
  again dropped all three, and its ledger disagreed with the batch's until
  the batch steps ran again. A decoy run claims the source ions and the
  listed compounds as its control does, and reads no strip and no series.
  Each run records which version of each batch stage it read
  (`config.batch_decisions`).

- **The SDK's listings hand over their audit times as datetimes.** The
  workspaces, datasets, batches, samples, ionization mechanisms and
  ionization modes listings now return their `*_utc_created` and
  `*_utc_modified` columns as UTC datetimes, as the peak-assignment listings
  already did, instead of text. `mascope_viz` no longer fails to build a scope
  when one batch was last changed on a whole second and another was not.

- **A batch pin is asked its isotope lines in every sample.** *Use this* on a
  batch peak asked the spectrum for the pinned formula's isotope lines only in
  samples whose assignment run had recorded the gate it asked at. A sample only
  folded into the batch ledger at ingest, the default, or one whose run predates
  the missing-line check, was asked none, so the pin could stay *assigned* with
  a line missing. Such a sample is now asked at the gate a run of it would ask
  at, the one a reading the batch carries into it by itself is asked at.

- **A completed Assign batch no longer leaves the isotope lines out of date.**
  The series stage runs after the isotope lines, and it could move a batch
  peak the isotope lines were read against (its stripped rows, or its
  predicted lines) to the formula a series proposed. The lines' record then stood for a reading the peak no longer
  held, so every pass ended with the isotope lines stale, and the next pass
  started there to the same end. The series now yields to the isotope lines:
  such a batch peak keeps its reading, and a series proposes it nothing but
  that reading. The series' run summary counts these peaks as
  `anchors_yielded`.

- **A peak store without peak ids is read as a stale store.** A store
  written before peak ids were kept, and missed by the migration that gave
  stores their ids, made the sample's peak list fail with an unexpected
  error, and every batch refresh failed its samples with a raw message. It
  now answers with the stale-store message, a batch refresh counts its
  samples as stale and queues their file's peak detection, and
  `rebuild_stale_peak_stores` counts and rebuilds the raw Orbitrap ones. A
  TOF or converted file's store is rebuilt by *Detect peaks*, or by the
  refresh that queues it.

- **A thin Orbitrap file no longer pools its own scans twice.** The pooled envelope
  curve of a file too thin for its own read a copy of the sample in its batch, or an
  overlapping time window of the same file, as one of its six neighbours, so it counted
  the file's own lines twice. Such samples are now left out; a window of the same file
  that shares no scans still counts as a neighbour, placed in time by its own start, and
  the run's record marks it as being of the same file.

- **A missing secret file no longer leaves a server without its database.**
  An update or a `mascope prod up` used to let compose stop half-way when a
  secret file the compose file declares was missing: Postgres and Redis were
  replaced and never started. This happened when the installed CLI was older
  than the compose file. The CLI now checks every declared secret file before
  any container is touched. It makes a missing one the compose file's new
  `x-mascope-secrets` block says how to make, so a CLI older than the compose
  file still makes a secret a newer release added. Any other missing file
  stops the start with the stack untouched, and an unattended update reports
  it without holding the release (docs/maintaining.md, "Unattended updates").

- **A batch decision the sample's lists hold is fitted as a run fits it.**
  When a batch stage measures a reading on a sample whose lists hold its ion,
  its lines on peaks the reagent or artifact pass claimed are left out before
  the fit, as a run's Stage A leaves them out. Before, such a line still
  counted, as found or as missing, so the reading's fit and tier could differ
  from the run's row.

- **`mascope_viz` names a target ion without a compound name by its
  formula.** The server names such an ion `""`, and the campaign store kept
  it, so a legend entry, a normaliser's name and a summary's name read
  blank. The store now holds a blank name as none, and a species is named
  by its name, else its formula, else its series key.

- **A TOF re-calibration matches against the mode's current collections.**
  `recalibrate_tof` now gives each acquisition batch of a re-calibrated
  file the calibrant and diagnostic collections of the current version of
  its ionization mode before it matches the file, as ingest does. A batch
  whose collections changed goes to `rematch` and is rematched in the same
  run. Before, a batch made under an earlier version of the mode kept that
  version's collections, and its samples were matched against them.

- **The formula search's hand button follows the inspector's rule.** *Find other formulas
  for this peak* no longer offers its hand button to a viewer of the workspace, nor on a
  run that is not the sample's result: an earlier run, a newer one that has not
  completed, the batch ledger or a decoy. On those it wrote a change by hand into the
  run on view, which the inspector treats as read only. A lock stands in the button's
  place and says why; the search itself still works.

- **Two assignment runs of one sample read the reference lists' lines in the
  same order.** A run's known set was ordered by the reference ions' ids,
  which are minted at random in each server process, so two runs of an
  unchanged sample recorded their envelope observations in different orders,
  and any step that keeps the first of two equals could choose differently.
  The ions now keep the order the reference expansion gives them.

- **A batch reading through a channel its sample did not open is held as on the sample
  that opened it.** The batch search's propagation, *Detect series* and an import measure
  a batch decision on each member. Where the reading goes through a secondary channel the
  member's sample did not open, such as ammonium on a uronium sample with no ammonium
  carrier, it now reads *candidate* unless a list or the mode's own channels corroborate
  it, and a partner-gated channel holds it to its partner. Before, it read on its evidence
  alone and could reach *assigned* where the sample that opened the channel held it.

- **Peak assignment predicts an Orbitrap's merged isotope line as the peak's
  height.** Isotope lines closer than half a peak width are one peak. On a
  TOF, whose intensity is a peak's area, that line is still the sum of its
  members. On an Orbitrap, whose intensity is a peak's height, it was summed
  the same way, so the line was predicted too tall and off its peak. Its peak
  then read low, and siloxane silicon lines fell out of Stage A to be read as
  compounds of their own. Such a line is now its brightest member, at that
  member's m/z, with only the members very close to it added. The farther
  members stay named on the line. Stage A and the untargeted search predict
  the same lines.

- **A copied batch keeps its assignment settings and its seeding.** Copying
  a batch dropped the assignment settings saved on it and its
  `seed_batch_peaks`, so the copy's passes ran on the engine's defaults and
  the copy of a seeded batch was unseeded. The copy now keeps both, the
  settings exactly as the original saved them.

- **A refitted TOF file still says how far off it was acquired.** A TOF
  fit's calibration record now keeps the acquisition software's axis
  through every refit, and the time it was written. A refit used to replace
  the converter's coefficients and observe its lines on the axis the fit
  before set, so the calibration trend showed a refitted file 0 ppm off and
  the acquisition-drift badge forgot an offset below its 50 ppm limit. The
  trend now reads each line's offset on the acquisition axis, the same on a
  refit as on the first fit, places a calibrant collection change when the
  new version was first fitted rather than when its oldest file was
  acquired, and serves each line's offset beside its residual. A file
  fitted before this keeps what its record knew on its next refit: the axis
  read again from its TofDaq file, or its lines' offsets where that file is
  not in the filestore, or the drift its badge carried where it was refitted
  already. The badge's drift is read from the same offsets,
  with its sign. No m/z moves.

- **A browser table keeps its focused row and scroll position through a
  reload.** The "loading..." spinner of the sample, batch, dataset, ion and
  collection tables is now drawn over the table instead of replacing it, so
  an Enter on a focused ion row opens its match even while the list reloads
  for a shared link's sample.

- **Isomeric targets in one batch peak each keep their compound.** When two samples'
  peaks at one batch peak were matched to two isomeric target compounds through the same
  ion, such as glucose and fructose, the batch kept only the first. A sample read off the
  batch ledger showed that first compound on its rows, and the *Batch peaks* ledger named
  it for the whole peak. Each member now keeps the compound its own sample matched. A
  sample's rows show their own target, and the batch peak names a target only where its
  members agree. A batch folded before this change shows each sample's own target once
  that sample is folded again.

- **Recomputing a sample file's peaks keeps one progress bar to the end.**
  The request no longer reports a success of its own the moment it is handed
  to the file converter. That early success closed the progress bar before
  any detection ran, filed a success in the notification log, and left the
  converter's progress to open a second bar. The bar now stays open until the
  converter reports the outcome, with one toast and one row in the log. A
  request refused before it reaches the converter still reports its error.

- **The uid 1000 warning covers the directories the images write to.**
  `mascope init`, `mascope prod up` and `mascope prod doctor` warned only
  about secrets the published images cannot read. They now also check the
  env's filestore and logs and the pre-migration dumps' directory, which a
  home made by another user leaves unwritable to uid 1000. The warning names
  one command for exactly the paths found, each quoted, so a home path with a
  space no longer gives a command that chowns the wrong paths. The printed
  fix of `mascope env sync` is quoted too.

- **A cancelled rematch returns its database connection.** A batch rematch
  stopped part way unlocked its batch but left its connection checked out of
  the pool until garbage collection. It now closes it as it releases the claim.

- **The batch chart names a reagent or artifact peak as the ledger does.**
  The hover of such a batch peak read "Tier: unassigned" under a trace named by
  its m/z, while the *Batch peaks* ledger showed a **reagent** or **artifact**
  chip and named its ion. The hover now names the role, and the trace and the
  selection's filter chip name the ion.

- **The TOF re-calibration runner says how to start again after another run.**
  When another run holds the ledger, `recalibrate_tof`'s refusal now says to
  remove `STOP` once that run has ended and to start again, a run with
  `--skip-backup` and a rollback without it; when a rollback holds it, it says to wait for the rollback,
  which `STOP` does not end. A run started while `STOP` is still there warns
  that it will refit nothing.

- **`mascope-viz view` lists a polarity-switching batch's run change once.**
  The text output printed a `+-` batch's run change twice, as two identical
  lines, and counted it twice. Entries of one moment, batch, before and
  after are now one line that names its polarities ("polarity -",
  "polarities + and -"), and the count is of lines. `--json` keeps one
  entry per polarity.

- **A tab picked while a shared link opens stays picked.** Opening a match,
  or clicking another tab, in the first seconds after a shared link loads no
  longer gets undone: the app used to move back to the link's tab once the
  link's workspace, sample and collection had loaded.

- **A batch Recalibrate no longer drops a recalibration it did not do.**
  Recalibrating a batch marked every other batch sharing one of its files
  for rematching, over a recalibration that batch still owed for its other
  files. A recalibration that failed for some file put the batch at rematch
  too. A refresh then cleared either batch to ready with its files still on
  the old calibration. Both now stay marked for recalibration.

- **The backend turns unhealthy when it loses Postgres or Redis.** Its compose
  healthcheck only checked that the backend's port was open. A backend whose
  database and Redis were stopped therefore stayed `healthy` for
  `mascope prod doctor`, the monitoring push and the update's health wait
  (#3470). The check now asks a new readiness route inside the container,
  `GET /ready`. It answers 200 only while the backend reaches both stores, so
  five failed probes, about 50 s, mark the backend `unhealthy`. It turns
  healthy again by itself once both answer. The route says ready or not
  ready and nothing else, nginx does not pass it on, and each backend worker
  logs what it could not reach once each time that changes.

- **Peak assignment scores a low-mass line at the width its mass z reads.** Where a
  run's centre follows the mass range, a row's *mass z* was read in a width floored at
  0.03 mDa below the masses the centre was fitted on, and its fit score in the run's one
  width. Both now read the floored width, line by line. On an Orbitrap this reaches only
  lines below about m/z 50.

- **An engine's batch result reaches both instrument types of a mixed batch.**
  A batch that holds Orbitrap and TOF files keeps a batch peak of each type for
  one species, and an import landed each row on only the nearer of the two: the
  other type's batch peak kept no annotation and no engine verdict. A row now
  lands on the nearest batch peak of each instrument type, each measured on its
  own type's samples, and is skipped only when it landed on neither. The run's
  summary adds `rows_landed` and `anchors_matched_by_instrument_type`. A batch
  of one instrument type imports as before. (#3049)

- **The assignment bench keeps a reused card's record.** A card reused while
  `bench.py init`, `reference` or `baseline <card>` ran was dropped from the
  bench's state when that command saved, so `status` and `post` no longer
  found it. Each command now writes only its own part of the state, and two
  writes at once no longer share one temporary file.

- **A thin Orbitrap file's envelope pool reads time windows as the scan readers do.**
  Peak assignment leaves out of a thin file's pool any sample of the same file that
  reads some of its scans. It used to treat two windows that touch, one ending where
  the next starts, as sharing none, though both read the scan at that time, so each
  pooled the other with that scan counted twice. A window now includes the scans at
  both its bounds, a zero-length window inside a wider one counts as sharing its scan,
  and a window bound that is not a number counts as open, whichever sample is read.

- **A batch stage that cannot read one sample no longer runs again on every
  press.** A stage that skipped a sample whose file could not be read, such as a
  moved peak file, stayed out of date, so *Detect series*, *Read co-variation*
  and *Read batch checks* each ran the untargeted search again first, with the
  same sample failing each time. Such a stage is now current with the samples
  it skipped, and the batch's assignment status and *Details* name them. A
  skipped sample whose file reads again makes the stage out of date, and the
  next pass reads it (mascope#3356).

- **Run history no longer opens a run with no ledger to show.** Picking a
  failed, cancelled or running batch run showed an empty Batch peaks ledger
  as that run's, which read as "that run left nothing". Such a run is still
  listed, but cannot be opened, and its row says why: a failed run left the
  ledger as the run before it, a cancelled run's writes stand in the current
  ledger, and a running run has not finished.

- **A click on an Assignments row while the sample's peaks load is kept.**
  The Sample tab's ledger can list its rows before the sample's peak list
  is in, and a click on a row then did nothing: no selection, no focused
  peak, no inspector. The row now stays selected and its peak opens once
  the list lands for the same sample. A click on another row, a second
  click on the same one, or a switch to another sample before then drops
  it.

- **A sample's next run keeps a peak its batch kept.** A run claims the source
  ions its batch decided are there, a known species or a water-ladder rung,
  after the target library and the search have read the sample, not before
  them. It then keeps their reading where the batch's own claim keeps a
  sample's: the target library names the peak (or, for a rung, a reference
  list), the peak is another reading's isotope line or another claim's, or the
  reading carries an isotope line the ion cannot have. Before, the run claimed
  such a peak for the source and its fold brought a reagent member into the
  batch peak, so the sample's ledger and the batch's disagreed until the next
  pass. A claimed ion's row keeps the reading it displaced among its
  alternatives, and a decoy run claims what its control claimed.

- **A run's known set keeps one order when a mechanism row is rewritten.**
  The sample's ionization mechanisms, the secondary channels a profile adds
  and the target library's lines are now read in id order, not in the
  order the database happens to store them. Two runs of one sample list
  their known set and their envelope observations alike after a mechanism
  is edited or the database is restored.

- **The Level column and the inspector's level chip read a live claim's level.** Where a
  verdict states a level, such as *Confirmed · Level 2b* on a named structure, the
  sample and batch ledgers' **Level** column, its filter and the inspector's chip now
  show that level in place of the engine's, and the chip's hover says whose it is,
  *claim* or *engine*. A level-1 batch claim reaches only the samples inside its window,
  and a claim recorded before the scale's letters shows its number alone.

- **The assignment bench no longer waits two hours on a run the server never
  ends.** A run that has not ended 20 minutes after it started, or 60 with
  the decoy arms, is left off the card as `stalled` and the set goes on
  without it. Nothing more is launched on that sample, which the server
  holds busy; `bench.py run --run-limit-min` sets the limit. A sample whose
  assign request keeps failing is left out after six tries 10 s apart,
  and `run.json`, the console and the PR comment say why, with the server's
  status and message (without the path or the error's reference), instead
  of reading as over budget.

- **An assignment run that fails while the database refuses connections
  still ends failed.** When Postgres ran out of connections, the run's
  failure could not be recorded either, so the run stayed running until
  the backend restarted. It blocked a new assignment of its sample, and a
  client waiting on it never saw it end. The run's end is now retried for
  about a minute while the database refuses connections, and the error
  that ended the run is logged and raised even when that write fails.

- **The series floor now holds right after Assign batch.** A faint lone
  peak a batch series names stays a candidate on the batch ledger straight
  after the series stage, not only after the sample's next run. A reading
  the batch measures itself now records its peak's signal-to-noise, as the
  formula search records it on its own rows.

- **A list hit's identification level lists the rivals only plausibility
  held back.** The formula search named against a list hit only the
  formulas its evidence, fit times plausibility, could not separate from
  it. A formula whose fit tied the list's and whose plausibility put it
  behind was never named, so the level could not list it and the row could
  read 4 where that rival should have held it at 5a. Such formulas are now
  measured into the peak's rival set beside the others and listed *open*,
  held by plausibility. The search's candidates past its limit of 64 a peak
  are counted too, as rivals not tested, and the row's level says so.

- **A batch assignment pass that fails while the database refuses
  connections still ends.** When Postgres ran out of connections, a pass's
  failure or cancel could not be recorded either, so its batch run stayed
  running until the backend restarted, and **Assign batch** refused every
  later pass on that batch. A batch run's end, and the end of the stage the
  pass stopped in, are now retried for about a minute, as a sample's run's
  is, and the error that stopped the pass is the one reported even when that
  write fails.

- **The identification level shows in a narrow ledger.** The ledger dropped its
  **Level** column first as it narrowed, and beside the spectrum or the batch chart it
  is usually narrow enough that the level was never on screen. The column still gives
  way first, but each row now shows its level as a compact chip beside its tier chip,
  the engine's level too while **Show › Engine tier and level** is on. The level's
  filter and sort are under **Show › Level**, at every width.

- **A formula the search found no longer reads 5a for rivals it tested.** When
  a peak kept more rivals than *Max alternatives* stores, the identification
  level counted every rival past the cap as untested. The other readings' lines
  on the peak among them were measured with its rivals, so a peak whose rivals
  all fell to a test now reads 4. The search's shortlist names past the cap
  still count as untested. The provenance's new `formula_only_past_cap` and
  `contenders_past_cap` say which kind the cap cut; `rivals_past_cap` keeps its
  count. Level rules version 5.

- **The inspector card's isotope pattern reads down its lines.** Its section no
  longer folds shut each time a line of the pattern is clicked, and a line not
  found or not tested now moves the spectrum to where it was expected. Every line
  can be reached from the keyboard. The M0's abundance error reads `-`: the other
  lines are measured against it.

- **A calibration apply that fails no longer leaves its batches locked.**
  When applying an m/z fit to a file raised, every batch with a sample of
  that file stayed at `processing` until the backend restarted, and a batch
  waiting on a recalibration then lost that wait. The batches now go back to
  `recalibrate` or `rematch` at once.

- **Assign sample waits while the sample's run is in progress.** The
  button in the assignment bar, and the dialog's own **Assign**, stayed
  clickable while a run of the sample was queued, running or importing,
  and a second click was refused by the server as busy. Both now wait with
  a spinner and say why, and come back once the run ends. A double click
  on **Assign** sends one request, and a refusal as busy reads the sample's
  runs again, so the run that holds it shows.

- **A candidate row says what holds it there.** The peak inspector's **Why** box now
  opens with one line, *Held at candidate: ...*, naming the rule that caps the row, the
  evidence band when fit × plausibility is under the assigned band, or that an
  isotopologue is held with its M0. A row at a high fit no longer reads candidate with its
  reason buried in the list below. The tier chip on the card carries the cap mark the
  ledger's has, and hovering a tier chip names the cap.

- **An isotopologue's ledger tier chip marks its own caps.** A line the mass gate doubts or
  found off its M0, and a peak read as a neighbour's isotope line, now wear the cap mark
  on their tier chip in the ledger, as every other capping rule does.

- **The search's line in a batch pass's checklist counts the batch peaks it did not
  search again.** After a fold-in, **Assign batch**'s **Details** read "2 of 12 batch
  peaks assigned a composition" with no word of the batch peaks the search left out
  because nothing it read of them had changed. The line now ends ", 186 not searched
  again", and a pass that searched none of them reads "186 batch peaks not searched
  again" rather than "0 of 0 batch peaks".

- **A list hit's grid rivals are drawn from 64 ions, not 64 spellings.**
  When the assignment weighs a reference-list reading against the formula
  search's candidates for its peak, it scores the 64 nearest. Readings of
  one ion through different neutrals or mechanisms each took a place of
  those 64, so a dense window scored fewer distinct ions than the
  untargeted search does on the same peak, and its identification level
  counted the rest as left unscored. The window is now elected to one
  reading per ion first, as the untargeted search's is.

- **A peak assigned by hand as an isotope line no longer disappears.** Assigning a
  peak as one of a formula's isotope lines (`M+2`, `M+4`) left the row out of the
  **Assignments** ledger and its tier counts. It is now a row of its own, its line
  beside the formula. It is stored as the line, so a rebuild of the batch ledger
  reads it as a line of its compound rather than as the compound at the line's m/z,
  and the line's batch peak keeps its family. The batch's vote on a line's batch
  peak now leaves out every line that names no main line, a run's own included, so
  rebuilding a batch ledger from existing runs can link a batch peak as an
  isotopologue where it was linked to none before.

- **A batch decision measured on a sample weighs the rivals a run would.**
  The batch search's propagation, *Detect series* and an imported batch
  result measured their reading on each sample's peak with no rival beside
  it, so the candidate-density rule (*rivals left standing*) never held it:
  on a crowded mass the sample the search read held the reading at
  *candidate* while every other sample read it *assigned*, and the batch
  peak's consensus followed them. Each measured reading now has the
  formulas the search's element ranges hold for its peak's mass scored
  beside it, as a run's search scores them, and those the evidence cannot
  separate count as its rivals. A reading a list holds also records what
  the search saw on its peak, so its identification level lists those
  rivals instead of reading them as not measured.

- **The inspector says why a searched formula has no confidence.** A row the
  formula search elected, from a run with winner confidence off, now reads *not
  measured: winner confidence was off for this run* in its **Confidence** box,
  read off the run's own settings, where it read *not recorded by the run*. The
  identification level's *would lift it* no longer asks to *measure the
  shortlist*, which no setting of the app does: it says the rivals were not
  measured, on rows of older runs too.

- **The verdict popovers fit the window.** Record a verdict, opened from a
  ledger row near the window's foot or from the inspector card's verdict
  bar, ran off the bottom of a short window, its save buttons with it. It
  now opens above its anchor where there is no room below, and when it is
  too tall for either side its form scrolls while its buttons stay in view.
  The Batch peaks ledger's level, "+n" and ratio popovers and the ledger's
  Show and More menus are kept inside the window the same way.

- **A narrow ledger fits more of its row.** Beside the spectrum or the batch chart, the
  Assignments and Batch peaks ledgers ran past their edge, cutting the tier's level
  chip. There the tier chip now shows its dot alone, its name on hover, the Tier
  header's *provisional* mark shortens to an asterisk, and the Intensity column
  narrows to its number under a short **Int.** header.

- **The Time series names a ledger-served sample's isotope lines.** On a
  sample the batch ledger serves, the legend read bare m/z values. It now
  names the M0 and each substitution as the inspector card's Isotope pattern
  does, from the measurement the card takes, without fetching the traces again.

- **A card opened from the batch ledger counts the samples that agree.** Its batch line
  now reads *in 5 samples, 2 of the 3 whose run reads a formula agree* instead of a
  share. A formula pinned by hand that no sample's run reads no longer shows *0% of
  their formulas agree*: the line gives the number of samples alone. The line's tier chip
  shows the cap mark the ledger's chip shows. The batch peaks read and the SDK's
  `batch_peaks.list` serve the two counts as `n_assigned` and `n_winner`.

- **A row the batch reads as a compound's isotope line says why it has its
  tier.** *Strip isotopologue rows* rewrites a sample's row into the
  isotopologue of a brighter compound, at that compound's tier, and left
  the row with no tier reasons: the inspector's **Why** box was empty and
  the tier chip beside it showed no cap. The row now carries the reason
  every isotopologue row does, that its tier is its compound's, marked as
  a cap where the compound's row is capped. A row stripped before this
  fix gets its reason when its sample is assigned again. Running the
  stage again does not add it.

- **The peak inspector no longer counts a radical as a rival to a molecule.**
  Where a peak's formula is a molecule, **Alternatives** marks a radical
  *radical, no rival*, lists it after the rivals and leaves it out of their
  count, as the assignment run does. It keeps its fit and its *Use*. The
  assignment's detail and its `alternative-scores` answer mark such an entry
  `radical_beside_molecule`. ([#3731](https://github.com/ultra-trace-systems/mascope/issues/3731))

- **The Why box names the batch's decision for an isotope peak too.** Where the batch's
  decision on a listed compound put the M0 at candidate, its isotope peak's **Why** box
  said *no reason recorded*. It now says *At candidate with its M0, on the batch's
  decision*, as the M0's own box names the decision.

- **Every notification of a burst gets its toast.** Notifications that
  arrived at the same moment showed only the last one: an upload in which
  several files failed showed one failure, while the badge counted them all.
  The summary and each failure now show, up to the limit on toasts on screen.
  Panes that follow a task by its notifications no longer miss one either.

- **The isotope tile gives no total where none is known.** On a row with no
  record of which isotopes a run asked for, the inspector card's *Isotope peaks
  found* tile always read as complete, such as *3 of 3*. It now gives the number
  found alone, *3 found*, and says why on hover. The **Isotope pattern**
  section's folded line reads the same. Examples of such rows are those
  the batch ledger serves, reagent rows, and the rows of imported runs and of
  older runs. An isotope peak assigned by hand now counts of its main peak's
  total, where that peak has a record.

- **Deleting a sample takes it out of its batch's peaks.** A batch peak's
  sample count and consensus kept counting a deleted sample, and a batch peak
  whose samples were all deleted stayed in the ledger and the chart with
  nothing behind it. Both are now put right at once, also when a sample is
  moved to another batch and when its file is processed again. Deleting
  samples from a large batch takes longer for it. Batch peaks left stale by an
  earlier deletion are not repaired by this.

- **A close alternative used at one of its isotopes is stored as that
  isotope.** **Use** on an alternative read at a compound's `M+1` or `M+2`
  stored the compound's monoisotopic ion. With no main peak to fold under, a
  rebuild of the batch ledger could then list the isotope as the compound
  itself. A run now records the isotope's formula on such an alternative, and
  *Use* stores it as the peak's ion. An alternative that does not name its
  isotope, as in some older runs, is stored with no ion, and the message says
  so. For peaks already assigned this way with no main peak, the upgrade stores
  the isotope's formula as the ion where the peak has one, and otherwise clears
  the wrong ion. A rebuild of the batch ledger can still list a peak with no
  ion under the compound's formula, if no other sample links its batch peak to
  a main peak.

- **The previous and next batch arrows open a batch as it is now.** The
  arrows beside the batch name stepped through a copy of the batch list made
  when the first batch was opened. A batch changed since then opened as it had
  been: the status icon over its samples could say up to date when a rematch
  was due, and its name and description could be old. A batch created since
  was skipped, and a deleted one was still offered. After a page reload with
  a batch open, both arrows were off. The arrows now step through the current
  list, with the search and in the order the batch table shows, where
  "Batch 2" and "Batch 10" go by their numbers.

- **Edit sample is no longer offered on an ingested sample.** Saving the edit
  failed, with a validation message meant for a developer, unless the sample's
  type was changed too. The entry is now disabled and says why. To change the
  type of an ingested sample, use the API and set `sample_item_type` to a user
  type. As before, only an owner can do this while the sample is locked. A
  request that carries the type `ACQUISITION` is refused as before, and the
  refusal now says what to do.

- **Enter and Space on a ledger row's m/z open it.** In both assignment ledgers the
  keys selected the row instead, and the m/z never opened.

- **A ledger lens says which of its rows differ from the group.** A
  sample's lens lists the batch's group, and the sample's row on a member's
  peak can read it otherwise, as after a hand assignment. Such a row was
  listed under the group's channel with nothing saying why. It now says so
  under its **Channel** or **Step**, such as *differs: batch reads
  C19H32O12*, with both readings on hover, and the bar counts it apart.
  The sample's lens also reads the batch's group again when the rows
  reload. In the batch's ledger, a lens on a group the ledger shown does not
  have marks the rows that differ from it, such as *differs: listed as
  C6H10O4*.

- **A main peak assigned by hand as one of its own isotopes lets go of its
  isotope peaks.** They used to stay under it, so an isotope peak owned
  isotope peaks. Now they are released as when the compound is replaced: the
  run's own and the claimed ones are unassigned, and the ones you assigned by
  hand stand on their own. Assigning the compound to the peak as its main peak
  again brings them back, and assigning it as an isotope no longer does. The
  engine's tier and level on the main peak are cleared with them. The message
  after a change now gives the m/z of the isotope peaks it unassigned.
  On the inspector card, the note on your change counts the isotope peaks
  *Undo* brings back by the same rule, and the note on an unassigned isotope
  peak says what restores it.

- **A TOF peak that is only a fit to the baseline is now flagged weak.** The
  TOF peak fit has no baseline term, so on a file whose baseline sits above
  zero it fits the baseline as peaks. Where peaks are wide, at a resolution
  of 10,000 above about m/z 1260, it tiles every unit mass with up to five of
  them. Most had no signal-to-noise, which no cutoff flags, and the rest read
  above the cutoff, so they reached the peak list, matching and assignment,
  which found formulas for them: in one published nitrate data set, 36 % of
  the readings the engine committed were on such peaks, none of them
  *assigned*. A TOF peak is now also weak when it stands less than three
  times its baseline's spread above that baseline. The baseline is read from
  the spectrum, from its most common value, so that the ions around a peak
  are not taken for it, and its part of the peak's height is taken off.

  In that data set the rule flags over 92 % of the listed peaks. Detected on
  half of a file's scans and measured on the other half, the peaks it flags
  are noise. In a second data set it flags 10 % of the list: part of those
  peaks stand on real signal, but their m/z repeats little more often than
  by chance. Files with a baseline near zero mostly keep their lists: in a
  third data set the rule flags nothing. Of ten other such files, six
  together lose 0.2 % of their peaks, three lose 0.5 %, and one in positive
  mode loses 10.8 %. The
  heights, areas and signal-to-noise of the peaks that stay do not change
  (`docs/user/how-it-works/peak-detection.md`, *Height Above the Baseline
  (TOF)*). A file detected before keeps its flags until its peaks are
  detected again, or until `reflag_tof_weak_peaks` flags them in place.

- **An isotope line past a sample's last listed peak is asked, not skipped,
  where the sample measured that far.** Peak assignment called a predicted
  isotope line *not tested* when it fell beyond the first or last peak of the
  sample's peak list, which the run took as the ends of the spectrum. That
  list leaves out the peaks detection flags weak or satellite, so on a TOF
  file with a raised baseline it could end hundreds of m/z before the
  spectrum did, and the lines of its last peaks went untested: their rows
  kept a tier and a level they had not earned. The run now reads a line up to
  the m/z range the sample measured - the scan range of the stream it reads,
  a stitched sample's segments together, or else its file's range, which on
  a TOF is the whole mass axis - widened to any peak beyond it, and only a
  sample that records no range is read to its first and last listed peak.
  The run's record of what it read its lines with says which of the two
  (`mz_range`). Tiering rule set 19.

- **A batch Recalibrate keeps its batch busy until every file is re-fitted.**
  The batch went back to waiting on a rematch as soon as its first file
  was applied, so a second Recalibrate or a rematch could start on it
  while the first run still re-fitted the others. The batch now reads
  busy until the run ends; other batches that share a file are flagged as
  before.

- **Correcting a main peak's formula by hand hands the old formula's isotope
  peaks to the new one.** Formulas that differ in H, N or O often share
  their 13C and halogen isotope peaks. The correction unassigned the old
  formula's isotope peaks and then refused to claim them for the new
  formula, as peaks left unassigned by hand, so they stayed unassigned. The
  new formula now claims those it predicts, and the message names each once,
  as claimed. *Undo* puts them back as the old formula's isotope peaks, as
  the run had them.

- **A rematch skips a sample whose polarity has no MS1 scan in its file.**
  A raw file whose MS1 scans are all of one polarity, and whose
  fragmentation scans include the other, makes a sample of each polarity.
  Matching the other polarity's sample failed its batch with "No scans
  found matching the specified filters". It is now skipped with the reason,
  as a blank is, read from the scan census the file was converted with; a
  file converted without one is matched as before.

- **A deleted account's browser is signed out.** A browser still holding the
  session cookie of an account an administrator deleted got "User not found"
  errors on every request; it now gets the usual "signed out" answer and is
  taken to the sign-in page.

- **The isotope tile counts only the peaks the reading holds.** The inspector
  card's *Isotope peaks found* tile could read *2 of 2* on a row whose **Isotope
  pattern** listed only its M0. It counted any peak where an isotope was
  predicted, also another reading's. Those isotopes are now left out of the
  number found. The caption counts them apart: *1 on another reading's peak* or
  *1 on an unassigned peak*. The pattern lists each one with the reading that
  holds its peak. What a run records, the tiers and the levels are unchanged.

- **Undo of a hand assignment restores the row.** It used to make one more hand
  assignment, so the row kept its hand mark and a note of the formula just undone.
  Now a row of the run comes back as the run left it: formula, ion, tier, level,
  source and close alternatives. The isotope peaks the change claimed are the
  run's again. Where the replaced assignment was also made by hand, that one
  comes back with its own note. The row's provenance records the change and its
  undo under `undone` (#3776).

- **The file converter says when the backend refuses its service token.** A
  backend that is up but refuses the converter's connection, because the two
  were started with different `jwt_secret_key` values, was logged as a
  backend not ready yet. The converter now warns at the first refusal, also
  on a reconnect after a drop, and says to restart it so both read the same
  secret.

- **The ledger's search finds an m/z typed with few decimals in a sample's
  ledger.** A number searched within the run's own mass gate, about 2 ppm,
  so `181.07` missed the peak at 181.0707, 3.9 ppm away, while the batch's
  ledger found it. The window now widens by the rounding of what was typed,
  half a unit in its last digit, in both ledgers: an m/z typed with fewer
  decimals matches every peak it rounds to, and one typed to full precision
  is still held to the run's gate. The search box's tooltip says so.

- **A shared link no longer leaves an empty tab open once it has loaded.**
  While a link restores, the dashboard holds its tab still. If what a tab
  shows went away during that time, such as the match the user opened, the
  tab now falls back as it would at any other time, instead of staying open,
  disabled and empty (#3551).

- **The Level column no longer offers a sort and a filter that do nothing.** Where
  the column shows only the importing engine's levels, with no level of Mascope's own
  on any row, its header offers no sort or filter and says why. A level sort chosen
  earlier gives way to the default sort until a level of Mascope's returns.

- **The batch chart marks a reagent or artifact peak as such.** In the
  Assignments batch chart, a batch peak a role accounts for was drawn with the
  open circle of an unassigned peak. It now has a marker of its own, an open x,
  and the chart's help names it.

- **The batch ledger export carries the level the batch stated.** A sample with no
  run of its own now exports the level the batch stated of it, with its evidence
  and lift, where the columns were empty before. A new `level_source` column, right
  after `level_lift`, says whose level a row carries: `run` or `batch`. Every other
  column keeps its name and place.

- **The File Agent names a watched folder Windows cannot open.** Since the
  agent moved to watchdog 7, a watched folder the agent's account may not
  read, or one on a network share that is offline or slow to answer, stopped
  the agent at its start with a bare `queue.Empty` that named nothing. It now
  stops with "The watched folder could not be opened", the folder's path,
  and what to check: the account's permission to read it, and the share.
  This message now reaches the agent log, and the agent's window stays open
  on it.

- **The hosting guide's egress allow-list names GitHub's release download
  host.** `github.com` redirects the download of a release's manifest to
  `release-assets.githubusercontent.com`, which the list left out. At a site
  that allowed only the listed names, a wheel install's unattended update
  could not read the manifest and exited with an error every night. The
  list now names the host, says what fails without it, and points to
  GitHub's own list, since the host has moved before.

- **The calibration dialog shows and applies only the sample's own fit.**
  A preview fit still running for the sample the dialog was open on before,
  or for the preview sample picked before in a batch, is no longer shown as
  the new sample's fit when it finishes. **Apply** no longer sends a fit made
  for another sample, which the server stored as a poor fit and matched the
  sample on. A preview that fails to start now says so in the dialog instead
  of spinning.

- **A lens on a narrow assignment ledger keeps the tier and the level in
  view.** A channel or series lens adds a Channel or Step column, and on a
  ledger about 600 px wide it pushed the level chip, and then the tier,
  past the right edge. Under a lens each narrow step now comes 96 px
  sooner, in the same order. The note under a label that differs from its
  group shortens to "differs", with the rest on hover, and on the narrowest
  ledger the label is cut, its full text on hover. Without a lens nothing
  changes. (#3794)

- **The inspector card no longer keeps a measurement asked for before a reload.**
  An alternative score, a row's evidence or an identity's measurement that was
  still loading when the ledger reloaded answered as before, but was cached
  over the reload and shown until the next one. It is now dropped, and a newer
  request for the same row keeps its place and its loading state.

- **Edit sample no longer offers the type Acquisition.** Only Mascope sets
  that type, and the server refused it on every update, so picking it in
  **Sample type** could only end in an error. The create form is unchanged.

- **An open batch ledger reloads when a sample leaves its batch or a pin is
  released.** Deleting or moving a sample, deleting a sample file, and
  releasing a batch peak's manual curation now tell every open view of the
  batch to read again: the ledger, the batch assignments chart and the
  *Assign batch* status no longer keep the old counts, the removed batch
  peaks or the released reading until something else reloads them.

- **A TOF's isotope lines are read at its own peak width.** The absent-line rule used to
  look for a predicted line within the 15 ppm match window, though a TOF peak is 110 to
  500 ppm wide, and asked for lines the peak list could never have kept. On the bench's
  TOF nitrate sets it refuted most readings, nearly always on a 13C line that was in the
  file. A line is now looked for within half the file's peak width, asked only where its
  predicted height reaches the smallest peak the list keeps near it, and read as *not
  tested* beside a taller peak within one peak width. Only an absent line caps a row and
  puts it at level 5b; a row whose line could not be read reads 5a, the line named.

- **A bromine reading's 81Br line is looked for whenever the peak list could show it.**
  The 81Br line is nearly as tall as the main one, but on an Orbitrap it was asked only
  where the run's detection threshold said a line should show. A faint bromide adduct
  therefore had no line of its pattern checked. The line is now asked wherever the peak
  list could hold it, on every instrument.

- **Assign sample no longer waits on a run that is over.** A run that failed,
  was cancelled or was an abandoned import now tells every open view of its
  batch, as a completed run already did. Before, a run started by someone
  else, during upload or ended by a worker shutdown kept reading as running
  there, and held **Assign sample**, until the page was reloaded.

- **A cancelled batch Recalibrate no longer leaves its batch locked.** A batch
  **Recalibrate** that was cancelled, or that stopped on an unexpected error,
  kept its batch at `processing` until the next restart, so every later
  **Recalibrate** of it answered that the batch was locked. The batch now goes
  back to `recalibrate` if it waited on one, else to `rematch`; a status set
  on it while the run went on stays.

- **The target collection dialog offers only the workspaces you may edit.**
  A guest of an ordinary workspace was offered it as the scope of a new
  collection, and the dialog even started with it selected when it was the
  focused workspace: **Save** then failed with a permission error. The scope
  list now holds only workspaces where you are an editor or above, as it
  already did for an instrument's workspace.

- **The calibration dialog follows another sample picked while it is open.**
  The dialog is not modal, so another row's calibration badge, its
  **Recalibrate** entry, or a click on a row could change the sample under
  it. The title then named the new sample while the fit, its statistics and
  its points stayed the first sample's, and no fit of the new one started.
  The dialog now drops the fit shown and fits the new sample on its own
  instrument defaults, as it does on opening, with one fit per change. An
  **Apply** refused because the fit was made for another sample now says so
  in the dialog, and a new fit of the sample starts.

- **Paged match ratings list each rating once.** `GET /api/match_ratings`
  breaks ties in its sort by the rating's id, and orders by the id when no
  sort is given, so paging through ratings that share a value no longer
  repeats some and skips others. The total is counted before sorting.

- **A launch right after a run completes is no longer refused with nothing to
  follow.** A run reads `completed` and then folds into the batch peaks while
  it still holds the sample, so a launch at that moment got a 409 naming no
  run. That 409 keeps its code `assignment_in_flight` and now says
  `claim_held: true` with a message that the same request goes through once
  the other has finished. The SDK's `peak_assignments.assign` sends the launch
  again while it says so, and `AssignmentInFlightError` carries `claim_held`.
  **Assign sample** shows the new message (#3691).

- **Batch chart series read against their ground in both themes.** The
  Targets overview, the Assignments overview and the assignment time series
  coloured their lines from lists of which many colours fell below the 3:1
  contrast a chart line needs, such as pale yellow on white or deep purple
  on charcoal. Each theme's list now keeps only the colours that reach 3:1
  on that theme's grounds, and the assignment time series takes the dark
  theme's colours in dark mode. Most series take a different colour than
  before, and a chart with very many series repeats its colours sooner.

- **`mascope env sync --chown` keeps a remote path with a space whole.** The
  ownership fix run over ssh on the target split an env directory or a
  symlinked filestore whose path held a space, and could hand `chown -R` a
  piece of the path instead. Each path now reaches `chown` as one operand, and
  the owner check before it reads the env directory the same way.

- **A narrow ledger shows a row's level once at every width.** At a width
  between 900 and 901 px, which a dragged splitter can leave, a row showed
  its level twice: in the Level column and beside the tier chip.

- **The inspector's Assign sample waits while the sample's run is in
  flight.** On a sample with no run of its own, the card's **Assign
  sample** stayed enabled while the sample's first run was queued, running
  or importing, and a click opened the run configuration only for the
  server to refuse the run as busy. It now waits as the bar's button does,
  with the same reason on hover, and while a launch is on its way.

- **The Why box names the batch's decision and says what it did.** On a listed
  compound the batch found present, the reason read *batch known species* and
  its hover said the row held the tier its evidence earned. It now reads
  *the batch's decision*, and its hover says the decision put the row at
  *candidate* where its own evidence did not, or that the judging after it
  lowered the row.

- **A numpy number in a live update or an answer no longer loses it.**
  A numpy value other than a 64-bit float, such as a 32-bit float, an
  integer or a boolean, made the whole Socket.IO message vanish or the
  request fail with an error 500. It is now sent as a plain number, a
  missing one as `null`, and a warning in the server log names the event
  or the route that sent it.

- **The peak inspector no longer counts another reading of the same ion as a rival.**
  The **Alternatives** summary counted a *same ion* entry and could name it as the
  first rival, so a peak whose run found no close rival read "1 rival". It now counts
  and names the rivals as the run's rival set does: the *same ion* readings stay
  listed with their mark and their **Use**, after the rivals and before the radicals.

- **The peak inspector marks a capped row the batch's decision also names.** A
  candidate row that the batch's decision on a listed compound put there, and that a
  rule such as *radical neutral* also caps, now wears the cap mark on its tier chip as
  it does in the ledger, and its **Why** line names the rule after the decision. Its
  isotope peaks keep their mark once the M0's detail loads, instead of losing it.
  (#3762)

- **The inspector card no longer reads *M0 only* on an isotope peak whose
  M0 has no row.** An isotope peak assigned by hand on a run with no M0 of
  its formula, one whose M0 the run gave to another ion, and a source ion's
  isotope peak from a run that did not yet link it to its ion each read
  *M0 only* in the **Isotope peaks found** box and the **Isotope pattern**
  summary, as if the peak were a main peak with no isotope found. The box
  now names the peak's isotope and says its M0 has no row in the run, and
  such a source ion's isotope peak is no longer taken as the reference
  the other isotopes are measured against.

- **An isotope peak assigned by hand reads its isotope as a run's does.**
  On a labelled ion such as 15N-nitrate, a hand isotope peak was labelled
  `[13C][15N]` instead of `[13C]`, or `M0` instead of `[14N]`, in the
  assignment ledger, the inspector card and the time-series chart. Its label
  is now counted from the main peak's ion, or, with no main peak, from its
  formula through its ionization mechanism.

- **A throttled request now says when to retry.** A 429 from the server's
  rate limiters (sign-in, pairing, the second factor, a password change,
  file downloads) carries the `Retry-After` header the limiter sets; the
  error handler used to drop it. Error responses now keep every header the
  refusal set (#2430).

- **A rebuild of the batch ledger repairs what an older sample deletion
  left.** Before the fix for deleting a sample, a delete left the batch
  peaks that sample sat on counting it, and one it alone had stayed in the
  ledger with no members. A rebuild only recomputed the batch peaks its own
  folds touched, so it never put them right. A rebuild of the ledger,
  **Re-assign from scratch** or a pass that folds its samples first, now
  also counts again each batch peak whose count no longer matches its
  members, and removes one left with none.

- **No abundance error of -100 % where an ion's tallest isotope has no peak.**
  The peak inspector's on-demand measurements of a batch-ledger peak, of a
  formula-only alternative and of a batch identity read every isotope's
  height against the ion's most abundant isotope. Where that one had no peak
  in the sample, each isotope that had one read an abundance error of exactly
  -100 %, a number with nothing measured behind it. They now give no
  abundance error there, the card shows none, and **Use** on such an
  alternative commits none. The mass errors, the fit and the ranking are
  unchanged (#3801).

- **Ctrl+C on a db script says the script goes on in the container.**
  Ctrl+C, or a dropped SSH session, ends the host command only: the script
  keeps running in the backend container. The command now says so, asks the
  container whether the script still runs, names the `pgrep` line to check it
  and the backend log its output goes to, points to the script's section of
  the operator guide for how to stop it, and exits with status 130. The guide
  says the same once for every script.

- **The batch arrows no longer name the batch you just opened.** After a
  step onto the first or last batch, the arrow beside the batch name could
  keep its old tooltip, "Next batch" with the open batch's name. A disabled
  arrow now says why it is off: "This is the last batch in the table's
  order", "This is the first batch in the table's order", or, when the batch
  table's search hides the open batch, "The batch table's search hides this
  batch".

- **Use on an earlier winner brings back the engine's tier and level on the same formula.**
  A peak assigned its run's formula again by hand, and then given back that run's
  winner from its close alternatives, kept no engine tier or level, and the winner
  that held them left the list. They now come back with it.

- **A cancelled assignment returns its database connection.** A peak
  assignment stopped part way released its sample's claim but left its
  connection checked out of the pool until garbage collection. It now closes
  it as it releases the claim, and drops a connection whose unlock failed
  rather than pooling it with the lock still held.

- **A request for a web socket session a backend worker does not hold
  files one GlitchTip issue, not one per session.** The socket server's
  "Invalid session ..." line was an error that named the session, so each
  worker that met one opened an issue of its own. It is now a warning
  without the session's id, in the backend's log files and in one
  GlitchTip issue. The server's other web socket errors are reported as
  before.

- **The inspector card no longer says a run did not ask for an isotope it
  recorded as not found, once a person assigns its peak.** Such a peak,
  labelled by the isotope or by a mass offset such as M+2, read as *found,
  not asked*, and the isotope was listed a second time as *not found*. The
  **Isotope peaks found** box now keeps the run's count and names the peak
  apart (*1 not found · 1 assigned by hand*); the peak's hover says the run
  asked for the isotope and did not find it, and that a person assigned the
  peak; and **Isotope pattern** lists the isotope once, as that peak.

- **A viz view no longer flags the other polarity's run change on a formula
  read from a `+-` batch.** A polarity-switching batch that reads a negative
  formula is followed in the negative polarity only, so a change of engine
  run between the positive batches beside it is not flagged on that
  formula's series, periods, spectrum or normaliser. A formula whose
  mechanism names no charge is still followed in both. `key_polarity` in
  `mascope_viz.data.store` reads the charge a series key is read in.

- **The *same ion* mark follows a hand assignment.** The peak inspector marked a close
  alternative *same ion* by the run's winner, so after **Use** the **Alternatives** count
  could leave out real rivals of the new formula, or count the replaced assignment as a
  rival though it reads the same ion. The mark is now set as the peak is opened, by the ion
  the peak holds now, as the *radical, no rival* mark is.

- **Two batch Recalibrate requests on one batch no longer both run.** A
  batch **Recalibrate** read the batch's status, then set it to
  `processing` whatever it then held, so two requests that arrived close
  together could both pass the read and apply the batch's files at once;
  the first to end showed the batch as free while the other still ran. The
  claim is now one conditional write, and the request that loses it
  answers that the batch is locked, as one made while a run holds it does.
  A loser cancelled during its claim no longer frees the winner's batch.

- **The uid 1000 ownership warning names a fix that works on a path uid 1000
  already owns.** `mascope init`, `mascope prod up` and `mascope prod doctor`
  warn when the published images cannot read a secret or write to the
  filestore, the logs or the pre-migration dumps, and always named a
  `chown 1000`. For a path uid 1000 owns already, closed by its own
  permission bits, that changed nothing and the warning came back on every
  run. Such a path is now named as closed by its own bits, and the fix gives
  them back: `chmod u+r` on a secret, `chmod u+rwx` on a directory. A path
  another uid owns keeps its `chown`, and one warning names both kinds
  (`docs/maintaining.md`, "Health at a glance").

- **A narrow chart table and close span labels read again.** A table in a
  narrow panel of a PNG, SVG or PDF chart no longer draws its columns over
  one another: the columns share the panel's width, a text too long for its
  column is cut with an ellipsis, and a number is never cut. Span and rule
  labels that would print over one another on a time panel are set a line
  lower, the same in the HTML chart.

- **A shipped mechanism with an isotope takes a seed id of its own.** The id
  the seed creates a mechanism under kept an isotope's mass number without its
  brackets, so `[M+[2H]]2+` would have been seeded under the id of `[M+2H]2+`.
  A bracketed isotope now opens with `z` in the id. No shipped mechanism holds
  an isotope, so no seeded id changes. Two spellings of one ion, such as
  `[M+C+H2O]+` and `[M+CH2O]+`, still share an id, and a test keeps the
  catalogue to shipping one of them.

- **A file-converter event that names no user is dropped with one warning.**
  A converter progress, success, warning or error event without a user made
  the backend log an unexpected error with a traceback, and its notification
  was lost. It now logs one warning naming the event and the file, grouped
  per event in error tracking.

- **A narrow ledger under a lens keeps its row inside the edge.** Opening a channel
  lens on a neutral with long adduct ions pushed the row actions, and at about 560 px
  the verdict, past the ledger's right edge. From 698 px the Ion cell's text is now
  cut with an ellipsis, the full ion on hover, while the `×N` pill stays whole. A
  ledger with no lens is unchanged.

- **The note on a hand edit says what the edit changed.** Where a hand edit kept
  the formula and moved the peak to another isotope or adduct, the inspector's
  note named only the formula the peak still reads. It now names the isotope the
  peak was at ("in place of C9H14O5 at M+1", "at its main peak") and the adduct
  it was under ("as [M+Br]-"), so its hover says what Undo goes back to.

- **Assign sample is no longer offered to a viewer.** The button in the bar above the
  Assignments ledger, and the one in its empty state, are now disabled for a viewer of the
  workspace, with the reason, as the inspector card's already was. A viewer could open the run
  configuration before, and the launch then failed with a 403.

- **`mascope env` reaches a remote whose path holds a space.** The remote
  commands of `env create`, `env sync` and the env check now quote each path
  they send over ssh. A remote `MASCOPE_PATH`, or a filestore linked onto a
  volume, with a space in it no longer reads as a missing env, makes stray
  directories, or lists the wrong filestore.

- **A timeseries fill no longer lands on another peak's row after a new
  peak detection.** A fill of a file's peak store found its rows before it
  took the store's write lock, so a detection of the file's peaks that
  replaced the store in between left the fill writing the old store's row
  numbers into the new one. It now finds its rows under the lock: it either
  finishes before the detection replaces the store, or reads the new store
  and is refused where that store no longer holds its m/z. (#2289)

- **The TOF re-calibration's summary shows what its matching could not do.**
  `recalibrate_tof` counted a batch whose rematch raised or did not succeed
  as rematched, and never printed the acquisition samples whose match raised
  or the batches it could not give their modes' current collections. The
  summary now counts only the rematches that succeeded, and prints each of
  those failures under it when there is one; the ledger names them. Each
  batch it cannot give the current collections is also logged as a warning.

- **Undo after moving an isotope reading to its main peak.** A hand edit
  that kept the formula and moved the peak from an isotope to the main peak
  left the inspector card with no **Undo**, though its note promised one. The
  card now keeps the replaced reading among the close alternatives, marked
  with the isotope it was at, and the note's **Undo** puts it back (#3930).

- **The Thermo reader leaves out a centroid without a width, as OpenTFRaw
  does.** A stored centroid label can carry an infinite resolution beside a
  finite S:N. OpenTFRaw left it out of the per-scan and averaged centroids;
  the Thermo library backend kept it, in the averaged centroids with
  intensity 0. Both backends now keep a label only where its resolution
  and S:N are finite.

- **A pin made while a pass judges its sample keeps its own tier.** A pass of the
  batch stages judges a sample, then writes the tiers seconds later. A batch peak
  pinned with *Use* in between could take the tier judged for the reading the pin
  replaced, and its consensus was recomputed from it. The pass now writes a tier,
  like a level, only onto members that still read what it judged and that it still
  judges (#3742).

- **A thin Orbitrap file's envelope pool reads another file only once.**
  When a file of the batch was put in it twice, as a copy or as two
  overlapping windows, the pool of a thin file nearby could read both and
  count that file's lines twice. Now the nearer of the two takes its place
  among the six neighbours and the next file is read for the other
  (#3453).

- **The assignment bench's batch arm no longer waits out the set's budget on a
  pass the server never ends.** A pass of the batch stages still running 60
  minutes after its launch leaves the set's batch arm off the card as
  `stalled`, "the pass of its batch did not end", and the control stands.
  Nothing more is launched on that batch in the run;
  `bench.py run --pass-limit-min` sets the limit.

- **A calibration apply releases only the batches it took.** Two applies on
  files of one batch, started close together, could both count the batch
  as theirs, and the one that failed first showed it as free, or back at
  **Recalibrate**, while the other was still rewriting its files. An apply
  now holds only the batches its own **processing** write changed, and one
  cancelled just after that write still releases them.

- **A span's or a rule's label near a chart panel's right edge is drawn
  whole.** A label such as "run changes" set just before a panel's right
  edge was cut on the matplotlib renderer and ran past the plot on plotly.
  A label that would pass the edge now ends at its mark instead, on both
  renderers, and still takes a line of its own where it would meet
  another label.

- **A tooltip no longer stays on screen after its text goes away.** When a
  control's tooltip turned empty in the moment between the pointer reaching
  the control and the tooltip appearing, as a click on the control itself
  can do, the old text was drawn anyway and stayed until the next hover.
  Every tooltip in the app now cancels its pending show when its text empties.

- **A pasted compound with another InChIKey is created, not merged into a
  stored one of the same name.** Saving a target collection, or adding
  compounds through the API or the SDK, matched a compound to a stored one by
  CAS number or by name and formula alone. A row the collection dialog showed
  as *Create*, an isomer with its own InChIKey, was saved as the stored
  compound and its structure dropped. The InChIKey now decides when both
  carry one, so isomers under one generic name are kept apart. A compound
  whose CAS number belongs to a stored compound with another InChIKey is
  refused, naming both. A reused compound keeps its structure as it is, also
  when it has none: give it one with *Find structure* in *Edit compound*. The
  save's message counts the compounds created and those reused, and the
  compounds route says `created` or `reused` for each one sent
  (mascope#2606).

- **Two runs of Assign batch on the same batch name the same series for every
  peak.** A peak one unit above one assigned compound and one unit below
  another, both reading the same formula, could be put in either series:
  the tie went to the compounds' internal ids, which each run makes anew.
  Such a peak now always joins the series that steps up from the lighter
  compound, and the two sides' exact masses are compared as one number.

- **A batch claim keeps an isotope peak you assigned by hand.** When
  **Decide known species** or a water ladder claims a main peak as a source's
  ion, an isotope peak you assigned by hand under it is no longer rewritten as
  the ion's. It keeps its formula and tier, stands on its own, and the claim's
  message counts it. Withdrawing the claim links it under its main peak again.

- **A batch peak's card names the vote's runner-up where the consensus is not
  settled.** *Not settled between A and B* named as B the formula most
  samples read beside the consensus. Where a few bright samples read B and
  more dim ones read C, the batch's vote ranks B second and the card said C.
  It now names the formula the vote ranks second, by fit and intensity.

- **A batch peak's members table shows the formula the batch reads in each
  sample.** A sample whose reading a step of the batch rewrote, leaving its
  run as it was, showed only its run's formula, or none. The table now shows
  the batch's reading, with the run's under it, says which samples carry a
  formula pinned for the whole batch, and says *role not known* for an
  earlier run's sample whose role that run did not keep, rather than
  *unassigned*.

- **A file with MS1 scans of one polarity only no longer fails its import.**
  When such a file is bound to a mode of each polarity, the sample of the
  polarity with no MS1 scans is held back from calibration, matching and
  peak assignment, as a blank is. The file is calibrated and matched through
  its other sample and ends `done`, where the import used to stop on that
  sample and leave the other polarity unmatched, or calibrate the file
  through the sample with nothing to fit.

- **`mascope env sync` copies to and from a path with a space.** The
  filestore's rsync split such a path on the local side, and on rsync before
  3.2.4 the remote shell split it again. The database dump went by scp,
  which split it on an OpenSSH client older than 9.0. Both now go by rsync
  with `--protect-args`, so a sync to or from a remote host needs rsync on
  both machines, also with `--skip-filestore`.

- **The inspector card's Batch tile counts the samples on every row in a batch peak.**
  *Samples it is in* read a dash on most of a run's own rows, and on source ion and
  artifact rows, though their batch peak has the count. The sample detail now serves
  the batch peak's sample count and the samples folded into its ionization mode and
  instrument type, the same N as the batch ledger's **Samples**, and the tile reads
  *n of N* from them. In the API and the Python SDK the detail row's new fields are
  `batch_n_present` and `batch_n_samples`. (#3386, #3720)

- **The uid 1000 ownership fix converges in one run on a path another uid
  owns with closed owner bits.** `mascope init`, `mascope prod up` and
  `mascope prod doctor` named only a `chown` for a path another uid owns,
  so a directory at `555` or a secret at `0200` was handed to uid 1000 and
  still refused the write or the read, and the next run named the `chmod`.
  The one fix command now names both for such a path, the `chown` first,
  and the warning and the doctor's row say its own bits are closed too.

- **A TOF calibration no longer loses its calibrants to Min. match score.**
  The match score is built from a line's error on the acquisition axis, which
  the TOF search looks past by up to 500 ppm, so any floor above 0 dropped the
  very lines a drifted file's search found. A TOF fit now ignores the minimum
  match score. The calibration dialog shows a TOF sample neither **Min. match
  score** nor **Refine window**, which did nothing on a TOF, and shows the
  search window and the residual tolerance read-only instead.

- **The dashboard's panes fit the window at any height.** Each pane used to
  work its height out from the window, with a fixed allowance for the toolbar
  and headers above it, so in a short window the sample list ran on under the
  divider below it. The panes now fill the space they are given: the dataset,
  batch and sample lists, the peak list and the composition search, the Match
  tab's charts and the workspace list in the sidebar. Every chart resizes to
  its pane whenever the pane changes size.

- **Auto-processing tries a file again when the database refuses a
  connection.** A refusal at connect ("too many clients already", "the
  database system is starting up") was not counted as a passing fault, so
  the file was recorded failed at once. It is now tried again, three times
  over three and a half minutes, as a busy connection pool already was. A
  route that met such a refusal answered 500 and now answers 503, "Server is
  busy, please try again"; the File Agent asks again on any 5xx either way.

- **Recalibrating a batch also clears another batch it re-fitted every file
  of.** A batch waiting on a recalibration kept waiting after another
  batch's **Recalibrate** had fitted all of its files again, so a second
  **Recalibrate** re-fitted the same files for nothing. Such a batch is now
  flagged for a rematch instead, whether the recalibration finishes or ends
  with some files failed, when each of its samples is in the ionization
  mode its file was fitted in and neither that mode nor its calibration
  collection changed while the recalibration ran. A batch with a file the
  recalibration did not fit keeps waiting, as before.

- **The calibration trend's time axis spans the whole window you chose.**
  It ends at the time you asked for the trend, also where the files fill
  only part of the window; before, it spanned only the files and the marks.
  A collection change dated outside the window, which only a difference
  between the browser's and the server's clocks can produce, is listed with
  its number and time, marked "outside the window, not drawn".

- **TOF re-calibration judges an `ok` record by today's quality bar.**
  `recalibrate_tof` never lets a fit below the bar replace a record stored
  `ok`, but it took that status as the release that wrote it set it. After
  the bar tightened to 7 ppm and three ions for a mode-0 fit, a record
  stored `ok` on two ions, or at 8 ppm, still kept a refit that failed for
  the same reason, and the file kept the older fit. The old record is now
  judged by today's bar too, and only an issue it does not raise holds the
  fit back; a record whose fit statistics cannot be judged keeps the old
  rule. The dry run now weighs each file's whole stored record, as a run
  does, so the two no longer disagree on an extrapolated fit, and it counts
  the stored `ok` records today's bar fails, by the issue. A `kept` ledger
  event names the issues that held the fit back and the old record's own.

### Security

- **A socket sign-out that meets a Redis outage is tried again.** Evicting the
  sockets of an account that is disabled, deleted, signed out everywhere or
  held at the password screen, and signing out a logout's tabs, used to be
  dropped when Redis was out of reach, so those tabs went on receiving record
  data once Redis was back. The backend worker now keeps the sign-out and
  carries it out when Redis answers again
  ([#2960](https://github.com/ultra-trace-systems/mascope/issues/2960)).

- **The password-change scripts no longer report success over evictions they dropped.**
  When Redis stopped answering while `require_password_change` or
  `clear_password_change_requirement` ran, the evictions it missed were kept
  for a retry that the script's exit cancelled, with no word: the operator read
  that open sessions moved at once while the armed accounts' sockets kept
  their rooms. The scripts now try those evictions again for up to three retry
  intervals before they disconnect, and say with an error how many they had to
  drop.

- **A sign-out that Redis cuts off partway is finished.** A logout's sign-out
  cut off by a Redis restart, after a socket's session was cleared but before
  it left its rooms, used to leave that socket hearing record-sync events
  until it reconnected: the retry could no longer find it. The worker now
  keeps the socket itself and finishes its sign-out once Redis answers. An
  eviction cut off the same way now also drops the account's place in the
  rooms its sockets had already left (#3099).

- **A lost eviction is caught up on within the hour.** The hourly renewal of
  each open web socket now reads its account, and evicts the socket if the
  account is disabled, deleted, held at the password screen or has had its
  sessions ended. An eviction lost with a worker that stopped during a Redis
  outage used to last until the socket reconnected or its token expired. A
  logout lost that way still does, as the server keeps no mark of it
  (#3091).

- **A name typed as a formula opens as text in an export.** A sample, batch
  or collection name or an imported engine's claim that begins with `=`, `+`,
  `-` or `@` used to run as a formula when an exported file was opened in a
  spreadsheet program. The peak data, batch ledger and calibration trend CSVs
  now write such a cell behind one apostrophe, and the batch data spreadsheet
  stores it as text. The SDK's new `read_export_csv` reads a CSV export back
  with the apostrophe taken off
  ([#3148](https://github.com/ultra-trace-systems/mascope/issues/3148)).

- **`mascope prod doctor` flags secret files that group or others can
  access.** Compose mounts each file in `.runtime/secrets/` into the
  containers with its host mode, so a secret left at the umask can be read by
  every user on the server and every uid in those containers. That includes
  the app's database password. Since 1.15.0 the CLI creates new secrets 0600,
  but files created before that were left open. The doctor now lists each
  open file, and a secrets directory that group or others can write to. It
  exits `1` for them and prints the exact `chmod` that closes them. When a
  file the backend reads is owned by another uid than the one the backend
  runs as, the printed fix starts with a `chown` to that uid. A fleet rollout
  stops at the first server that has open secrets, and its Kuma monitor goes
  down until they are closed. See "Secret file modes" in
  `docs/maintaining.md`.

- **A signed-out socket no longer keeps its rooms when its sign-out was lost.**
  A logout's sign-out that a Redis restart cut off partway, and whose retry
  was then lost with its worker, left the tab's socket without a session but
  in its rooms, hearing record updates until it reconnected. Each worker now
  checks its web sockets once an hour: one with no session leaves every room
  it is still in, is told it was signed out, and leaves a warning in
  GlitchTip.

- **Error reports no longer send a secret or a client address that a
  variable holds inside it.** An exception reported to GlitchTip carries the
  variables of Mascope's own stack frames, and they were filtered by each
  variable's name alone. A dict, a JSON string or an object under a plain
  name went out whole: an unexpected error in the Turnstile check sent the
  site's Turnstile secret key, the visitor's token and their address, and
  one while starting or handing out an agent pairing sent the client's
  address, the agent's device code or the issued access token. The frames
  of the sign-in, second-factor, token, pairing and Turnstile code are now
  sent without variables. In every other Mascope frame a value under a key
  that reads as a credential, a client address or a request is filtered at
  any depth, in a dict, a list, a JSON string or an object's repr, and so
  are the password in a URL and every IP address. What was typed as the
  username at sign-in, occasionally a password, is filtered too, and the
  file converter's TRACE log of its file contexts no longer prints users'
  access tokens.

## [1.16.1] - 2026.11.19

Hotfix cut from `master`, so its fix is listed here rather than under
Unreleased.

### Fixed

- **A stitched sample's TIC is its stitched spectrum's.** A sample stitched
  from several scan ranges took the mean TIC over the scans of every range
  pooled, which divided each range's ion current by scans that record other
  m/z: on a five-range acquisition it read under a third of the spectrum's
  TIC, and the batch charts drew the reagent ion above the TIC trace. It is
  now each range's mean TIC per scan, for the share of that range's signal
  in the m/z it supplies to the stitched spectrum. New samples get it at
  once; the operator runs `db script run fix_sample_item_tic` again after
  the upgrade to rewrite the stored ones (`docs/maintaining.md`).

## [1.16.0] - 2026.11.04

### Added

- **Cloudflare Turnstile on the sign-in form, per site.** A site that sets
  `MASCOPE_TURNSTILE_SITE_KEY` and puts the widget's secret key in the new
  `turnstile_secret_key` compose secret gets Cloudflare's human check on the
  sign-in form. The backend has Cloudflare confirm the check before it looks
  at the password, and refuses the sign-in without it. The two-factor step,
  token-authenticated SDK and agent calls, pairing and uploads are not
  checked. Off by default; the CLI creates the secret file empty, readable by
  its owner only. It replaces the runbook's Managed Challenge on the login
  POST, which the web app could not solve (docs/maintaining.md, "Turning
  Turnstile on").

- **The deposit package is an RO-Crate.** `mascope export package` now also
  writes `ro-crate-metadata.json`, an RO-Crate 1.2 description of the
  package that data repositories and RO-Crate viewers read. It names the
  dataset's licence, its authors by ORCID iD, funding, related identifiers
  and PSI-MS terms, every file with its SHA-256, and the Mascope version that
  wrote the package. `manifest.json` is unchanged beside it.

- **Prepare a dataset for publication from the app.** Right-click a dataset
  and choose *Prepare for publication* to see what its deposit package will
  hold: the metadata record, the batches and samples, the raw files and their
  size, the target collections and ionization modes. The dialog flags what a
  repository such as Zenodo will ask for and the dataset lacks (a licence,
  authors, a description, any samples), and *Edit dataset* opens the dataset
  dialog to fill it in. *Build package* writes the archive in the background
  and the browser downloads it, the same archive `mascope export package`
  writes for the dataset. It takes the editor role in the dataset's workspace.

- **Writes for AI agents, behind an approval.** `mascope_ai` plans a write
  before it makes it: `plan_organize` (dataset and sample moves),
  `plan_collection`, `plan_associate` and `plan_match` describe the change,
  before and after, the role it needs and whether it can be undone, and
  write nothing. `apply` makes a plan's writes only with a confirm token
  from a person's approval of that plan, once, after checking that nothing
  it planned on has changed. Global collections and shared compound
  records are left alone unless asked for.

- **Which samples of a batch have MS2 is one request.** Each file's MS2
  groups (precursor, activation, energies, isolation widths, scans, time
  span, scan range) are listed in a new `ms2_group` table when its MS2 store
  is written. `GET /api/sample/batches/{id}/ms2/groups` (token access) gives
  the groups of every sample of a batch in one query, keyed as
  `ms2/scans?group=` takes them (`137.0960@hcd25.00`). The samples listing
  gives each sample's `ms2_group_count`, and a sample's record its
  `ms2_groups`. A sample's MS2 summary lists the same groups, read from the
  table (`source: "inventory"`) where its window holds each whole, and says
  why it lists none in `reason`: `none` for a raw Orbitrap file, and
  `unsupported` for any other, such as a TOF sample, whose summary used to
  fail with a server error. `backfill_ms2_store` lists the groups of stores
  written before this release, from the store alone: run it after updating.

- **An MCP server over `mascope_ai`, for coding agents.** `mascope-ai mcp`
  gives a coding agent such as Claude Code Mascope's data through the
  toolkit's tools: `find` and `describe`, the four loaders, the mass query and
  the match scoring, and `answer` for the provenance manifest. It runs with
  the user's own AI Agent token. A loader answers with a Frame's handle, and
  the rows are read in Python on the same machine from the server's session
  directory: the local-Python path for the heavy work. No tool result passes
  4 KB, and every name Mascope returns comes back as quoted data with its
  unprintable characters escaped. `mascope-ai setup` checks the install, the
  configuration and the token, `mascope-ai list` shows what there is, and
  `mascope-ai skill` prints the skill text for the agent. `chart` and
  `table` are not served yet.

- **An instrument is kept as a row of its own.** Deleting an instrument's
  last file no longer removes everything known about it. The new
  `instrument` table holds one row per instrument name, with its class,
  vendor and, for an Orbitrap, the model its files report; a file's
  registration fills it and moves its `last_seen_utc`. Every table that names
  an instrument (sample files, datasets, ionization modes, method bindings,
  instrument functions, paired devices, notifications, dataset tombstones)
  links the row through a new `instrument_id` beside its `instrument`
  column, and the upgrade makes a row for every name already in the
  database. The name columns stay, and every read still uses them.

- **An assignment run and a confidence curve say which ionization setup they
  were made under.** A run's stored config, as `GET
  /api/peak-assignments/sample/{id}/runs` returns it, now carries
  `ionization_setup`: the version of the sample's ionization mode it
  searched under (`ionization_mode_id` and `version`), or `null` for a
  sample with no mode. A refitted curve records in `ionization_setups` the
  versions its verified assignments were scored under. A run under a version
  its instrument's curve was not fit under still uses that curve, but the
  server log warns once per curve and version, and the run's calibration
  record says so (`setup_mismatch`). The upgrade records version 1 on
  existing in-app runs and, on existing curves, the versions of the
  verifications their fit could have drawn on.

- **An ionization mode carries its labelled reagent's isotopic purity.**
  `label_purity` on a mode (0.98 by default, the figure every run used
  until now) is what a run of its samples reads a labelled ion's envelope
  at - the 15N of a 15N nitrate in the reagent pre-pass, the reference
  lines, the untargeted search and the tiering - so a site whose reagent is
  99% can say so. It is set through `POST` and `PATCH
  /api/ionization/modes`, also on a mode Mascope ships, and changing it
  makes the mode's next version. The target library's own isotopes are
  still computed at the default.

- **`mascope_tools` derives what a sample is scored at, and scores candidates
  in bulk.** `mascope_tools.composition.pattern_scoring_for_sample` builds the
  `PatternScoring` a sample is judged at from what Stage A measured of it, its
  instrument class and its match parameters, in the order the assignment
  engine applies them: the fitted width or the class's, the fitted offset or
  the reagent lines', the match window, the envelope floor and the file's
  resolving power. The engine now calls it, so an outside engine reading a
  sample through the SDK computes the same object with the same function.
  `SampleMassAccuracy` and `ReagentOffset`, its input, move into
  `mascope_tools.composition.mass_accuracy` with the stand-in offset rule.
  `score_candidates(candidates, peaks, scoring)` scores any number of
  candidate ions against a peak list as the composition finder ranks them,
  each distinct envelope predicted once and every line matched and scored on
  arrays, and returns each candidate's fit score, matched lines and per-line
  errors.

- **The SDK runs peak assignment on a sample and records verdicts.**
  `mascope.peak_assignments.assign(sample_id)` launches a run, waits for it
  and returns its ledger; with `wait=False` it returns the run's id, and
  `wait_for_run` waits for it later. A sample with a run already going raises
  `AssignmentInFlightError` naming that run, and one that cannot be assigned
  raises `SampleIneligibleError` with the reason, without waiting. A run that
  fails or is cancelled raises `AssignmentRunError`; a wait that runs out
  raises `AssignmentTimeoutError` with the run's id. `verify` records a
  verdict on one assignment and `list_verifications` lists them;
  `fit_aggregate` scores any formula and ionization mechanism against a
  sample. `assign` and `verify` are sent once, never again on a lost answer,
  so a verdict cannot be counted twice in the confidence calibration. Every
  SDK error now keeps the server's answer (`body`, `detail` and `code`), and
  a 409 raises `ConflictError`. The sample assign route names its refusals
  with a code, `assignment_in_flight` or `sample_ineligible`. The SDK is
  version 2026.10.28.1.

- **The verification verdicts of a whole batch or dataset, in one read.**
  `GET /api/peak-assignments/batch/{sample_batch_id}/verifications` and
  `GET /api/peak-assignments/dataset/{dataset_id}/verifications` answer the
  current verdicts over every sample, one row per judged peak, with the
  sample's filename and acquisition time, the peak's m/z, the evidence level
  and the score snapshot. A batch-level verdict that reaches a sample with
  none of its own on that formula is listed as `borrowed`, as the assignment
  ledger shows it. Filters: `verdict`, `evidence_level`, `since` and
  `include_superseded`. The SDK reads them as
  `peak_assignments.verifications_for_batch` and `verifications_for_dataset`,
  and the batch data spreadsheet carries the same table as its new
  *Verifications* sheet, before *Provenance*.

- **The width an assignment run scored at, on the run.** The runs listing,
  and the SDK's `list_runs`, give each run's `sigma_ppm` and `mu_ppm`, the
  mass-error width and centre it judged a mass error against, with where
  each came from (`sigma_source`, `mu_source`). An imported run gives what
  its engine disclosed in the import's new optional `scoring_width` field.

- **A sample's line width, with or without a run.** `GET /api/samples/{id}`,
  and the SDK's `samples.get`, answer `line_width`: the class the engine
  reads the file as (`orbi` or `tof`), and the resolving power and the line's
  full width at half maximum at m/z 200, from the instrument functions
  detection fitted to the file.

- **A 409 from a sample's run import says when it applied nothing.** The
  import route and its delete answer a request that met another one still
  running on the sample with the code `assignment_claim_held` in `detail`:
  the same request goes through once the other finishes, unlike a 409 over
  the run's state.

- **The SDK publishes an external engine's assignment run.**
  `mascope.peak_assignments.import_run(sample_id, df, engine=...,
  engine_version=..., tier_bands=..., calibration=...)` sends a DataFrame, one
  row per peak, to the per-sample import route and returns the new run's id.
  It checks the frame before anything is sent and raises
  `ImportValidationError` naming the column and the rows: a missing required
  column, a value outside a vocabulary, a peak twice, an owner that is not a
  row, a NaN in `sample_peak_mz` or `sample_peak_intensity`, or a stated tier
  the row's fit cannot reach. A NaN elsewhere goes as null, and an `adduct`
  column fills in the mechanism id by exact notation. The rows go in as many
  requests as the route's caps call for; the first and the last are sent
  once, and any that another request on the sample holds up is sent again
  once it finishes. A frame read with `get()` imports as it is, its
  tier sent as the engine's. A refused import deletes its run, and so does a
  chunk between that goes unanswered; `abandon_import` deletes a run a lost
  answer left `importing`, and a frame well short of the sample's latest run
  is warned about. The new tutorial notebook `11_assignment_round_trip.ipynb`
  takes a sample's peaks out, publishes a small engine's run, and compares it
  with Mascope's own. The SDK is version 2026.10.29.

- **A batch's peak lists in one request, and a snapshot of them.**
  `GET /api/batch-peaks/batch/{sample_batch_id}/peaks` answers every peak of
  every sample of a batch as one Parquet table, each sample read as the
  per-sample peaks route reads it. It is open to the guest role and to API
  tokens. The SDK's `load_peaks` reads each batch this way: on the demo
  batches one request instead of 80 or 81, in about half the time. It reads
  a server older than the route one sample at a time, as before. The new
  `batch_peaks.peak_lists` is the read itself, and can keep the satellite
  peaks the per-sample read leaves out, flagged in `is_satellite`. With a
  sample filter, `load_peaks` names the chosen samples in the request, and
  the server reads only those. A batch of more than a hundred samples is
  read a hundred at a time, two requests at once, so no request takes the
  server long enough to pass the read timeout; a read that does time out is
  not sent again.
  `load_peaks(..., save_path=...)` writes the frame and its `attrs` as a
  Parquet file that `pd.read_parquet` reads back without a server.

- **`mascope prod config` shows which settings a deployment overrides.**
  It lists every config setting whose value differs from the model's
  default or from what the layers below it give, with the layer that set it: the release's `base.mascope.toml`,
  `prod.mascope.toml`, or the env's own toml. It reads the layers inside the
  backend container, so it shows the image's files, and warns when the host's
  copies differ. A key the config does not know is flagged, credentials are
  never printed, and `--all` prints the whole effective config.
  `mascope dev config` does the same for a development env.

- **The security report tells a throttled control from one not assessed for
  another reason.** A control that skipped because a rate limit answered its
  probe first is marked `throttled` under *Not assessed*, the summary counts
  them, and the report and the console open with a notice that the run was
  throttled. `AUTHN-05`, which follows the controls that spend the login
  budget on purpose, now waits out that window once instead of skipping.

- **The security assessment runs when a release reaches the assessed
  deployment, not only on its weekly clock.** `run-assessment.sh
  --on-deploy` (`tooling/monitoring/`), run every few minutes from cron on
  the monitoring box, reads the release the deployment reports and assesses
  each new one once, with the same records and retention as the periodic
  run. Runs never overlap: a deploy run is deferred while another run is
  going and for ten minutes after one ends (`MIN_INTERVAL`), and the
  periodic run waits its turn, its heartbeat unchanged. Each summary ends in
  `trigger=schedule` or `trigger=deploy` and counts the controls a rate limit
  throttled (`throttled=N`).

- **A wheel install records the release it runs.** A runtime home without a
  source checkout records the release in `.runtime/deployed-release.json`
  once an update, an unattended `--auto` run or a `prod up --detach`
  brings the stack up healthy. A checkout install still goes by its
  checked-out tag.

- **The security report names the listener it measured.** `pentest-report.json`
  records the target's port and whether it is the host's loopback listener,
  `:8443`, which the origin vantage uses once authenticated origin pulls are
  on. Against that listener the report, the console and the scheduled
  runner's summary (`listener=loopback:8443 origin_pull=not_assessed`) say
  that the origin-pull certificate refusal was not assessed, so an archived
  run is no longer read as having verified it.

- **`mascope-ai` on PyPI.** The AI layer's toolkit and its MCP server are
  published with the SDK, so a coding agent needs no checkout of Mascope:
  `pip install mascope-ai`, `mascope-ai setup`, then
  `claude mcp add mascope -- mascope-ai mcp`. The first release is
  `2026.10.30`, and it needs `mascope-sdk` 2026.10.29 or later.

- **The Reference lists dialog shows a reference's note, with its link.** A
  publication a list cites now shows its note under the citation, and a web
  address in the note opens in a new tab. Two shipped monoterpene lists cite
  a thesis by ISBN alone; their note links where it is open access, which the
  dialog left out before.

- **A sample batch moves into another dataset.**
  `POST /api/sample/batches/{id}/move` takes the destination `dataset_id` and
  moves the batch whole: it keeps its ID, its samples, their matches and its
  target collections. It needs the editor role on the batch and on the
  destination dataset, and the global admin role for a locked batch or a
  batch leaving a locked dataset; a locked destination takes none.
  ACQUISITION batches and datasets are refused, as is a collection of the
  batch scoped to a workspace other than the destination's. The route
  answers an SDK token, and `mascope.batches.move(batch_id, dataset_id)`
  calls it.
  The AI toolkit's `plan_organize` plans a batch's move too,
  `Move(batch, dataset)`, into a dataset of the client's workspace.

- **The monitoring host reports a merged security fix that a deployment does
  not run yet.** `tooling/monitoring/security-fix-distance.py` runs hourly
  beside the assessment runner. It reads the security fixes from the
  `changelog.d/*.security.md` fragments they merge with, and each production
  deployment's release from its `/api/version/public` route. It names every
  deployment whose release lacks a fix, and every one whose release it cannot
  read, and is silent when the fleet runs every fix. Its heartbeat fails
  while anything is behind, and a check that stops running stops pinging,
  which pages too. A security fix now files its changelog entry under
  `security`, never `fixed`, so the check sees it.

- **`mascope_ai` computes the time series a stage load left out.** A stage
  of `load_peaks_by_stage` leaves out every peak whose time series the
  server has not computed, and says so. The new `compute_timeseries(sample,
  mz_range=None, max_peaks=)`, also an MCP tool, has the server compute
  them, so the stage loaded again is whole. Each peak is one request, so it
  counts first and refuses, before computing any, a call over `max_peaks`
  (500 by default, and at most the ceiling `Toolkit(max_peaks=)` sets).
  Filling this cache is treated as a read: no object changes.

- **Every security control says whether it is safe against production.** Each
  control's marker carries `mutating=True` or `mutating=False`, with no default:
  a control without it fails the run at collection. A control is non-mutating
  only if it signs in to no account, spends no budget, writes nothing, and
  stays harmless on the day the control it checks is broken; 16 of the 53 are.
  `pytest --non-mutating` runs only those and signs in nowhere, reading the
  build from `GET /api/version/public`. Every report says which selection ran,
  and every request the suite sends carries the user agent
  `mascope-security-assessment/1`, so an assessment is identifiable in the
  target's logs and error tracking.

- **The scheduled assessment can watch production.**
  `run-assessment.sh --production` runs the suite's non-mutating subset from
  the monitoring box against every deployment in `PRODUCTION_TARGETS`, through the CDN with the
  operator header and TLS verified, and with no account. Each deployment's
  report has the format and the 400-day retention of a staging run's, as
  `<ts>-prod-<NAME>.*`, and its own heartbeat, `PRODUCTION_HC_URL`. One
  failing deployment fails the run and the rest are still assessed. A
  deployment behind the current release is recorded, not failed. Each
  deployment must run v1.14.0 or later, which serves the anonymous version
  route the subset reads its build from.
  `tooling/monitoring/README.md`, section 10, names the controls that may run
  where.

- **A script fills the model of instruments registered before it was read.**
  An instrument whose files were all registered before the `instrument`
  table existed has no model, and the instrument list, the batch export and
  a deposit package show none for it. `mascope prod db script run
  backfill_instrument_model` gives each such Orbitrap instrument the model
  its newest file names, from the file's props or, where no props name one,
  the kept raw file's header, with the model's PSI-MS term beside it. It
  never overwrites a model already recorded, so running it again changes
  nothing; `DRY_RUN=1` shows what it would fill.

- **A dataset package tells the versions of an ionization mode apart.**
  Each entry under `ionization_modes` in the package's manifest now carries
  its `version`, the version it replaced (`supersedes_id`) and the labelled
  reagent's purity it ran at (`label_purity`). The package's README and the
  **Prepare for publication** dialog name an edited mode with its version, so
  samples on two versions of one mode no longer show two identical entries.

- **Orbitrap peak stores written before the local floor can be flagged by it
  in place.** The maintenance script `reflag_orbitrap_weak_peaks` reads each
  raw Orbitrap file's peak store and flags weak the peaks under the floor of
  a dense stretch of their own spectrum, as a detection does now, with no raw
  file read and no new detection. It writes only the stores whose flag
  changes, reads a stitched store's overlaps again, removes the matches of
  the changed files' samples and sets their batches to rematch. It leaves
  each file's calibration as it was fit. Run it with `DRY_RUN=1`
  first: it lists how many peaks each file would turn weak and writes
  nothing. `docs/maintaining.md` has the details.

- **Cut and paste a batch into another dataset.** The batch menu in the sample
  browser has **Cut batch** beside **Copy batch**; **Paste batch** in another
  dataset then moves it whole, with its samples, matches and collections,
  instead of copying it. Paste is offered only in datasets you may edit that
  are neither locked nor acquisition datasets, and a refused move says why.

- **MS2 readings flag harmonic ghosts and side lobes.** Two kinds of MS2
  centroid are no ions and read as sub-formulas of almost anything: an
  Orbitrap harmonic ghost of a strong line, near m/z / 4 or m/z / 9 of it, and
  a side lobe a few line widths beside a much brighter line.
  `mascope_tools.composition.ms2` flags both, per peak, with `flag_harmonics`
  and `flag_satellites`, and never deletes one. `read_window` reads one
  isolation window's spectra and makes each flagged peak one row with no
  formula, its `role` `harmonic` or `satellite`: in no fragment and no ladder
  step, and kept out of the TIC and the peak count by `spectrum_counts`, which
  counts it apart. Every reading row now carries its `role`. `keep=True` reads
  every peak, for debugging. The rules are peaky's, ported with its known
  answers as tests; `libraries/tools/docs/ms2.md` documents them.

- **The MCP server plans and applies writes.** `mascope-ai mcp` serves
  `plan_organize`, `plan_collection`, `plan_associate` and `plan_match`,
  which write nothing and answer with the plan, and `apply`, which writes a
  plan of that server once. Calling `apply` is the user's approval: Claude
  Code's permission prompt shows the plans waiting for it, and the server
  mints the confirm token only when the call runs, so the model never holds
  one. Never allow `apply` always. A repeated call returns the same receipt;
  an expired, consumed, drifted or part-way plan comes back as an error
  result that says why.

- **`mascope prod units install` puts the systemd units in place.** A wheel
  install now gets the same boot, update, disk-check and retention units a
  checkout gets from `tooling/ubuntu.sh`, which now calls the command itself.
  `--dry-run` prints every file and command first, and `mascope prod units
  remove` takes the units out again. On a wheel install, the update unit
  completes the hand-over `--auto` asks for with exit 40: it installs the
  newer CLI, then runs the update again as a new process. The scripts the
  units run are copied to `/usr/local/lib/mascope`, so going back to an older
  CLI leaves the update and the disk check working.

- **An MS2 group's isolation window, and its located precursor.**
  `GET /api/samples/{id}/ms2/window` lists, for each MS2 group of a sample,
  the sample's MS1 centroids within half the isolation width plus 5 mDa of
  the group's parent key. Each comes with its offset from the key, intensity,
  share of the window, resolution, S/N and `is_parent`, the one that is the
  precursor. `width` draws every window at one width; a group whose scans
  store none lists its target alone and says so. A sample with no MS1 scans
  answers empty windows with the reason `no_ms1_scans`.

  Beside the window, each group carries its precursor as its MS2 spectra
  locate it, by peaky's rule: once per parent peak, the peak nearest the key
  among those holding at least 10 % of the strongest within max(10 ppm,
  5 mDa), in the lowest-energy spectrum that holds one, then followed within
  max(5 ppm, 0.5 mDa) across the energies, null where it is spent. A key
  typed with two decimals still finds the precursor and not a satellite
  nearer to it. The MS2 store records it when it is written, and the group
  inventory lists it, so `GET /api/sample/batches/{id}/ms2/groups` serves it
  too (`located_precursor_mz`, `located_precursor_intensity`,
  `located_precursor_activation`, `precursor_mz`, `precursor_intensity`).

  The MS2 store's version moves to 3. **After updating, run the MS2 store
  backfill again** (`backfill_ms2_store`, count first, then
  `MS2_STORE_MODE=run`): until a file's store is written again, its MS2
  routes read its raw file and its groups list no precursor.

- **A weekly guard checks that the security controls can fail.**
  `tooling/monitoring/run-weakened-guard.sh` brings up a throwaway demo stack
  on the monitoring host and weakens it by configuration, one edit at a time:
  a security header stripped, the nginx version banner on, a wildcard CORS
  header added. Each control the edit should trip must report a finding. The
  guard measures every edit on the target before it judges a control, and
  says inconclusive (exit 2) when one did not take, never that a control
  passed or missed. It covers 8 controls, and lists every other control with
  the reason it has no weakening. The selftests also sort every control by
  whether it passes on silence, and hold each silence control to a positive
  control or an allowlist with a reason, so a new control is sorted or the
  build fails.

### Changed

- **Editing an ionization mode makes its next version.** A change to its
  polarity, its mechanisms or either collection no longer rewrites the mode
  in place: it adds version 2, 3 and so on, and the samples already processed
  keep the version they were processed under, so their results still say
  which adduct panel and collections produced them. The rematch or
  re-calibration the edit flags their batches for moves them onto the new
  version, as does an assignment run or reprocessing their file; until then
  they read as before. A rename, a new filename token or a new instrument
  scope changes no result and is still made in place. The ionization
  settings show a mode's version once it has been edited, method bindings
  follow the new version, and the batch ledger keeps one set of anchors per
  mode across its versions. `GET /api/ionization/modes` lists the current
  versions, each with the ids of its earlier ones in `superseded_ids`; an
  earlier version is still read by its id, and cannot be edited or deleted
  on its own, and a sample cannot be bound to it by hand: creating or editing
  one names the current version. A mechanism or a target collection an edit
  took off a mode can be deleted, and such a collection moved into a
  workspace, once no sample is left on a version that uses it; until then,
  the refusal names that version.

- **The batch export takes the instrument model from the instrument.** The
  Samples sheet's *Instrument model* columns, and a deposit package's model
  terms, now read the model recorded on the sample's instrument, so a sample
  whose raw file is no longer kept still gets its PSI-MS model term. An
  instrument with no model recorded yet falls back to the raw file's header,
  as before. Registering a file also fills the instrument's `cv_term` with
  its model's PSI-MS accession, empty for a model the vocabulary has no term
  for.

- **Orbitrap peak lists leave out the side lobes the instrument marked.** An
  Orbitrap marks each centroid it reads as a weak side lobe of a brighter
  peak (Exception). Peak detection of a raw Orbitrap file now counts, for
  every peak, how many of the per-scan centroids under it carry the mark, and
  flags a peak where more than half do as a satellite, which a peak list
  leaves out as before. A marked peak that sits on a 13C, 2H, 15N, 17O, 18O,
  34S, 37Cl or 81Br line of an unmarked peak is kept, as the instrument also
  marks real isotope lines where it expects a lobe. On the published demo
  raws about 1.5 % of the peaks above the noise leave the list, nearly all of
  them lobes the earlier satellite test missed. The summed spectrum and its
  centroids are unchanged. Files are re-read this way when their peaks are
  detected again.

- **`base.mascope.toml` writes every feature setting out as its default.**
  Each feature setting of `[meta]` and `[backend]` is now a live line holding
  the model's default, with a short comment naming its section in
  `docs/maintaining.md`, where the explanations moved. The settings that are
  unset by default (`mfa_required_min_role`, `reference_licenses`,
  `deployment_id`, `[frontend] acquisition_filter` and the File Agent's file
  name prefix and suffix) appear only in a marked examples block at the end of
  the file. No effective value changes, and a `tus_max_upload_gb` still under
  `[backend]` in an env's toml keeps winning over the base default.

- **A TOF peak below a signal-to-noise of 3 is now weak, as on Orbitrap.**
  On a mostly empty TOF spectrum, typically an ambient-mode file with no
  reagent ion, detection kept a peak of one or two stray ions at most unit
  masses, and nothing flagged a TOF peak weak. Over such a baseline a
  peak's signal-to-noise is about the ions it holds, so the Orbitrap's
  cutoff now leaves these peaks out of the peak list, the spectrum's peak
  marks, m/z calibration and assignment; they stay in the file's peak
  store. Spectra whose baseline holds many counts, as most reagent-ion ones
  do, keep nearly all their peaks; a sparse one loses most of its small
  peaks too. A file keeps its old flags until its peaks are detected again.

- **`load_peaks` reads no matches unless asked, from a server with the batch read.**
  Its `matches` now defaults to off where each batch comes in one request,
  and to on where an older server is read sample by sample, as before. Pass
  `matches=True` for the match columns from either. The frame of the batch
  read also carries `is_satellite`, False throughout. The SDK now requires
  `pyarrow` and pandas 2.1 or newer.

- **The axis fingerprint says what `fft_step_not_power_of_two` means.** The
  schema's `flags` description and the calibration how-it-works page now say
  that on such a mode, as on an Exploris MX, every absolute level is off the
  file's stored m/z correction by one constant of a few ppm, while the steps
  between bands hold. Documents are unchanged.

- **A wheel install deploys the release its CLI was cut with.** Each CLI
  version now names its Mascope release, and the release manifest names the
  CLI cut with it (`cli_version`). Without a source checkout, `mascope prod up`
  and `mascope prod update` deploy that release and refuse any other,
  `latest` included, naming the CLI to install for it
  (`uv tool install mascope-cli==<calver>`). Before, an unpinned wheel install
  followed `latest` on the compose file of whatever CLI wrote its home. The
  first `prod up` after a CLI upgrade writes the new release's config layers
  and compose files over the home's, keeping a copy under
  `.runtime/replaced/`; the env overlay and the secrets are never touched.
  `prod update --auto` exits with code 40 when an update is due that only a
  newer CLI can apply, and names it in `.runtime/update/cli-to-install`. A
  checkout install is unchanged.

- **The SDK sends a write once.** A timeout, a lost connection or a 502 to 504
  on a create, a save, a copy, a move, a delete or a batch run import now
  raises after one try instead of sending it again, since the server may
  already have acted: `matching.resave_batch` no longer rebuilds a batch's
  matches twice, and `collections.create` no longer makes a second collection.
  Reads, the matching previews and the updates that set fields to given
  values are still retried.

- **A deposit package leaves out the reviewers' notes and ids on its verdicts.**
  The Verifications sheet of each batch spreadsheet in the package has no
  `note` and no `verified_by` column: a note is written for colleagues, and a
  user id means nothing off its server. The verdicts and their evidence levels
  stay, and *Download > Batch data* still writes both columns.

- **The security-fix distance check counts dependency security updates.**
  A commit whose subject ends in `[security]`, as Renovate's vulnerability
  updates do, now counts as a security fix when it changes the version of a
  package a deployment runs: one the root project or its `docs` group
  reaches in `uv.lock`, or a production package of the frontend's
  `package-lock.json`. A bump of
  development tooling alone counts as none. The rule is in
  `tooling/monitoring/README.md`, section 11.

- **The demo dataset is now bundle v1.4.3**
  ([10.5281/zenodo.23939336](https://doi.org/10.5281/zenodo.23939336)),
  the raw files and reference data of 1.4.2 rebuilt with this release's peak
  detection: the instrument's side-lobe flag and the Orbitrap local floor.
  97 of its 165 files move. 237 golden peaks leave, 233 of them on peaks now
  flagged satellite and one on the peak the local floor flags weak; 87
  isotope lines match another peak and 171 new ones score, for 43,004 golden
  peaks against 43,070. 58 probable-match ions whose monoisotopic peak is now
  a satellite are gone, for 17,395 against 17,453. The MS2 spectra are
  identical. 1.4.2 stays registered so a pinned run still resolves.

- **`batches.update` in the SDK renames a batch without its collections.**
  `target_collection_ids` is optional: left out, it is not sent and the batch
  keeps its target collections, so `batches.update(batch_id, name=...)`
  only renames it. A list still replaces them. An older server still
  requires the list.

### Removed

- **`[backend.redis] image` is gone from `base.mascope.toml`.** Nothing read
  it: the compose files pin the Redis image themselves. `dev config` and
  `prod config` no longer list it as an unknown key on every deployment.

### Performance

- **The assignment engine scores its candidates in bulk.** Stage A's fit over
  every matched ion, the seeded re-score of the batch search and the
  inspector, and the composition finder's ranking of each peak's readings now
  score all their envelopes in one pass instead of one call per ion. The
  scores are the ones the one-at-a-time path gave, to the rounding of a sum.

- **Sample lists no longer carry each TOF fit's calibration points.** A
  batch's sample list, which is not paginated, put every calibrant line of
  every TOF sample's fit in its rows. It now leaves `quality.points` out of
  each sample's `mz_calibration`, about 0.9 KB of a TOF row's 1.6 KB; the
  badge's counts, errors and span stay. `GET /api/calibration/mz_calibration`
  still answers the whole record, which the calibration dialog reads.

- **The composition search scores its candidates in one pass.** With peak
  assignment on, the fit score of every candidate an m/z search finds is
  computed in one call instead of one per candidate, as the assignment engine
  already does; the scores are unchanged. The targeted match under
  `MASCOPE_MATCH_SCORE_VERSION=2` scores its ions the same way.

### Fixed

- **An Orbitrap file averaged over many microscans no longer keeps the floor
  around its reagent ion as peaks.** Around a dominant ion, such a spectrum
  holds a floor of maxima, a centroid every few ppm over several Da, which
  the instrument reads far above its own noise; a file could keep tens of
  thousands of them. An Orbitrap peak is now also measured against the peaks
  of its own spectrum within 3000 ppm: where they are dense (300 or more), a
  peak under five times their median height is flagged weak. Files already
  processed keep their peak lists until they are processed again.

- **A few bright ions no longer calibrate a peak assignment run on themselves.**
  A run measures a sample's mass offset and width from the lines of your
  target library that it matched, and it counted lines alone. One ion's lines
  all share that ion's own mass error, so a sample whose library matched a
  few bright ions with many lines each was scored at their error and at how
  well their lines agree, and so was the untargeted search. The offset and
  width are now measured only from lines of at least eight different ions.
  Below that, the sample is scored as one whose library matched too few
  lines: at the instrument class's width, centred on the reagent ions where
  they show an offset.

- **Signing out in one tab now shows the sign-in screen in the browser's other
  tabs.** Signing out ends the session of every tab of the browser, but the
  other tabs were not told. Once the browser signed in again elsewhere, such a
  tab kept showing data with no live updates until it was reloaded. The
  server now tells each tab it signs out, and the tab opens a new connection
  and checks its session: it shows the sign-in screen, or picks its live
  updates back up when the browser has signed in again.

- **A scheduled security report records whether its build lags the current
  release.** The assessment runner looks the release up before the suite runs
  and passes it to both vantages, so a report no longer says the lag is
  `unknown` while the runner's summary knows it.

- **The reference lists leave out spectral libraries.** `GET
  /api/reference/sources`, the **Reference lists** settings page and the SDK's
  `mascope.reference.sources()` listed an MS/MS library loaded with
  `mascope reference` beside the compound lists, counting its spectra as
  compounds, and its compounds read as an empty list. They now list compound
  sources only, and the compounds of a spectral library answer 404.

- **Exports named with `#` or `%` download again.** A batch spreadsheet, peak
  data, a batch ledger or a deposit package whose name came from a batch,
  sample or dataset name holding `#` or `%` was built but answered "not found"
  when the browser fetched it. The app now encodes the file name in the
  download link.

- **`mascope demo snapshot --update` no longer drops a bundle's ion goldens
  without a word.** A refresh whose ion export came back empty, while its
  peaks exported as before, wrote a manifest without the per-ion goldens the
  bundle had. It now refuses before writing anything, as it already does for
  the MS2 goldens.

- **A TOF peak of a few ions over a half-filled baseline no longer reads as
  a strong peak.** The one-ion floor on a TOF peak's noise applied only
  where its baseline was mostly empty. Where the baseline was about half
  filled with stray ions, its spread was a small fraction of one ion, and
  a peak of three or four ions scored from about 15 to over 200: past TOF
  m/z calibration's gate of 10 and the weak cutoff of 3. One ion's height,
  measured over the spectrum's empty stretches, now floors every peak's
  noise, so such a peak scores about the ions it holds and is weak. A
  spectrum with no empty stretch keeps its values. A file's stored peaks
  keep the old values until its peaks are detected again.

- **Downloads no longer pile up on the server until it restarts.** A
  download the app writes - a spreadsheet, a CSV, the raw-file bundle, a
  deposit package - is now kept for 24 hours, and each new export removes
  the older ones. The raw-file bundle and the deposit package copy a
  dataset's raw files, so on a long-running server they could fill the disk
  (#2726).

- **`mascope export package` warns of every gap Prepare for publication
  flags.** It warned of a missing licence or authors only, so a dataset
  with no description, or no samples, passed it silently. The build now
  reports the app's own gaps, and the command prints each one.

- **The SDK's `samples.compute_peak_timeseries` works against a server.**
  It lists a sample's peaks before computing anything, and that listing
  asked for neither areas nor heights. The server refuses such a read with
  an HTTP 400, so the call failed before it computed a single time series.
  It now asks for heights.

- **Two processes writing one AI session no longer give two manifest
  records the same `seq`.** `mascope_ai` counts and appends each record of
  `manifest.jsonl` under a lock on `manifest.lock` beside it, so an
  answer's `calls` always name one call each, also when the MCP server and a
  `Toolkit(session=...)` in another Python write the session at once.

- **An ambiguous batch name reads "2 batches", not "2 batchs".** The message
  `mascope_ai` gives when a name matches several batches, which a model reads
  through the toolkit, `mascope-ai mcp` and `mascope-ai list`, now spells the
  plural right.

- **A sample's TIC is the mean per scan, no longer the sum.** The TIC grew
  with a sample's length, while its spectrum is averaged over the same
  scans, so a long sample looked brighter than a short one of the same
  signal. It is now the mean TIC per MS1 scan, in the unit of the
  sample's spectrum: counts for an Orbitrap, ions/s for a TOF. New samples
  get it at once. The stored TIC of every existing sample changes when the
  operator runs `db script run fix_sample_item_tic` once after the upgrade
  (`docs/maintaining.md`): the TIC trace of the batch charts, the batch
  export's TIC column and `samples.list()` in the SDK all show the new value.

- **A batch flagged for re-calibration keeps the flag after a later edit.**
  Editing an ionization mode's mechanisms or diagnostic collection, or a
  target collection, after its calibration collection changed used to lower
  the batch's flag to a rematch, so the m/z re-fit was never offered. Such an
  edit now leaves a pending re-calibration in place.

- **A raw Orbitrap file that switches polarity keeps the real peaks beside the
  other polarity's strong ions.** The satellite flag read both polarities of
  such a file as one spectrum. A weak peak of one polarity near a strong ion
  of the other could be taken as its side lobe and left out, and one
  polarity's strong ions could crowd the other's out of the peaks whose side
  lobes are looked for. Each polarity is now judged on its own, as each scan
  stream already was. A file that records one polarity is unchanged.

- **The frontend image no longer fails to build now and then with "Cannot
  find native binding".** npm sometimes skipped a native binding the build
  needs, of the bundler or of the CSS minifier, both optional packages,
  without a warning, and the build step after it failed. The image now
  installs exactly what the lockfile names, checks both bindings are there,
  and installs once more if one is not. A build that still lacks one fails at
  the install step and says which.

- **`mascope demo --rebuild` no longer reports a complete rebuild as failed.**
  The rebuild now uploads its raw files resumably, as the File Agent does. It
  looks up a failed upload in the demo database and its folders before posting
  it again, after the last pass too. It holds a retry until a file-converter is
  connected, since the server refuses uploads without one. And it clears the
  copies a killed earlier run left pending, not only the quarantined ones.
  Before, any of these could end a complete rebuild with "do not capture
  goldens". (#1855)

- **`mascope-ai` no longer adds a stray "it" to an error without an object.**
  When the server could not be reached, `mascope-ai setup`, `mascope-ai list`
  and the MCP server said "Could not connect to Mascope it: ...", and a failed
  listing read "Could not list the workspaces it: ...". The message now ends
  the phrase where the operation does, and names the object only when there
  is one.

- **The demo lists the MS2 groups of its MS2 files.** The demo bundle's
  snapshot predates the MS2 group inventory, so after it was restored the
  samples list, the batch MS2 groups and the sample detail showed no MS2
  groups. The demo stack's loader and `mascope demo` now list them from the
  files' MS2 stores on every start, which opens no raw file and takes a few
  seconds.

- **A download of several raw files no longer takes their size twice on disk.**
  The bundle copied every raw file into a folder in the user's temp directory,
  zipped the folder beside it and left the folder there for a day. The files
  are now written straight into the zip, so the zip is all a bundle leaves.
  A second bundle started within the same second no longer fails.

- **A scheduled assessment's record holds only its own report.** Each
  `<ts>-<vantage>.tar.gz` and `<ts>-prod-<NAME>.tar.gz` that
  `run-assessment.sh` keeps now archives `report/pentest-report.json` and
  `report/pentest-report.md` alone. It used to archive the suite's whole
  `report/` directory, history included, so every record repeated every
  earlier run, a production record carried the other deployments' reports,
  and each archive grew until the 20 MB cap could cut it short. The evidence
  trail is the series of per-run archives on the monitoring box.

- **A full security assessment no longer signs in to read the build.** On a
  deployment that answers the anonymous version route (v1.14.0 and later) the
  suite reads the version without a login, so it spends none of the
  per-address login budget and leaves the admin account's failed-attempt
  count alone before any control runs. An older deployment is still read
  signed in.

- **A TOF sample's MS2 reads answer instead of failing.** The MS2 centroids,
  fragment timeseries, group scans and MS1 centroids routes of a TOF sample
  used to fail with a server error. They now answer an empty result with
  `reason: "unsupported"`, as the MS2 summary already does: only raw
  Orbitrap files are read. The three MS2 reads also answer `source: null`.
  Each of the four responses now carries `reason`, null for a sample that
  is read.

- **A peak's matches come back in the same order on every read.** Matches of
  one peak with equal scores, and the collections listed for one match, came
  back in whatever order the database returned them, which could change
  between two reads with nothing changed in between. Ties are now broken by
  the target isotope and collection ids, so two loads of the same sample or
  batch compare equal row by row.

- **Exports state each sample file's own instrument model.** The batch
  spreadsheet's Samples sheet and a dataset's deposit package take the model
  from the file's own props, then its kept raw file, and the instrument's
  model only for a file that names none. An instrument that kept its name
  across a hardware change, or an older file uploaded after newer ones, no
  longer gives every sample of the name the same, latest model.

- **`mascope demo snapshot --update` checks the ion goldens file by file.**
  A refresh is refused when a file still in the raw set exports no golden
  ions this time, even while other files still do; before, only a run with no
  ions at all was refused, so one file's ions could vanish without a word. A
  file that left the raw set drops its ion goldens with a warning instead of
  refusing the refresh, as its MS2 goldens already did (#2814).

- **A short Redis outage in the web socket storage no longer files errors
  in GlitchTip.** A Redis restart, a dropped idle connection or a Redis host
  name that does not resolve yet used to be logged with a stack by the web
  socket session, room, presence and heartbeat storage, and by
  python-socketio's own "retrying" lines, so each blip filed error events
  from every server it touched. That storage now retries a command once
  when Redis dropped its connection. What still fails is logged as a
  warning ending in "(Redis out of reach)", with no stack, and kept out of
  GlitchTip; python-socketio's retry lines are logged at INFO. A wrong
  Redis password, and every other socket storage failure, is still an
  error with its stack. Socket sign-in, the login rate limit and MFA still
  report a Redis outage as an error.

- **A sample cut inside an MS2 group names its spectra as its summary does.**
  When a sample's time window holds only some of a precursor's fragment
  scans, its averaged MS2 spectra are still read from the raw file, but now
  over the window's scans of each group the MS2 store made of the whole
  file. Before, the window's scans were grouped again, so a precursor whose
  m/z drifts from scan to scan could get another parent m/z there than in
  the summary, and asking for that group's scans answered 404.

- **The security suite reports a site with Turnstile on instead of failing to
  sign in there.** It reads the sign-in form's Turnstile setting at session
  start, signs in nowhere when it is on, and marks every control that needs a
  sign-in or the login's answer to a password as not assessed with the cause
  `Turnstile`, counted in the report's summary and announced at its top. A
  new control, `AUTHN-06`, checks that such a site refuses a sign-in that
  carries no Turnstile token.

- **Stopping the boot service no longer times out.** Stopping
  `mascope.service` (a reboot, a shutdown, `mascope prod units remove`) took
  exactly 90 s and ended in a timeout. The backend, Postgres and Redis were
  then never stopped by it. The file converter ignored the stop signal: it
  kept taking files until Docker killed it at the end of its grace period,
  cutting off any conversion it was running. It now stops within a few
  seconds when idle, and finishes a conversion in flight before it exits,
  given up to its 90 s stop grace period; Docker still kills one that takes
  longer. The
  unit also waits up to 300 s for `prod down`, longer than the stack's stop
  grace periods add up to. Re-run `mascope prod units install` (or
  `tooling/ubuntu.sh install`) to pick up the new unit (#2903).

- **Collection update schema says that the compound fields replace the list.**
  On `PATCH /api/target/collections/{id}`, `target_compound_ids` and
  `target_compounds_create` together become the collection's whole compound
  list, and the schema and the operation description now say so instead of
  "added": to add a compound, send the current ids too.

- **Renaming a batch through the API no longer needs, or risks, its target
  collections.** `PATCH /api/sample/batches/{id}` required
  `target_collection_ids` and took it as the batch's whole set of
  collections, so a request that only renamed a batch was refused, and a
  client that answered the refusal with an empty list detached every
  collection and flagged the batch for rematch. The field is optional now:
  left out, or null, the batch keeps its collections and its status. A list
  still replaces them, and an empty list still detaches them all. The web
  app always sends the list and is unaffected.

### Security

- **A tab's live updates stop when its session expires.** A web session
  lasts seven days, after which the tab is signed out on its next request.
  Its realtime connection stayed signed in, though: a tab left open past
  the seven days kept receiving the updates of what it had open, and could
  open more. Signing out in another tab, after signing in again there, did
  not reach it either. Now the server signs the connection out when its
  session expires.

- **A refused Turnstile check no longer spends the account's sign-in attempts.**
  With Turnstile on, a sign-in without a solved check counted against the
  account's 15 attempts per 5 minutes before it was refused, so anyone could
  lock an account out without solving a check. The account's attempts are now
  counted after the check; the per-address limit still counts every request.

## [1.15.0] - 2026.10.28

### Added

- **The security report says whether the assessed build lags the release.**
  Set `MASCOPE_PENTEST_CURRENT_RELEASE` on a hand-run of `security/pentest/`
  and the report records `lag`: `current`, `behind`, `ahead`, or `unknown`
  with the reason when no release is supplied or either side is not a release
  tag. The suite never looks the release up itself and the verdict never
  changes the exit code; the scheduled runner keeps that decision. The
  runner's lag check now has a test harness that CI runs.

- **A TOF calibration says what it was fitted on.** Its record lists every
  calibrant line the fit chose from, with the ion, the exact and observed
  m/z, the residual, the peak's signal-to-noise ratio and whether the fit
  kept it, beside the m/z span of the lines kept, the version of the
  calibration collection (a hash of its isotopes), the model and the
  calibration node's version. The calibration dialog lists the lines, the
  ones the fit left out included, and the calibration badge names the span.
  Records written before keep what they had and apply as before.

- **The origin can refuse anything that did not come through our own Cloudflare zone.**
  With `MASCOPE_ORIGIN_PULL=on`, the frontend's port 443 answers only a
  connection that presents a client certificate signed by the CA in the new
  `origin_pull_ca` secret (`.runtime/secrets/origin_pull_ca.pem`), which is the
  zone's Authenticated Origin Pulls certificate. Off by default, so nothing
  changes until a site turns it on. The CLI creates the CA file empty when it
  is missing, so compose still starts. A new listener on port 8443, published
  on the host's `127.0.0.1` only, never asks for the certificate: the reboot
  playbook's probe and the security suite's origin vantage use it.
  `docs/maintaining.md`, "The edge", has the order to turn it on in, and the
  Cloudflare console checklist for managed rules, the sign-in rate limit and
  the sign-in challenge.

- **The security suite can run through the CDN as well as at the origin.**
  `MASCOPE_PENTEST_HEADER_NAME` and `MASCOPE_PENTEST_HEADER_VALUE` add an
  operator header to every request the suite makes, for a WAF skip rule keyed
  on it; the value never appears in the report or the console output. Each
  report records its vantage (`MASCOPE_PENTEST_VANTAGE`). With `CDN_TARGET`
  set, `tooling/monitoring/run-assessment.sh` runs the CDN vantage from the
  monitoring box after the origin run and keeps both reports under one
  timestamp, with a comparison that names, per control, where the two
  disagree and which layer answered. `TLS-02`, the HTTPS redirect the edge
  issues and the origin never sees, becomes assessable from the CDN vantage.

- **`mascope_ai`'s `describe` names the ionization mode and its
  mechanisms.** A sample's description names its mode and the mode's
  mechanisms, and a batch's lists the modes of its samples, each with its
  mechanisms and how many samples it has. An agent can pass those
  mechanisms to `query_by_mz` instead of guessing them.

- **The SDK reads the server's reference lists.** `mascope.reference.sources()`
  lists the reference sources the server has loaded, one row each, with
  `references` citing the publication each shipped list comes from (its DOI
  or ISBN), and `admitted` saying whether the licence gate lets peak
  assignment match it. `mascope.reference.compounds(name, version=None)`
  returns every compound of a source's active version, or of the one named,
  paging through the API. Any role reads both.

- **Settings shows the reference lists a deployment has loaded.**
  A Reference lists button under Settings, Data, opens a read-only list of
  every loaded list: its label, version, licence, polarity, radical
  allowance, window, species count, load date and the publications it comes
  from, with their DOI or ISBN. Opening a row pages through its species with
  name, formula, mass and DOI. A list the licence gate leaves out is marked
  as not matched. Any signed-in user can open it.

- **A reference source keeps the publications it comes from.** A load now
  records them on its source row (`reference_source.citations`, a new
  column): a list file's header `references`, or, for a CSV or a database,
  the one `mascope reference sync` and the backend's `reference_sync` script
  are given with the new `--citation` flag and `--doi` or `--isbn`.
  `GET /api/reference/sources` returns them as each source's `references`.
  Before, a list loaded from an operator's own file lost its publication at
  load, and a shipped list could be cited only from the installed file,
  whichever version was loaded. Rows loaded before this release record none:
  `mascope reference seed` (or `reference_seed` on a server) records a shipped
  list's citations on its active row without reloading it, and until then the
  route cites a shipped list from the installed file while the version loaded
  is the file's. Re-sync any other list to record what it cites.

### Changed

- **The demo dataset is now bundle v1.4.2**
  ([10.5281/zenodo.23697850](https://doi.org/10.5281/zenodo.23697850)),
  the raw files and reference data of 1.4.1 rebuilt with the reader that
  keeps an ordinary first scan of a file with MS2 scans. Only the four MS2
  acquisitions changed: their first MS1 scan is now in their MS1 peaks,
  whose heights moved by a median of 0.1 to 0.8%, with one found peak more
  in all (43,070) and one ion more (17,453). Their MS2 spectra and the 161
  MS1 acquisitions hold the values 1.4.1 gave them. 1.4.1 stays registered
  so a pinned run still resolves.

### Fixed

- **An ordinary first scan of a raw Orbitrap file with MS2 scans, or one
  that switches polarity, is no longer left out as a TIC outlier.** The
  reader drops a file's first scan when its TIC is five times the median of
  the others, a guard against a Thermo quirk. Read without a scan stream, the
  others were every other scan of the file. MS2 scans carry 100 to 10,000
  times less ion current than MS1 scans, and in most MS2 files they
  outnumber them, so the first MS1 scan read as an outlier and was missing
  from the file's spectrum, its TIC and its peak timeseries. The same
  happened where one polarity's scans are much weaker than the other's. The
  first scan is now compared with the other scans of its own MS order and
  polarity, as a stream's first scan already was with its stream's. Only
  a selection that holds the first scan logs its exclusion, so
  `backfill_ms2_store` no longer prints the line six times for nearly every
  file it writes. A single-polarity file without MS2 scans reads as before.

  The peaks stored for a file whose first scan comes back were summed
  without it, so they no longer match the scans the file reads. Every read
  that divides those sums by the file's scans refuses such a store as
  stale, so nothing averages low unnoticed: listing the file's peaks or
  aligning a batch that holds it is refused, with a message asking for its
  peak detection. Matching and the sample's spectrum read the store
  otherwise and queue nothing, and a sample already matched is not read
  again, so nothing else repairs these files. Re-processing does: a
  re-processed file that has outgrown its pooled store has its peaks
  detected again before it is calibrated and matched. After the upgrade,
  list the files with
  `mascope prod db script run report_stale_peak_stores` and re-process
  them (*Re-process* in Raw files, 25 at a time); a file with samples a
  person made is refused by a re-processing, and *Detect peaks* rebuilds it
  instead (`docs/maintaining.md`, "Peak stores a file has outgrown").

  Operators: cached averaged profiles move to a new generation
  (`...-g6.zarr`), since one averaged before can lack that first scan. Every
  raw Orbitrap sample is averaged anew on its first view, single-polarity
  files to the profile they had. Reclaim the space the old caches take with
  `python -m mascope_backend.db.admin.filestore delete-stale-sum-signal`.
  The MS2 store moves to version 2, since an older store's index can lack
  the first scan too. Run `backfill_ms2_store` again (`docs/maintaining.md`,
  "The MS2 store"); until then those files' MS2 routes read the raw file.

- **A TOF peak of a few ions over an empty baseline no longer reads as a
  strong peak.** Where a TOF spectrum is mostly empty, as an ambient-mode
  one often is, the noise a peak's `signal_to_noise` divides by was the
  standard deviation of a baseline of zeros and stray ions, which shrinks
  the rarer the ions are: since 1.13.0 a peak of three ions scored ten or
  more, and a peak in a window with no stray ion had no value at all.
  The noise there is now the height one ion leaves, measured over the
  spectrum's empty stretches, so such a peak scores about the ions it
  holds. TOF m/z calibration, which keeps a calibrant candidate at a
  signal-to-noise of 10 or more, no longer takes these peaks for
  calibrants. The peak list itself does not change: these peaks are still
  detected and listed. The peak-assignment engine now weighs them as weak
  ones, with a wider mass window, so a few more of them reach candidate.
  Spectra with a baseline of their own keep their values. A file's stored
  peaks keep the old values until its peaks are detected again.

- **The Thermo RawFileReader backend names targeted MS2 streams as OpenTFRaw
  does.** The two backends could write an MS2 scan range's upper bound with
  a different fourth decimal (`181.6370` against `181.6369`), so a stream
  key from one did not select under the other. The Thermo backend now
  writes each bound from the same single-precision value OpenTFRaw reads.
  OpenTFRaw, the default reader, keys every stream as before, so no stored
  key changes.

- **Withdrawing a forced password change reaches open tabs at once.** The
  `clear_password_change_requirement` script now tells each released account's
  open tab, which leaves the password screen without a reload, and refreshes
  open user-management tables, as requiring the change already did.

- **`mascope_ai`'s `load_peaks_by_stage` no longer says a stage short of
  peaks is complete.** A stage is a time-ranged read, and the server leaves
  out of it every peak whose time series it has not computed yet, typically
  the peaks no target matched. The Frame said `complete=True` all the same,
  with the shortfall only in its `warnings`. It is now incomplete, and each
  such stage is in its `failures` as `TimeseriesNotComputed`, with how many
  peaks it left out (`excluded_peaks`).

- **The file converter notices when the backend rejects its events.** When
  a file's access token has expired or been revoked, the backend drops the
  converter's progress and result events for that file. The converter now
  reads the backend's answer, logs a warning once per file naming the event
  and the reason, and stops sending that file's events with the rejected
  token. A token the backend could not check for a moment, for example
  while its database is busy, is no longer reported as invalid: that one
  event is lost, and the file's later events are still sent.

- **`mascope export package` stops its container build when it is ended
  by SIGHUP or SIGTERM, as on Ctrl-C.** A dropped SSH session, or a
  `timeout` or service manager stopping the command, left the build in the
  prod backend container running, and its archive in the env's temp
  directory until the backend restarted. The command now stops the build
  and removes its directory first, then ends by the signal it was sent. A
  SIGHUP ignored with `nohup` stays ignored.

- **`mascope demo snapshot --update` no longer drops a bundle's MS2
  goldens without a word.** When the prior manifest has MS2 goldens and
  the rebuilt database yields no MS2 spectra for a file they covered, the
  refresh now refuses, as it does for a file with no goldens at all, and
  leaves the prior goldens and snapshot in place. A file taken out of the
  raw set on purpose still drops its MS2 goldens, with a warning.

### Security

- **The target isotope list checks the batch or collection it filters by.**
  `GET /api/target/isotopes` answered its `target_collection_id` and
  `sample_batch_id` filters for a collection or batch of any workspace, as the
  ion and compound lists did before. Either filter now needs the guest role on
  its workspace, and a global collection stays readable by anyone signed in.
  Its `show_target_collection` flag lists only the collections the caller can
  read: the global ones and those of their workspaces. The list without a
  filter, the shared isotope library, is unchanged.

- **The secrets `mascope init` and `mascope prod up` generate are readable by
  their owner alone.** `postgres_password.txt`, `jwt_secret_key.txt`,
  `server_owner_secret_key.txt` and `mfa_encryption_key.txt` under
  `.runtime/secrets/` are now created mode 0600. Before, they took the umask
  and usually came out 0644. Compose mounts a secret file into the containers
  as it is on the host, mode included, so every user on the server and every
  uid in the backend container could read the app's database password.
  Existing files are left as they are. To close them on a deployment, run
  `chmod 600 "$MASCOPE_PATH"/.runtime/secrets/*.txt` as the user that owns
  them. That user has to be the uid the backend image runs as: 1000 for the
  published image, or the `MASCOPE_UID` the image was built with. The
  filestore already needs the same. Otherwise the backend can no longer read
  its secrets.

## [1.14.0] - 2026.10.27

### Added

- **A read-only audit of a TOF instrument's m/z calibration.** `db script run
  audit_tof_calibration`, for one instrument over a date range
  (`TOF_AUDIT_INSTRUMENT`, `TOF_AUDIT_FROM`, `TOF_AUDIT_TO`; every file, or
  `TOF_AUDIT_PER_DAY` of each day), refits each file's stored peaks with
  the calibration node's own matching, selection and fit, under the mode's
  calibration collection and any calibrant sets named in `TOF_AUDIT_SETS`,
  and reports per ion and per mass band how far each fit reads: the error
  where the fit used the ion and where it did not, how often each calibrant
  is found and kept, the offset of strong peaks from the nearest CHO formula
  under each of the mode's mechanisms, and the members of the nitrate,
  sulfate and bromide cluster series. It checks that its refit under the
  mode's collection lands on the stored fit to 0.01 ppm on every file the
  node fitted, and says why where it does not. It writes nothing, so no
  backup is taken before it; `TOF_AUDIT_JSON=1` adds the whole result as
  JSON. It is the yardstick of the TOF calibration plan
  (`docs/dev/tof_calibration.md`).

- **An API token reads a batch's two chart series.**
  `POST /api/match/records/ion/series` (per target ion, each sample's
  intensity sum and match category) and `POST /api/batch-peaks/records/series`
  (per batch peak, each sample's peak, intensity and tier), which the app's
  two batch charts draw from, now answer an SDK token as well as a signed-in
  browser, with the same workspace permissions; before, a token got 401
  there. A script gets a batch's series in one call instead of one per
  sample.

- **A read-only database role on every fleet server.** The fleet's Ansible
  (`tooling/fleet/`) has a new role, `postgres_readonly`, that keeps a
  `mascope_readonly` login in each server's Postgres: SELECT on every table
  and view of the app databases, with default privileges for the tables later
  migrations add, `default_transaction_read_only = on`, and nothing else. Its
  password is made on the first run in the checkout's `.runtime/secrets/`,
  and `--check --diff` shows any drift. Audits and other read-only scripts
  connect as it from the backend container instead of with the app's own
  credentials; the fleet README's "Read-only database access" says how.

- **A dataset can say who made it, under which licence, and what it relates
  to.** The dataset dialog has a descriptive-metadata section: a licence
  (suggested CC-BY-4.0, CC0-1.0, CC-BY-NC-4.0 or proprietary, or any other),
  authors in citation order with their ORCID iD and affiliation, keywords,
  related identifiers such as the DOI of the paper the data supplements, and
  funding. Every field is optional. The API reports and accepts the fields on
  datasets, the SDK's dataset listing carries them, and the *Batch* sheet of
  the batch spreadsheet export appends License, Authors, Keywords, Related
  identifiers and Funding rows, empty when the dataset has none.

- **A deleted dataset leaves a tombstone.** Deleting a dataset, alone or with
  its workspace, now keeps a record of what it was: its name, description,
  type, instrument and descriptive metadata, how many batches, samples and
  files it held, who deleted it, when and how, and the provenance block of the
  build that deleted it. `GET /api/datasets/tombstones` lists them, newest
  first, to members of the dataset's workspace and to global admins and
  owners, who also see those of deleted workspaces; the SDK reads them with
  `mascope.datasets.tombstones()`. Datasets removed by raw SQL or a database
  restore leave none.

- **The SDK lists and reads target collections.** `collections.list()`
  returns the client's workspace's collections and the global ones as a
  frame (`batch_id=` narrows it to the collections a batch is matched
  against, `all_workspaces=True` widens it to every workspace the user
  belongs to), and `collections.get(collection_id)` returns one collection
  with its compounds and batches. Until now collections surfaced only as the
  `target_collection_ids` and `target_collection_names` columns of peaks.

- **`mascope_ai`, a toolkit for AI agents over the SDK.** A new library
  (`libraries/ai`) that finds, describes and loads Mascope's data as
  handles rather than tables, the first part of the AI layer in
  `docs/dev/ai_layer.md`. `find` matches names as literal text (a compiled
  pattern by regex) across workspaces, datasets, batches, samples and target
  collections and returns candidates rather than failing on several;
  `describe` sums up one object in a few lines. The loaders (`load_peaks`,
  `load_timeseries`, `load_spectrum`, `load_peaks_by_stage`) return a
  `Frame` whose printed form is its schema, size, completeness and five rows,
  however large the table; its rows stay in Python behind `.df`, kept as
  parquet in a per-conversation session directory and loaded again from the
  recorded query when evicted. A `max_rows` cap holds during the load and
  stops it with the rows reached and the samples left, loads never prompt,
  and failures come back as structured errors that say what to do next (a
  403 names the object and the roles).

- **Global ids in the provenance of an export.** The *Provenance* sheet of a
  batch's *Batch data* spreadsheet now names its dataset and batch by global
  id as well, `inputs.dataset_global_id` and `inputs.sample_batch_global_id`,
  in the form `<deployment_id>:<entity>:<local_id>`, which tells apart records
  of two deployments that happen to share a local id. A deployment without an
  id gives none. The format is in `docs/maintaining.md`, *Deployment
  identity*.

- **The SDK reads a batch's series in one call, and lists files by time.**
  `batches.ion_series(batch_id)` returns each sample's matched intensity of
  each target ion of the batch's collections (or of `collection=` or
  `ions=`), and `batch_peaks.series(batch_id)` each sample's intensity of
  each batch peak, with the run it was read from on `attrs["run_id"]`: a
  request or two per batch where `load_peaks` makes one per sample.
  `sample_files.list(datetime_min=, datetime_max=, instrument=)` lists every
  file acquired in a time range, in a batch or not, paging through the whole
  range. All three return long frames stamped with the server's provenance,
  as the loaders' are.

- **`mascope_viz` resolves a scope of data to its batches and files.**
  `Scope(dataset=, batches=, instrument=, start=, end=, polarity=, mode=,
  collection=, tz=)` names what a digest is about, and
  `resolve(client, scope)` returns its batches in time order (each with its
  sample count and first and last acquisition time), every file acquired in
  its range whether or not a batch holds it, the target collections on its
  batches and the instrument's time zone. A time without a zone is read in
  the instrument's acquisition zone unless `tz=` names another. Names match
  as literal text (a compiled pattern by regex); a name that matches several
  objects returns them as candidates, and one that matches none fails with
  the names there are. A resolved scope has a short stable key, the same for
  every spelling of it, for the campaign store to name its directory by.

- **`cheminfo.query_by_mz` reads a peak at any line of its ion.** The SDK's
  composition query now searches every isotopologue line by default, so an
  m/z that is a 13C or 81Br line, or a dibromide's brighter 79Br81Br line,
  finds its formula. This changes what an existing call returns: candidates
  read at another line come back too, with that line's m/z as their
  `target_isotope_mz`. Pass keyword-only `isotopologues=False` for the old
  monoisotopic-only answer. `known_only=True` keeps only formulas of a known
  reference compound. A server that predates the flags ignores them and
  searches the monoisotopic line only. The docstring now says the server
  ignores `limit`.

- **The batch spreadsheet names each sample's instrument in PSI-MS terms.**
  The Samples sheet ends with ten new columns: the instrument model, ion
  source, mass analyser, detector and scan polarity as PSI-MS terms, each by
  name and accession (`MS:1003095`, `MS:1000484`, ...). Another tool can read
  them without knowing Mascope's own names for things. A value with no term,
  such as a TOF instrument's model, is left empty. The terms come from one
  table, `mascope_backend.vocabulary`, checked against PSI-MS release 4.2.6.

- **`mascope_ai` scores candidates through Mascope and records what each
  answer rests on.** `query_by_mz` returns the formulas Mascope's mass query
  proposes for an m/z, the closest first. `match_compounds` has Mascope score
  candidate formulas in a sample. It condenses Mascope's compound to ion to
  isotopologue tree to one verdict per candidate: the compound score, the
  status (probable, possible or unmatched), each ion's score and the peaks
  attributed to it. The tree itself stays a `Frame`. A model's own
  suggestions are scored the same way, and a formula Mascope refuses or
  returns nothing for is listed as unscored, with the reason. Each session
  now keeps a `manifest.jsonl`. It records every call with the objects it
  touched, the versions and the server's provenance block. It also records
  each `answer()`, with its code and its values split into those Mascope
  returned, those the SDK computed client-side (a peak load's ion and
  compound scores), those code in the session computed, unscored candidates
  and the model's own statements. `derive()` keeps a table computed from
  Frames as a Frame whose sources are theirs.

- **The SDK lists the ionization modes.** `mascope.ionization.modes()`
  gives each mode's ID, name, polarity, file-name token and mechanisms, so
  a script can turn a sample's `ionization_mode_id` into the mode's name.
  `GET /api/ionization/modes` and `GET /api/ionization/modes/{id}` now
  answer an API token as well as a signed-in browser; before, a token got
  401 there. Changing a mode still needs the web app.

- **A `mascope_viz` scope names its ionization mode by name.**
  `Scope(mode="Bromide")` now matches a mode's name as the scope's other
  names match: literal text, a compiled pattern by regex, an ID first. A
  name two modes share, such as one per instrument, returns both as
  candidates; with `instrument=`, only that instrument's modes and the
  shared ones are looked at.

- **The MS2 summary answers every isolation width a group used.** A parent
  peak group whose scans isolate at two widths reported no width at all. Each
  group of
  `GET /api/samples/{id}/ms2/summary` (`ms2(...).get_summary()` in the SDK)
  now carries `isolation_widths`, every width its scans used with their scan
  counts, narrowest first. `isolation_width` stays the group's one width when
  its scans share one, and the group keys of the centroid and timeseries
  routes do not move.

- **The Thermo reader gives one record per MS2 scan.**
  `ms2_scan_records()` on both reader backends returns, for every MS2 scan,
  its time, polarity, precursor m/z, activation and its collision energy, the
  HCD volts, the isolation width, the scan range, the injection time and the
  TIC, and says for each field whether it was read from the scan's filter,
  its trailer or the scan index. A field a scan's trailer lacks is `None`
  there, never another scan's value.

- **A target compound can say which structure it is.** Compounds take an
  optional InChIKey, InChI and SMILES, accepted by the compound routes and
  the SDK. In the app they are set in a *Structure* group with the CAS
  number, in *Edit compound* and in the collection dialog's *Create new*, and
  a spreadsheet paste takes them as three more columns. A pasted structure is
  not applied to a compound that already exists, and its row says so.
  The structure says what the target stands for, and a match on its formula
  does not confirm it. An InChI must describe the compound's formula, or the
  save is refused; a formula change makes the compound another substance and
  clears all three, unless the update gives them again. The collection dialog
  finds compounds by InChIKey, and the *Match compounds* sheet of the batch
  spreadsheet export appends CAS number and InChIKey columns. For compounds
  stored before, the `backfill_target_compound_identity` maintenance script
  fills the identity from the active reference chemistry, where a compound
  with no identity yet has a CAS number and formula that match exactly one
  InChIKey; run it with `DRY_RUN=1` first.

- **Centroid flags and scan numbers in the per-scan centroids.** Each scan of
  `GET /api/samples/centroids` and of `centroids_meta` in
  `GET /api/sample/files/{id}/metadata` now carries its scan number (`scan`),
  and each centroid its `flags`: the instrument's marks on it, as Thermo's
  bit values, 2 fragmented, 4 merged, 8 exception (a weak side-lobe peak) and
  16 reference (the lock-mass peak the scan was corrected with). A client can
  find a scan's lock mass by its flag rather than by its m/z, and join scans
  by number rather than by time, which a trailing scan at retention time 0.0
  defeated. Both routes take `exclude=reference,exception` (any of the four
  names) to leave such centroids out; nothing is left out by default, so the
  responses only gain the two keys. The SDK's `samples.get_centroids` takes
  `exclude` too, and raises when a server too old for the flags ignores it.
  Both reader backends report the same flags. Averaged centroids and peak
  detection are unchanged.

- **`mascope_ai`'s `query_by_mz` takes `isotopologues` and `known_only`.**
  `isotopologues=False` reads the m/z as the ion's monoisotopic line only;
  by default it may be any line above the server's floor, a 13C or 81Br line
  among them. `known_only=True` keeps only the formulas of known reference
  compounds. Both reach the SDK's mass query and the session's manifest.

- **Find structure in *Edit compound*.** The dialog's *Structure* group has a
  *Find structure* action: it lists the compounds of the active reference
  lists that have the compound's formula and a structure, the ones with its
  CAS number first and then the ones with its name, each with its InChIKey,
  CAS number, list and licence. *Use* on a row fills the InChIKey, InChI and
  SMILES from it, and the CAS number when the row records one; *Save* keeps
  them, with the InChI checked against the formula as before. Picking from
  the compounds of the formula keeps a user from pasting another isomer's
  identifier; pasting stays possible. The same lookup is
  `GET /api/target/compounds/structures` and, in the SDK,
  `compounds.find_structures(formula, cas_number=, name=)`.

- **Sample files and samples export as mzML.** `POST /api/file/mzml`
  writes a sample file whole, or a sample as its time window: its file's
  scans of its polarity between its start and end. Each spectrum holds the
  scan's centroids, the peaks Mascope reads. It runs in the background like
  the raw download, and its notification names one `.mzML` file or a zip.
  Thermo raw files only.

- **A dataset's deposit package, for a data repository.** `mascope export
  package <dataset id>` writes one zip archive of a dataset to upload to a
  repository such as Zenodo: its raw files, beside each the acquisition
  record it came with if there was one, its batch spreadsheets, the target collections matched and
  calibrated against, its instrument functions, a README that says what was
  measured, how, under what licence, by whom and with which software, a
  `DATA_LICENSE`, and a `manifest.json` modelled on the demo dataset's, with
  the SHA-256 of every file and a `SHA256SUMS` that `sha256sum -c` checks.
  The standalone CLI builds it in the prod backend container and copies it
  out. *Export files* in the user guide lists what it holds, and
  `docs/maintaining.md` how to write one.

- **`GET /api/version/public` reports the running version without signing
  in.** A monitoring host with no account on a server can read which release
  it runs, for instance to find the servers of a fleet that are behind. It
  answers the version string alone; the capabilities stay behind
  `GET /api/version`, which still asks for a signed-in user or a device
  token and answers them as before.

- **The demo bundle carries MS2 acquisitions, and the reproducibility check
  compares their spectra.** Bundle 1.4.1 adds four hand-started,
  stepped-energy MS2 acquisitions of alpha-pinene oxidation products in three
  reagent-ion chemistries (15N-nitrate, ammonium and uronium) to the 161 MS1
  acquisitions of 1.3.2, with the three ionization modes and the reference
  collections they bind to in the seed, so a demo stack serves MS2 spectra
  and the SDK contract suite's MS2 tests run rather than skip. The bundle
  build de-identifies a hand-started acquisition's plain name (no polarity
  segment, no run index) and aliases the second source instrument to the
  demo's label, so the files join the workspace the test suites bind to.
  `mascope demo snapshot --update` writes `expected/ms2.parquet`: every
  (precursor, activation) group of each sample with fragmentation scans, with
  its averaged centroids down to the peak store's signal-to-noise floor and
  its scan count and isolation width, and a file with MS2 spectra counts as
  covered by the goldens. The reproducibility test and `mascope demo verify`
  compare it group by group, pairing centroids by m/z within the m/z
  tolerance, so a change that moves an MS2 spectrum is caught as one that
  moves an MS1 peak is.

- **A file's MS2 scans are read once, when it is converted, and kept.** The
  converter writes an MS2 store beside the peak store (`ms2.zarr`) for a raw
  Orbitrap file whose scan census holds fragmentation scans, an MS2-only part
  included: each (polarity, precursor, activation) group's scans, their
  records and centroids, and the group's averaged spectrum. The MS2 summary,
  centroid and timeseries routes answer from it instead of opening the raw
  file on every request, with the same numbers, and each response says
  `source: "store"` or `"raw"`. A file converted before this, or whose store
  could not be written, is read from the raw file as before, and
  re-processing a file writes its store again. The store's groups are made at
  0.001 Da: a request at another `parent_peak_tolerance` is answered from
  them, and the response gives the tolerance its groups were made at. A
  sample whose time window holds only some of a group's scans has its
  averaged spectra read from the raw file, and so does one whose window
  holds several of a precursor's collision energies but not all, when they
  are averaged together.

- **The scans behind an MS2 spectrum can be read.**
  `GET /api/samples/{id}/ms2/scans?group=137.0960@hcd25.00` returns each scan
  of one (precursor, activation) group: its time, precursor, activation,
  collision energies, isolation width, scan range, injection time and TIC,
  where each was read from, and its centroids at or above `noise_threshold`.
  A group is keyed by its parent m/z with four decimals, `@` and its
  activation.

- **`mascope_tools` reads MS2 fragment peaks as formulas.** The new
  `mascope_tools.composition.ms2` package reads every peak of an MS2 spectrum
  as a sub-formula of every ion of its isolation window. It keeps a reading
  only when the neutral loss splits into at most three molecules - library
  ones, and at most one unnamed but plausible one - within max(5 ppm,
  0.3 mDa) of the recalibrated m/z. `read_fragments` ranks the readings of
  each peak and window ion, and `ladder_gate` admits a fourth loss molecule
  only when the same ion shows the step before it at some energy. The rules
  are peaky's, ported with peaky's known answers as tests, so both read one
  spectrum alike. Formulas are written with 15N as `[15N]`; peaky's `^N` is
  read too. `libraries/tools/docs/ms2.md` documents every rule and threshold.

- **A list of deleted datasets.** Settings has a *Deleted datasets* button
  that lists a record of each dataset deleted in your workspaces.

- **Open MS/MS spectral libraries can be mirrored as reference spectra.**
  `mascope reference sync` and the backend's `reference_sync` script load
  MassBank (a MassBank-data release archive), MoNA (an MSP export) and GNPS
  (a library MGF) into a new `reference_spectrum` table, as versioned loads
  like the compound sources. Each spectrum keeps its precursor m/z, adduct,
  polarity, collision energy and its kind, centroids, the compound's InChIKey
  where the library gives one, and the licence its record states; MS1, MS3+,
  in-silico and deprecated records are left out and counted. `mascope
  reference status` shows a library's loads as spectra. The library reads them
  back `by_inchikey` and `by_precursor`, licence-filtered. Nothing scores
  against them yet.

- **The API lists the loaded reference sources.** `GET /api/reference/sources`
  returns every active reference source with its label, version, licence,
  polarity, radical allowance, matching window, compound count, load date and
  whether the deployment's `[backend] reference_licenses` gate lets peak
  assignment match it. `GET /api/reference/sources/{name}/compounds` pages
  through the compounds of a source's active version, or of a named one, with
  each compound's formula, mass, InChIKey, the DOI its list cites and its tags.
  Any signed-in user can read both, and an API token too.

- **Mascope measures and serves the axis fingerprint of every raw Orbitrap
  file.** On some Orbitrap models, the Q Exactive Plus among them, each mass
  calibration leaves one m/z offset in each frequency band of the Orbitrap
  axis, which a lock mass cannot remove. As the file converter converts a
  raw Orbitrap file, it reads those offsets back from the stored profile,
  per acquisition mode and with the lock mass each scan was corrected with,
  and keeps the document in the file's `.props` for clients that correct the
  axis themselves. Mascope alters no m/z with it: its own calibration stays
  the one-factor scaling. It adds about a second to a conversion and never
  fails a file: a computation that fails is stored as an `error` document
  and logged as a warning. It needs the OpenTFRaw reader, 1.4.1 or later; a
  TofDaq file has none, and `axis_fingerprint = "off"` in the `[backend]`
  section of the config switches it off.

  `GET /api/sample/files/{id}/axis_fingerprint` serves the stored document,
  whatever its status, and `missing` for a file converted before it existed.
  `GET /api/samples/{id}/axis_fingerprint` adds what the sample reads of it:
  the scans its peak list is built from, the mode they belong to with its
  lock mass shares over those scans, and the calibration factors Mascope
  multiplies into the m/z it serves. Both take an API token, and the SDK
  reads them with `sample_files.get_axis_fingerprint(sample_file_id)` and
  `samples.get_axis_fingerprint(sample_id)`.

  The `backfill_axis_fingerprint` maintenance script
  (`mascope prod db script run backfill_axis_fingerprint`) computes the
  document for files that have none: those converted before the fingerprint
  existed or while the setting was `"off"`. It reopens the raw data kept
  beside each file, and also recomputes a document whose status is
  `unavailable` or `error`, or that another version of the algorithm or
  other parameters computed. Nothing is re-converted and no sample changes.
  A run is bounded (`AXF_LIMIT`) and resumable: a file it could not compute
  is passed over next time until `AXF_RETRY=1`, and `DRY_RUN=1` says what it
  would do. The reader pipeline notes
  (`libraries/thermo/docs/reader_pipeline.md`), the calibration page of the
  user guide and the SDK docs describe what is measured and how to read it.

- **A sample's axis fingerprint lists its scan streams, each with its scans
  and its calibration factor.** `GET /api/samples/{id}/axis_fingerprint`
  (and the SDK's `samples.get_axis_fingerprint`) adds `item.streams`: the
  sample's own stream, or each stream that owns some m/z of a stitched
  sample. A stitched sample's peaks are on the factor of their own stream,
  not on the one `item.mz_calibration_factor` gives, which is the file's; a
  client joins a peak to its factor by the stream its peak listing names.
  `streams` is null for a sample over every MS1 scan of its polarity, whose
  peaks are all on the file's factor.

- **Each processed file's chemistry is read off its reagent ions, as an
  audit.** When a file is bound to an ionization mode, or parked waiting for
  one, each of its polarities is read for the reagent ions of the shipped
  chemistries - bromide, iodide, nitrate, 15N-nitrate, uronium and the
  EASY-IC fluoranthene beam - and what the spectrum names is stored on the
  file beside the rung and mode that bound it. It binds nothing and changes
  no result: it is how the detector is measured before it may route a file
  nothing else binds. A spectrum whose method leaves the reagent ions outside
  its scan ranges is not called, and neither is one with too few peaks, two
  reagents alike or a mix of 15N- and 14N-nitrate. `backend.chemistry_detection
  = "off"` switches it off. The migration adds the nullable
  `sample_file.binding_evidence` column, empty on every existing file until it
  is processed again.

- **The MS2 store can be written for files converted before it.**
  `mascope prod db script run backfill_ms2_store` counts, per instrument, the
  Orbitrap files whose scan census holds fragmentation scans and no MS2
  store, and the files with no census, which it leaves alone. With
  `MS2_STORE_MODE=run` it writes those stores, one raw file at a time with a
  pause after each (`MS2_STORE_PAUSE`, 1 s), and logs each file's groups. A
  run can be stopped and started again, `MS2_STORE_LIMIT` caps how many files
  one run reads, and a file whose store could not be written is passed over
  until `MS2_STORE_RETRY=1`. The maintaining guide names the step for the
  update that adds the store.

### Changed

- **No toast for a result the screen already shows.** The composition search
  pane and the calibration dialog's preview fit render their outcome where it
  was asked for, so that outcome is no longer toasted on top; it is still kept
  in the notification log, and a failure is toasted as before. Opening the
  calibration dialog no longer toasts the preview fit, while applying the
  calibration still does. A composition search that finds nothing is logged
  as an info rather than a green success.

- **"Open match" is an action of its own.** An ion's match opens in the Match
  tab from the ion's right-click menu (*Open match*), with Enter on its row, or
  with its expander button, whose tooltip now says *Open match* (*Close match*
  once it is open). Clicking a row still only selects it, for the Batch chart.
  The disabled Match tab's tooltip names the action: "Open a match from the
  ion table".

- **Empty lists say what they are for.** The dataset, batch and target
  collection lists, when empty, show what the list holds and a button to
  create the first one. The empty dataset and batch lists also say that a
  copied batch or samples can be pasted in with a right click, the usual
  way to start from acquisition data. A search that hides every dataset or
  batch says so instead of reading as an empty list. With no batch open, the target
  collection pane is headed "Target collections" and asks for a batch, and
  an empty notification log says what will appear in it.

- **A wheel install says when an update's `--version` will not last.**
  Without a source checkout at `MASCOPE_PATH`, `prod update --version vX.Y.Z`
  pins the release for that command only, so the next `prod up` deploys
  `latest` again. The update now ends with a warning saying so and how to keep
  the release: set `MASCOPE_VERSION` in the environment the stack is started
  from. The CLI's README gains a "Limits of a wheel install" section listing
  this and the other gaps a wheel install still has next to a checkout.

- **The own-backup-server recipe gives each backed-up server an account of its
  own.** The developer guide's "Using your own backup server" described one
  shared account with an ordinary shell, which handed every server a key that
  could delete the other servers' backups, open a shell on the backup server
  and tunnel through it. It now sets up one SFTP-only account per server,
  chrooted to its own directory by an sshd `Match Group` drop-in, its key
  usable only from that server's VPN address, and checks the drop-in with
  `sshd -t` and `sshd -T` under an automatic revert before reloading. A server
  reaches its repository through an ssh alias as `sftp:<backup-host>:/repo`,
  as `tooling/backup.env.example` now shows, and the guide says how to move an
  existing shared account over one server at a time. It also says what this
  does not cover: restic over SFTP cannot be append-only, so a compromised
  server can still delete its own history. The monitoring box's "Receiving
  the fleet's backups" points to the same recipe.

- **The hosting guide has a section for isolated and restricted sites.** It
  lists the outbound names a self-hosted server reaches once installed - the
  egress allow-list to put in front of an IT department that refuses a
  default route - says what stops without any route, and carries the host
  hygiene checklist for such a server: time, TLS, OS patching, backups,
  monitoring and disk. Moved from the isolated-deployment design note, which
  points there now.

- **The operator sections of the developer guide are in the maintainer
  runbook.** The nightly backup's full setup (including a backup server of
  your own), restoring and the notes on large databases, the PostgreSQL tuning
  reference, and `mascope env sync` (copying an environment's filestore and
  database between hosts) moved from `docs/dev/developer_guide.md` to
  `docs/maintaining.md`, which now holds every operator procedure; the guide
  points there, and its Deploying section defers the host setup and release
  walkthrough to `docs/hosting.md` and keeps the image pipeline and how a
  release is cut. The guide's frontend section gains an as-built summary of
  `lib/location`, the reload restore and shareable links.

- **The contract for publishing an external engine's assignment run is a user
  page.** *SDK & API > Publishing an assignment run* says what
  `POST /api/peak-assignments/sample/{id}/runs/import` takes and refuses: the
  request and its caps, the row fields and the intensity quantity per
  instrument, how tiers are derived and checked and where an engine's own
  verdict goes, the provenance keys the server reserves, how an import is
  chunked and retried, and what an import replaces and keeps. The reference
  library's README lists the public sources its adapters mirror, with the
  dump each reads and its licence. Both moved from design notes under
  `docs/dev`, which point there now.

- **The operator documentation covers the method-binding switch, the TOF
  calibration audit, and what a backend start does for peak assignment.**
  `docs/maintaining.md` gains "Method bindings" (`backend.method_binding`,
  the two backfills that prime the table from a server's history, and the
  two read-only reports, `report_method_binding_disagreements` and
  `report_stitch_overlaps`), "Auditing a TOF instrument's mass calibration"
  (`audit_tof_calibration` and its `TOF_AUDIT_*` variables), and, under peak
  assignment, what every start seeds and why the first one may be slow, the
  standard mechanism notation and its migration, and how interrupted runs are
  reclaimed at startup. The how-it-works calibration page states the TOF
  matching constants and that a TOF fit is absolute. All of it moved from
  design notes under `docs/dev`, which point there now.

- **Authoring and loading a reference compound list has a user guide.** The
  CSV schema the `custom` adapter reads, the sync flags that bound a list, how
  loads are staged, activated and pruned, and the format of the lists Mascope
  ships moved from a design note under `docs/dev` to *Guides > Reference
  compound lists* in the user documentation; the operator and developer pages
  that described them point there.

- **The file converter no longer reports its retries to error monitoring.**
  When a request to the backend fails and is retried, each retry is now
  logged at INFO instead of WARNING. A backend restart that the next attempt
  outlasts no longer opens a GlitchTip issue. A request that still fails
  after the last retry is reported as before, by the step that made it.

- **The acquisition record's schema and the export files have user pages.**
  *Instruments & acquisition > Acquisition records* is the reference for a
  program that writes a record beside each raw file: the sidecar's place and
  size, the fields, the rules for identifiers, hashes and times, and what a
  reader of the schema keeps and refuses. *Reference > Export files* lists the
  sheets and columns of the batch data spreadsheet, the peak data CSVs and
  the provenance block they carry. Both moved from design notes under
  `docs/dev`, which point there now.

- **The raw-file reader is OpenTFRaw 3.1.0, which reads targeted MS2 files
  with a named inclusion list itself.** Mascope's interim decoder for those
  files (`mascope_thermo/v66_scan_events.py`) is removed, and with it the
  warning such a file logged each time it was read. The reader reads every
  scan-event record at its own size, so these files read as before: on the
  four of the internal regression corpus, every scan's filter, centroids and
  profile are the ones the interim gave them. Three more things the new
  reader brings:
  - `GET /api/sample/files/{id}/scans` now gives a file's
    `calibration_status`, the overdue mass calibrations its first and last
    scan name, under the default reader too. The reader decodes the
    instrument's status log, which it never found before; the status agrees
    with the Thermo library's on all 164 files compared.
  - A method that sets an in-source CID energy now shows it in the scan
    filter (`sid=20.00`) wherever the method's layout hid it before, so the
    scan stream of such a file gets a new name.
  - Fusion Lumos, Eclipse and Orbitrap Elite MS1 profiles come back in m/z,
    where they came back as frequencies.

  Everything else reads as before on 433 files (the demo bundle's 161, the
  two committed sample files and the corpus's 270 Orbitrap files): every
  scan's centroids and profile, MS2 scans included, and the averaged
  centroids and profiles (GitHub #2391).

  A raw Orbitrap file's cached profile is named after the reader that
  averaged it, so each sample is averaged anew on its first view after the
  upgrade, to the profile it had.

  Operators: the caches OpenTFRaw 2.0.0 averaged (`...otf2.0.0-g5.zarr`) are
  never read again. Reclaim the space with
  `python -m mascope_backend.db.admin.filestore delete-stale-sum-signal`.

- **The demo dataset is now bundle v1.3.2**
  ([10.5281/zenodo.23562417](https://doi.org/10.5281/zenodo.23562417)),
  built with OpenTFRaw 3.1.0, the reader the reproducibility check now
  expects. Same 161 acquisitions, the same reference data and the same
  goldens: all 42,521 peaks and 17,254 ions hold the values 1.3.1 gave them.
  Bundle 1.4.1, which adds MS2 acquisitions to it (under Added), is the one
  `mascope demo` picks up by default; 1.3.1 and 1.3.2 stay registered so a
  pinned run still resolves.

- **The TOF calibration audit no longer reports a family offset that reads nothing.**
  `audit_tof_calibration` now narrows the family window to half the spacing between CcHhOo
  formulas where that is under 30 ppm, so an offset that would alias onto the next formula is
  not counted. A band whose offsets fill the window reads "no reading: flat" instead of a
  median. Two new settings tune it: `TOF_AUDIT_FAMILY_WINDOW_SPACING` and
  `TOF_AUDIT_FAMILY_PEAKED_IQR`.

- **The password-change script moves open tabs to the password screen at once.**
  `require_password_change` now notifies open sessions as **Manage users** does,
  instead of leaving them until their next request is refused.

- **The untargeted search reads a TOF isotope peak against every line it holds.**
  On a TOF, the peak one mass unit above a compound holds its 13C line and also
  its 15N, 2H and 17O lines. The search predicted the 13C line alone, so that peak
  read high against its prediction, by 6% for C10H15NO3. It now merges the lines
  one peak of the file's resolving power cannot separate, on every instrument.
  A file with no recorded resolving power is read as before. The run's scoring
  record says which it was.

- **A file-converter event rejected for its token now says so.** When the
  backend drops an event from the file converter because its access token is
  missing, invalid or expired, or its user is below editor, the event's
  acknowledgement now carries `{"error": "<code>"}`, such as
  `SOCKET_UNAUTHENTICATED`. Before, a rejected event was acknowledged exactly
  like an accepted one. The codes are listed in the developer guide.

- **The assignment mass gate also calibrates on the source's own lines.** A run
  measures its mass calibration over its corroborated commits and needs eight of
  them to fit one. The reagent pre-pass claims the source's ions before either
  stage sees them, and on a charge-transfer source those ions are the mode's
  calibration compounds: on a certified-cylinder set four of seven files kept
  seven commits and ran with no calibration at all. The fit now pools the
  monoisotopic lines the pre-pass claimed (the reagent's ladder, the air's ions
  and the calibrant beam) with the commits, in a run and in the ingest fold
  alike. The centre's mass trend is still drawn over the commits alone.
  `config.mass_calibration` counts every point the fit used in `anchors` and
  the source's lines among them in `reagent_anchors`. A source's brightest lines
  can read above its analytes' axis, so on such a sample the constant centre
  moves toward them.

- **The TOF calibration audit says why it could not read a file.**
  `audit_tof_calibration` counted each file it could not audit by the
  exception's type alone, so a mode whose files were all stored as blanks
  read only as a column of `ValueError`. It now counts and lists them by
  cause: stored as a blank (an empty peak store and no instrument
  functions), no peak store, no instrument functions, or instrument
  functions it could not read. `TOF_AUDIT_JSON=1` lists each such file with
  its cause under `unreadable`.

- **`mascope dev run --instance` skips a slot whose ports are taken.** A new
  instance no longer takes a slot when another process already listens on its
  API or frontend port, such as a bare `mascope dev run` or another service on
  8090. It takes the next slot that is free in the registry and on the host,
  and logs which slot it skipped. A worktree that already has an instance
  keeps its slot.

- **A peak on a neighbour's TOF isotope peak is read against that whole peak.**
  On a TOF, the peak one mass unit above a compound holds its 13C, 15N, 2H and 17O
  lines. The check that reads a peak as a committed neighbour's isotope line, and the
  claim that then files it under that neighbour, predicted the 13C line alone. For a
  nitrogen-rich ion that line sits 20 ppm off the peak and far under its height. Both
  now read the lines one peak of the file's resolving power holds, as the untargeted
  search already does. The run's tiering record says which way it read them, and the
  tiering rule set is now 10.

- **The reagent pass claims a TOF reagent ion's isotope peak as one line.**
  On a TOF, a reagent ion's peak one mass unit up holds its 13C and 15N lines and the
  rest. The pass looked for each line on its own, at a TOF's 10 ppm, but that peak sits
  at their joint centre: 14 ppm from the nitrate dimer's 15N line, and 19 ppm from the
  urea dimer's 13C line. So it found no line there, and left the peak for the search to
  explain. It now looks for the lines one peak of the file's resolving power holds, at
  their combined height. A file with no recorded resolving power is read as before.

- **The deposit package no longer publishes the instrument computer.**
  `mascope export package` leaves the `machine` block, the host name and
  Windows machine GUID, out of each `raw/<file>.mascope.json`; the database
  keeps the record whole. The package README and the user guide also say that
  raw file headers are copied unchanged and may name the instrument.

- **The composite cut is on by default.** A raw Orbitrap file whose
  acquisition method measures several m/z ranges in a polarity now has the
  peaks of each range detected over that range's own scans and stitched into
  one spectrum per polarity, with each range calibrated and fitted an
  instrument function of its own, as on the servers that have run
  `composite_scan_streams` since 1.11.0. Until now the default pooled every
  MS1 scan of a polarity, so an ion that a short range measured read low,
  divided by the scans of every range. A file with one range in each
  polarity, which is nearly every file, is processed as before. Only files
  converted after the upgrade change: a file already converted stays pooled
  until it is re-processed, so a batch that mixes the two shows a step where
  they meet. "The composite cut" in `docs/maintaining.md` has the paced
  runbook for re-processing older files. A server that has to keep pooling
  sets `composite_scan_streams = false` in the `[backend]` section of its
  env's `prod.mascope.toml`.

### Removed

- **`mascope-cli` no longer publishes a `dev` extra.** It named a package
  that is not on PyPI, so `pip install "mascope-cli[dev]"` could not
  resolve. The developer commands it served run only in a source checkout,
  which installs their packages itself. CI now checks the CLI's declared
  dependencies with `deptry`.

### Performance

- **Under the Thermo library, a stream's scans are found without reading
  each scan's whole trailer as text.** Selecting a stream and taking a
  file's census read every scan's trailer as text for its FT resolution
  alone. They now read the one number the file stores, and the text only
  where that number is missing or not whole, so every stream key stays as
  it was. The OpenTFRaw reader, the default, is unchanged.

### Fixed

- **Per-client rate limits are per client again on a host whose Docker runs
  with `iptables: false`.** Such a host relays every connection to the
  frontend through Docker's userland proxy, so nginx saw each request arrive
  from the Docker bridge gateway and never read Cloudflare's
  `CF-Connecting-IP`. Every client of the deployment shared one budget: the
  login limit (10 attempts a minute), the stricter `/api/auth/` edge bucket and
  the API's request and connection caps were all deployment-wide, so one
  misbehaving client could throttle everyone, and the access logs recorded the
  gateway instead of the client. The HTTPS config now trusts
  `CF-Connecting-IP` from the gateway as well, which the container works out
  from its own default route at start. A client that reaches the published
  port directly, not through Cloudflare, can then name its own address in
  that header, so the firewall should admit only Cloudflare to the port. A
  deployment with no Cloudflare in front should set
  `MASCOPE_TRUST_DOCKER_GATEWAY=off` (`docs/hosting.md` has the details).

- **`mascope demo` on a wheel install points at the demo stack instead of
  crashing.** The bare command, `snapshot` and `verify` drive the source tree,
  so a CLI installed from PyPI now offers only `demo fetch` and `demo info`.
  `mascope demo` there exits with the `docker compose` command that starts the
  demo stack `mascope init` wrote, rather than a `psycopg2` import error.

- **The m/z drift warning reaches error monitoring once a day per instrument
  again, not once per backend worker.** Each worker kept its own once-a-day
  window, and production runs one worker per two CPU cores, so one drifting
  instrument still raised the warning dozens of times a day. The window is now
  shared through Redis. If Redis does not answer within a second, each worker
  falls back to its own window, and the calibration is never held up.

- **A rejected file-converter event is no longer reported as an error.** An
  event the file converter sent without a valid token, or from an account
  below editor, was logged as a routine rejection and then raised again. The
  exception reached no one and showed up in error monitoring as "Task
  exception was never retrieved". The event is now dropped after the log
  line, as the browser's socket events already were.

- **The method-binding backfill no longer files a monitoring event for files it skips.**
  `backfill_method_bindings` counts the files converted before the
  scan-stream census and skips them by design; it now reports that count at
  INFO instead of WARNING, so a routine run raises nothing in error
  monitoring.

- **A script run on stdin no longer reports to GlitchTip.** Code piped to
  `python -` in a server's container, or typed at its prompt, imported Mascope
  with the server's `MASCOPE_SENTRY_DSN` and filed its own errors, a typo
  included, as production errors of that server. Such code now leaves error
  reporting off; the backend and its workers report as before.

- **The sample peaks listing no longer logs a warning for a peak without a
  signal-to-noise.** Since 1.13.0 a TOF peak with no baseline around it, or a
  flat one, has no signal-to-noise, and every read of
  `GET /api/samples/{sample_item_id}/peaks` that listed one logged a warning
  that the route returned non-finite floats. The route now sends that peak's
  `signal_to_noise` as `null` itself. The response is the same as before.

- **A file the converter can no longer store fails at once, with a reason.**
  The converter keeps who uploaded each file in memory, so after a restart
  it cannot store a file left over from before it. Such a file used to be
  read and fitted first and then fail with "not registered in file converter
  service". It now fails before it is read, with a reason in the converter's
  log, and error monitoring gathers every such file under one issue with how
  long the file had waited. A file written moments ago still gets a few
  seconds for its upload's record to arrive.

- **A TOF sample whose calibrants scatter no longer fails calibration with an
  error.** With more than five calibrants matched, the residual filter could
  keep only one, and the fit refused it as a server error. Such a sample is
  now reported as not having enough calibration peaks, retried with a wider
  tolerance like any other, and left uncalibrated if that does not help.

- **The security suite no longer reports a broadcast as a room leak.** RT-02
  failed whenever an event sent to every socket, such as a target list's
  reload hint, arrived while it watched a workspace's room. RT-02 and RT-03
  now leave out what a socket subscribed to no room also receives, and RT-03
  counts every room event again rather than workspace events alone.

- **`GET /api/samples` filters by acquisition time again.** Given both
  `datetime_min` and `datetime_max`, the route answered 500: the filter
  called a SQLite function Postgres does not have. Each bound now works on
  its own as well, where one alone used to be ignored. Both are inclusive,
  and a bound written without an offset is read as UTC, as `datetime_utc`
  is.

- **The batch's *Search untargeted* no longer reads an isotope line as a
  compound of its own.** A compound's 13C line is often brightest in another
  sample than the compound itself, and each batch peak is searched in its
  brightest sample. There the compound is not searched, so the line was read
  as a formula of its own, and whether the batch peak kept that or the line
  reading depended only on the order the samples were searched in. The line
  reading now wins, as it does within one sample, the other reading is
  dropped and that sample is searched again without the peak. On a 12-sample
  Orbitrap batch 134 batch peaks had both readings. A batch searched before
  keeps its readings until its ledger is rebuilt and searched again.

- **A composition measured on its own is scored at the instrument's width.**
  A batch peak's *Use this*, the inspector's measured evidence and its
  alternatives measure a handful of formulas against a sample, too few lines
  to fit the sample's own mass width from. They were scored at a generic 2 ppm,
  several times an Orbitrap's, so a formula well off the peak still read
  as a good fit there while a search of the same sample read it as a poor one.
  They are now scored at the instrument class's width, as an assignment run
  scores a sample whose library fits no width.

- **An isotope line's identity can no longer be pinned on a batch peak.**
  *Use this* on a batch peak's identity that reads the peak as the 13C line
  of a compound pinned the line as an ion of its own: it carried the
  compound's envelope fit, at the compound's tier and with no link to the
  compound's batch peak. Such a request is now refused, and the message names
  the batch peak that holds the compound's monoisotopic line, where the
  compound can be pinned.

- **The composite cut no longer stitches a scan range against itself.** For
  servers that run `composite_scan_streams`. A file whose polarity runs one
  scan range twice at the same microscans, with another setting the second
  time - a survey scan whose resolution changes part way through the run,
  say - was detected per stream, and the stitch gave the whole range to
  whichever stream came first: a targeted MS2 file was matched on its first
  37 survey scans and none of the 90 that followed. Such a polarity is now
  detected whole, every scan averaged together, as it is with the setting
  off. Stitched files of several ranges, and the settle-then-measure layout,
  whose measurement owns its range by its microscans, are stitched as before.
  A file already stitched this way is detected whole when it is re-processed.
  Where such streams still sit beside another range, the processing detail
  and the calibration name them apart by resolution (`m/z 40-600, R=60000`)
  instead of by the same range twice.

- **A multiplexed PRM file from a Q Exactive or an Exploris is read instead
  of refused.** Such a scan stores one reaction per precursor, so its record
  is longer than a single-precursor scan's, and the reader read every record
  after the first from the wrong bytes. Mascope refused the file for the
  analyzers that gave its scans. The pinned reader walks these records at
  their own sizes: a public Q Exactive HF-X PRM run that was refused now
  reads as 4,142 Orbitrap MS2 scans, each with the filter the Thermo library
  gives it. A file refused under 1.13.0 is not read again by itself: it
  needs processing again, by *Re-process* in Raw files.

- **The MS2 notebook toolkit opens a sample whose precursor was isolated at
  two widths.** It refused such a sample, because the group has no single
  isolation width. It now windows the MS1 spectrum at the widest width, so
  the window covers every ion any of the group's scans isolated, and the
  dashboard lists each width with its scan count.

- **`mascope prod mfa status` shows machine accounts as `exempt`.** A File
  Agent device's machine account never signs in interactively and is exempt
  from the two-factor policy, but the listing printed it as `off`, a gap in
  two-factor coverage that could never be closed. Person accounts still show
  `on` or `off`.

- **The SDK makes a client after loguru was reset.** A second
  `MascopeClient` no longer fails with "There is no existing handler" when
  the application removed every loguru handler (`logger.remove()`) after the
  first one was made. The SDK now adds its handler afresh.

- **An Orbitrap file with a scan the reader gives no m/z for is refused.**
  OpenTFRaw 3.x, the reader this release moves to, gives no m/z for the
  profile of a scan whose calibration layout it does not know, where 2.0.0
  gave the scan's frequencies, which Mascope drew as m/z. Unchecked, the
  averaged profile of a selection holding such a scan would come back as a
  single point, every other scan's signal lost with it. Reading such a
  scan's profile now refuses the file, with the scan and how many of its
  points have no m/z in its status. No file measured so far has such a
  scan: none of the demo bundle's files, the two committed sample files or
  the internal regression corpus's Orbitrap files is refused (GitHub #2518).

- **A re-processed file that can no longer be bound keeps its samples.**
  Re-processing reset a file's m/z calibration, detected its peaks again and
  deleted its samples before the pipeline bound it. A file whose chemistry
  went while the batch waited for its turn, a chosen mode deleted or a token
  changed, was parked as needing a chemistry with nothing left. The pipeline
  now does all three only once it has bound the file, so such a file keeps
  its samples, its calibration and its peaks, and its status says so (#2347).

- **A restored database is readable by the fleet's read-only role again.**
  `mascope prod db restore` restores without privileges, so the role
  `mascope_readonly` lost its grants in the restored database, and read-only
  scripts failed with `permission denied` until the fleet role ran again.
  The restore, `mascope prod db create` and a `mascope env sync` into a local
  stack now grant the role read access to the database when the cluster has
  the role, and exit non-zero if that fails.

- **Closing one tab no longer doubles another tab's notifications.** With two
  tabs open on the same workspace, closing one, or leaving a batch in one,
  made the server think the user had stopped listening there. It then sent
  each notification to the workspace and to the user's personal channel as
  well, so the tab still open showed it twice. The user's membership of a
  room now stays while any of their tabs is still in it.

- **The update timer no longer re-applies a release that failed its health
  check.** After an unattended apply failed, the next maintenance window
  applied the same release again, undoing the operator's manual rollback and,
  for a migration update, migrating the restored database again, every night.
  `--auto` now records the failure, whether the migration failed or the
  backend never turned healthy, and holds that release: each run exits 2
  without applying it, and `prod doctor` reports it as failed.
  `--confirm` retries it once; `--snooze <days>` keeps it held but quiet. A
  newer release is tried as usual.

- **`GET /api/sample/files` reads a time bound without an offset as UTC.**
  `datetime_min` and `datetime_max` written with no offset were read in the
  server's local time zone, so on a server not running in UTC the same
  request listed other files. They are now UTC, as `datetime_utc` is, and
  as `GET /api/samples` already reads them.

- **The TOF calibration audit no longer scores a file converter's own
  calibration as the stored fit.** `audit_tof_calibration` read every stored
  record as a fit at the peak store's TOF index, but the converter's record
  counts samples from the start of the raw file's own axis. On a mode without
  calibrants, where every file carries one, its `stored` errors ran to
  hundreds of thousands of ppm. Such files are now counted as `unfitted`, per
  mode and per file, and have no `stored` fit.

- **The collection dialog tells isomers apart by their InChIKey.** A pasted or
  entered compound whose InChIKey differs from that of a compound with the same
  formula is now created as another compound, rather than dropped or merged
  into the stored one, and its row says it is an isomer. A row with the stored
  compound's InChIKey reuses it with no "structure not applied" mark, and says
  it matched. A row without an InChIKey matches by CAS number or formula as
  before.

- **An upload the file converter cannot store is no longer lost without
  notice.** A file left in the streams folder across a converter restart has
  no uploader on record, so it cannot be stored and its uploader cannot be
  told. Every active global admin and owner now finds it under "Needs
  attention" in the notifications pane, as "Upload lost" with the file's
  name and why it was set aside, so it can be uploaded again. The server also
  looks through the converter's `failed_files` folder at every start and
  names each file there that has no record, each file once (#2535).

- **An mzML export names the instrument in PSI-MS terms.** The file's
  instrument configuration is the model, ion source, mass analyser and
  detector the batch spreadsheet gives, checked against the ontology, in
  place of the raw-file reader's own model table, whose accession for a
  model could be a term that is no instrument at all. A model Mascope does
  not know is written as a Thermo Fisher Scientific instrument.

- **A backend worker that dies uncleanly no longer leaves its users' tabs
  missing notifications.** A worker killed without running its disconnect
  handlers (out of memory, `docker kill`, power loss) left its tabs' sessions
  in Redis for up to a day, and those tabs still counted as open. When the
  user's last real tab closed, their room memberships stayed, and a tab they
  opened next on another page missed notifications that were sent only to
  those rooms. Each worker now keeps a short-lived heartbeat in Redis, and a
  tab counts as open only while its worker's heartbeat is there, so the tabs
  of a dead worker stop counting within 30 seconds.

- **A composition measured on its own is centred where an assignment run of
  the sample scores it.** A batch peak's *Use this*, the inspector's
  measured evidence and its alternatives, and the batch search's re-score
  measure a handful of formulas, too few lines to measure the sample's mass
  offset from. They were scored as if the axis were centred, while an
  assignment run of the same sample is centred on its reagent ions' offset
  when that lies beyond the instrument's width. On an Orbitrap sample whose
  axis sits 1.3 ppm low, the same ion read about two widths off there and
  near the centre in a run. They are now centred where the sample's
  latest run in Mascope scored it, and on its reagent ions where no such run
  recorded that.

- **A bright ion measured on its own is no longer judged against itself.** A
  batch peak's *Use this*, the inspector's measured evidence and its
  alternatives, the batch import and a run's re-score of its untargeted
  commits measure a few formulas against a sample. When one ion matched eight
  or more of its own lines, its own mass error was taken as the sample's
  offset and its lines' agreement as the width, so it read as a near-perfect
  fit wherever it sat inside the tolerance. The sample's width and offset are
  now measured only from lines of at least eight different ions. A shorter
  list is scored as a lone formula is, at the instrument class's width and the
  centre the sample's run scored at, so the tiers of a run's untargeted
  commits from fewer than eight ions can move.

- **The TOF calibration audit no longer reads a family offset from two or
  three peaks.** A band's family offset is a reading of the axis only where it
  rests on at least `TOF_AUDIT_FAMILY_MIN_PEAKS` peaks (default 10). A handful
  of offsets has a small IQR by chance, so a band of two peaks could be
  reported as a -16 ppm reading. Below the minimum the report now says "no
  reading: too few peaks", and the JSON has `"peaked": false` beside the
  band's `n` and `min_peaks`.

- **A TOF agent reconnecting no longer drops its user out of open workspaces.**
  The agent's disconnect removed every room membership of the account it
  signs in as, so a browser tab of that account stopped counting as in its
  workspace until it subscribed again. The agent's socket holds no rooms, and
  now leaves none.

- **The SDK keeps the application's own loguru handlers.** The first
  `MascopeClient` in a process removed every loguru handler to drop
  loguru's default one, so a file or error-reporting sink the application
  had added before it silently stopped receiving lines. It now removes only
  loguru's default stderr handler (#2566).

- **An Orbitrap file whose scans store centroids alone is imported with its
  peaks.** A method can store each scan's centroids without its profile. Such
  a file has no profile to average, so it used to be filed as a blank
  measurement, with no peaks to calibrate, match or assign; under the Thermo
  library its centroids stood in for a profile instead. Its peaks are now the
  instrument's centroids, averaged over its scans as every Orbitrap file's
  are, and its spectrum draws each one as a line. Its instrument function is
  read off the resolution its centroids report, with a Gaussian peak shape,
  since no peak shape can be fitted without a profile. Files converted
  before stay as they were (#1241).

- **Match ratings filtered by date read a bound without an offset as UTC.**
  `GET /api/match_ratings` read a `datetime_min` or `datetime_max` given
  without an offset in the server's local time zone, so the same request
  listed other ratings on a server not running in UTC. Such a bound is now
  UTC, as it already was on `GET /api/samples` and `GET /api/sample/files`.

- **The demo bundle's goldens come out in the same order on every rebuild.**
  Two target ions of one formula, such as an oxygenate's `[M+NH4]+` and an
  amine's `[M+H]+`, each get a match row with the same score. The ions and
  peaks goldens now order such a pair by its target id. Before, the pair came
  out in whichever order the database read it, so two rebuilds of one bundle
  wrote different `expected/ions.parquet` files from identical results.

- **`prod update` messages name a held release's kind.** The settle message
  after a manual deploy, the `--confirm` and `--snooze` help and their
  "nothing pending" warnings no longer call every pending record a migration
  update. `--help` now says `--confirm` retries a release held after a failed
  apply, and a confirm says it also lifts the hold on a release fixed in place.

- **`GET /api/samples/centroids` puts each scan of a stitched file on its own
  stream's calibration.** A file whose peaks are detected per scan stream is
  calibrated stream by stream, and its peaks carry each stream's factor. The
  route multiplied every scan's masses by the file's factor instead, so a
  stream's scans sat a few ppm off the sample's own peaks. Each scan now goes
  by the factor of the stream it is of; an MS2 scan, and a stream the
  calibration does not name, by the file's. Each scan also says the factor
  its masses are on, as `mz_calibration_factor`, null for a file never
  calibrated. Files calibrated as a whole read as before.

- **A capped `backfill_scan_stream_census` run says when files are left.**
  With `CENSUS_LIMIT` set, a server with fewer than 2000 Orbitrap files ended
  its run without the "run this again" line, so a run that left files looked
  finished. The survey now counts the files the cap leaves for later, and its
  line says how many need a census and how many this run reads.

### Security

- **Pairing logs say where a pairing was asked for, and no longer log its
  code.** The server log line for an agent starting a pairing now carries
  the client address it came from, and the line for an approval names the
  approving user's id, the device and machine account it created and that
  address, so a paired credential can be traced back to its request. The
  approval line used to carry the pairing code; it no longer does. Starting a
  pairing also claims its code atomically: in the rare case that no free code
  is drawn it answers 503 instead of writing over another pairing's code.

- **Updating a sample checks a new batch and a new file.** `PATCH
  /api/sample/items/{id}` moved a sample into whatever batch its body named,
  one in a workspace the caller has no role in included, and linked it to any
  file. A new batch now needs the editor role and must not be locked, as for
  `/api/sample/items/move`, and a locked sample cannot change batch. A new
  file must be one the caller can read.

- **Deleting an account, or requiring a password change with the maintenance
  script, now cuts its open tabs off live updates.** Their sockets leave
  every room but the account's own, as they already did after the owner's
  forced password change, a password change, a disable or a sign-out
  everywhere. Until now they kept receiving record updates until they
  disconnected or reconnected.

- **Match ion and isotope records check the target collection they are asked
  for.** `POST /api/match/records/ion`, `POST /api/match/records/ion/series`
  and `GET /api/match/records/isotope` checked the caller's access to the
  samples or batch and nothing else, so a guest of any batch could name a
  target collection of another workspace and read the names and formulas of
  its compounds and ions. A named collection now needs the guest role in its
  workspace, as `GET /api/target/collections/{id}` does, and each named target
  ion must be in a global collection or one of a workspace the caller is a
  member of. Either is refused with 403 otherwise.

- **A browser that has not signed in no longer hears when records change.**
  Updates sent to every open tab, such as a workspace created or deleted, a
  target list changed or a user edited, reached every connected socket: the
  login page's too, and a tab held at a forced password change. They now go
  only to tabs whose session may read. A held tab starts receiving them once
  it changes its password. The security suite's RT-01 now provokes such an
  update itself instead of relying on other traffic.

- **Signing out also signs the tab's live connection out.** Before, a
  signed-out tab kept receiving the updates of the workspaces, batches and
  datasets it had open until it was reloaded. Now the server ends that tab's
  realtime session at sign-out, and the app opens a new connection that
  carries no session. The account's sessions in other browsers carry on, and
  signing in again in the same tab picks the open views' updates back up.

- **The target ion and compound lists check the batch or collection they
  filter by.** `GET /api/target/ions` and `GET /api/target/compounds` answered
  their `target_collection_id` and `sample_batch_id` filters for a collection
  or batch of any workspace. Either filter now needs the guest role on its
  workspace, as `GET /api/target/collections/{id}` and the association routes
  do, and a global collection stays readable by anyone signed in. Their
  `show_target_collection` flag lists only the collections the caller can
  read: the global ones and those of their workspaces. The lists without a
  filter, the shared compound and ion library, are unchanged.

- **Signing out signs every tab of the browser out of live updates.**
  Signing out in one tab ends the session of every tab of that browser, but
  only the signing-out tab's realtime connection was signed out. The others
  kept receiving the updates of what they had open, and could open more.
  Now the server signs out every connection that the ending session
  authenticated. The account's sessions in other browsers carry on.

## [1.13.0] - 2026.10.20

### Added

- **A peak-assignment run records the signal-to-noise it scored on.** The
  run's `pattern_scoring` snapshot says where the per-peak signal-to-noise
  came from (`snr_source`: `peak_list`, or `none` for a file that stores no
  estimate, or a column with no value in it), over how many peaks
  (`snr_peaks`), and how the column ranks against the intensity scored on
  (`snr_intensity_spearman`, read over 30 peaks or more; on a TOF the
  intensity is the peak's area, not its height). Near one is a noise estimate that follows the signal; a
  TOF file whose peaks were detected before the fix below reads near zero
  until they are detected again.

- Design note: **a UX review of the dashboard**
  (`docs/dev/ux_review_2026_10.md`). Twenty-four findings from a walk through
  the targeted workflow against a running instance, each verified against the
  code and tied to its file: the location spelled three times, a Match tab
  that only an icon button enables, empty tables that do not say what would
  fill them, the best matches drawn in red with no legend, toasts titled from
  their event name, three dialog grammars, heights tuned by hand. Six quick
  wins are written as briefs and filed in the Linear project "Dashboard UX
  improvements"; the medium items and the decisions for the plan owner are
  listed. A design document only; nothing changes until its issues land.

- **Acquisition times that were guessed as UTC can be repaired.** A file
  uploaded without a reported timezone has its wall clock read in the
  converter's own zone, UTC in the production image, so at a site in another
  zone such a file was stored with a zero offset: its `datetime_utc` is the
  instrument PC's wall clock labelled UTC, hours off, with
  `utc_offset_source` `guess` and no `acquisition_timezone`. Any upload that
  reports no zone does this - the web app before it reported the browser's
  zone, SDK scripts, File Agents older than zone reporting - so the rows keep
  arriving until a site's clients all report one. `mascope prod db script run
  fix_guessed_datetime_utc` repairs the Orbitrap rows stored that way,
  reading each one's wall clock in the zone the instrument PC's clock is set
  to (`MASCOPE_FIX_GUESSED_UTC_ZONE`), optionally for one instrument or one
  window of registration time, and writing what the converter would have
  stored had the upload reported that zone; the instrument function fitted
  from the file moves with it. A dry run is the default and reports what
  would change, with evidence about the zone named: how many rows end after
  their own registration as stored and after the repair.
  `MASCOPE_FIX_GUESSED_UTC_APPLY=1` writes, and every apply leaves a ledger
  of the rows it changed, old and new value, under the environment's
  `repairs/` folder. Guessed TOF rows are not touched, since their
  `datetime_utc` is already right; nor are rows that carry a reported zone,
  or guessed rows stored with another offset, which are counted and left
  alone. The two source columns of a repaired row are not changed. See
  `docs/maintaining.md`.

- **The disk monitor warns by how fast a disk is filling, not only by how
  full it is.** A fixed free-space floor gives a disk that fills fast little
  lead time: at 19 GiB a day, the 10% floor of a 1 TiB disk is crossed about
  five days before it is full, and the doctor's 5 GiB floor hours before. The
  disk-check timer (`tooling/disk-check.sh`) now appends each run's free space
  to `.runtime/disk-check/history.tsv`, kept to 60 days, fits how many GiB a
  day each filesystem has been filling over the last 7 and 30 days, and logs
  the rates, when the floor would be reached and when the disk would be full.
  It warns when, at the faster of the two rates, the floor is less than
  `MIN_DAYS_TO_FLOOR` days away (default 30; `0` disables), on a healthcheck
  of its own (`HEALTHCHECK_FILLING_URL`), so `HEALTHCHECK_URL` still goes down
  only below the floor and crossing it still notifies; without the second
  check the warning is journalled and logged to the first. An env's filestore
  that is a symlink to a volume of its own is now measured as well - before,
  only the filesystem holding `MASCOPE_PATH` was. A threshold that is not a
  plain number falls back to its default instead of being compared as text.
  `mascope prod doctor` reads the same history: its Disk rows, one per
  filesystem and now including the filestore, show the rates and the days
  until full, the JSON carries them, and a filesystem projected below the
  doctor's floor within `MASCOPE_DOCTOR_MIN_DAYS_TO_FLOOR` days (default 7) is
  flagged `FILLING` and makes it exit 3, a warning: the fleet playbooks let a
  rollout or reboot window carry on past it. The Uptime Kuma push
  (`doctor-push.sh`) names the filesystem nearest to full, its rate and its
  days until full in its message, and can report the warning on a second Push
  monitor of its own (`FILLING_TOKEN`), down while a disk is filling or below
  its floor, so the first still goes down for any later failure. Rates appear
  after a day of history (`docs/maintaining.md`, "Disk space").

- **The maintaining guide says how to re-process a site's older files under
  the composite cut.** A new "The composite cut" section under Feature
  settings: what the setting changes, that the backend and the converter read
  it at start, that only a re-process decides again how a file's peaks are
  detected, and the paced procedure used on the two canary sites - which
  files, 25 per batch and one batch at a time, what to watch, what changes.
  The design note's status table records the two runs.

- **A sample file's scan table says which mass calibration it was acquired
  on.** `GET /api/sample/files/{id}/scans` adds `calibrations` to its
  `stats_per_file`: per scan stream, the median Conversion Parameters B and
  C, C/B² with its range, and the scans counted. Both readers fill them
  with the numbers the file stores, at full precision, whatever the
  server's regional format.
  Files whose C/B² agree to within 1e-11 share a calibration. Where the reader gives the instrument's
  status log, `calibration_status` adds the overdue mass calibrations the
  first and last scan's record names, with the time each was made.

- **A sample file's source data can be downloaded with an API token.**
  `GET /api/sample/files/{id}/raw` streams the stored Orbitrap `.raw` or TOF
  `.h5` straight from the filestore, byte for byte, with its length and the
  name it was uploaded under, to a guest of the file's workspace signed in
  either way; a file that keeps no source data answers 404. No temporary
  copy is made, and each account may start 60 downloads in ten minutes. The
  SDK's `mascope.sample_files.download_raw(sample_file_id, path)` saves it
  to disk. The web app's `POST /api/file/download` is unchanged.

- **An API token reads target collections, one dataset, one batch and the
  aggregate match preview.** `GET /api/target/collections` and
  `/api/target/collections/{id}`, the collections associated with a batch,
  `GET /api/sample/batches/{id}`, `GET /api/workspaces/{ws}/datasets/{id}` and
  the non-saving `POST /api/match/aggregate/sample/{id}` and `/batch/{id}` now
  answer an SDK token as well as a signed-in browser, with the same workspace
  permissions; before, a token got 401 there. They are the reads the AI
  toolkit's planned `find` and `describe` need. The set of routes that take a
  token is now pinned by a test, so a route gains or loses token access only
  on purpose.

- **SDK loads say whether they are whole.** A load that could not read every
  sample still returns what it read, and now says so on the frame:
  `df.attrs["complete"]` is False and `df.attrs["failures"]` names each
  sample (or stage, or peak) whose read failed, with the error. That holds
  for `load_peaks`, `load_assignments`, `load_peaks_by_stage`,
  `load_peak_timeseries` and `samples.list(batches=...)`; when every read
  failed they return an empty frame carrying the failures instead of None,
  and `mascope.concat` keeps the failures of every load it combines. The
  rows and the failures come in the order the samples were listed, the same
  on every run, rather than in the order the reads finished. The log warning
  a notebook shows is unchanged.

- **An AI agent gets an API token of its own.** The settings pane's API
  Access Tokens offer an *AI Agent* token beside the Jupyter Notebooks one,
  to anyone signed in (guest or above), for their own account. An AI agent
  working through the SDK presents it as the `ai-agent` service
  (`MascopeClient(service_name="ai-agent")`): it opens the same routes a
  notebook's token opens, with the same person's permissions, and nothing
  more, but under a name of its own; that includes changing and deleting what
  the person's role allows. The backend's access log now records the service
  an API token was minted for on every request that presents it under that
  name (`service_name`, empty for the web app's session), so an agent's requests
  are told apart from the person's own. It does not pair; generating it leaves
  the notebook token working.

- **The SDK can change data, not only read it.** Write methods over the
  routes an API token may change: `mascope.datasets` create, update, move
  and delete; `mascope.batches` update, copy and delete; `mascope.samples`
  update, move and copy; the new `mascope.collections` (create, update,
  associate with batches, delete) and `mascope.compounds` (add, update,
  remove); and `mascope.matching` runs a sample's or a batch's matching
  without saving it, saves it, or rebuilds a batch's saved matches. Each is
  one call to one route, which checks the fields and the role as it does for
  the web app. A copy, a move and a batch delete run in the background and
  return the task's `process_id`; a write clears the client's cache. The
  SDK is version 2026.10.20.

### Changed

- **Each scan range of a stitched file has an instrument function of its
  own.** For servers that run `composite_scan_streams`. A file whose
  polarity is stitched from several scan ranges was fitted one peak shape
  and one resolution function over all of them, though each range is
  acquired at its own settings. Each range is now fitted on its own summed
  signal as well, when its peaks are detected: its peaks' areas are
  integrated under its own peak shape, and what reads a peak's expected
  width - the calibration's overlap filter, batch alignment, batch peaks
  and the peak assignment's mass gate - reads it from the range the peak
  came from. A range with too few peaks to fit takes the fit of the
  nearest range of the same resolution setting, else the whole file's.
  The fits are kept in the file's peak store, and the file's processing
  detail says each range's resolution at m/z 200 beside the whole file's.
  Files detected whole, which is every file of a single scan range, are
  fitted and read as before; a stitched file converted earlier keeps its
  one function until it is processed again.

- **The dashboard says what to do next where it used to go quiet.** Five
  small first-run and feedback fixes in the web app, none of which touch the
  server. The Raw files tab opens on the last 7 days rather than the last
  24 hours (a deployment's `acquisition_filter` still wins, and may name any
  `Last N days`), offers **All time** among its ranges, and an empty list
  names the range in force ("No raw files in the last 7 days") and widens to
  the next range or to all time in one click; a list the status filter
  emptied says so and clears it without touching the range, a page the
  search emptied says the match may be on another page, and the list says
  when it is still loading or could not load instead of reading as empty.
  Toasts, and the notification log with them, are headed for the reader -
  "Share link", "Composition search", "Calibration fit", "Match refresh",
  "Upload", "Processing" - with "warning" or "failed" after the heading when
  that is the news, instead of the operation's internal name and status word
  ("Shared link success", "Match compositions by mz success"); a composition
  search that finds nothing no longer toasts at all, since the search pane
  already says "No results found" in place. The Batch, Sample and Match tabs
  say what enables them when hovered while disabled ("Open a batch with
  samples", "Select a sample", "Visualize an ion match from the ion table"),
  and say so to a screen reader as well. The Create dataset, Create batch and
  Create target collection buttons spell out their label above an empty list
  and go back to icon-only beside a full one, and are named for a screen
  reader in both states. The target-collection pane says what it is for
  while no batch is open, instead of a blank box with a plus in its corner.

- **The Thermo reader writes trailer numbers alike on every server.** For
  servers that read raw files with the Thermo RawFileReader library
  (`MASCOPE_THERMO_DLL_DIR`). The library wrote each scan's trailer and
  status-log values in the server's regional format: a decimal comma where
  that format has one (fi-FI, de-DE), so `-71050473,7320` where other
  servers wrote `-71050473.7320`, and where .NET takes its culture data
  from ICU (sv-SE, nb-NO) the minus sign U+2212 as well. It now writes them
  in the invariant culture, with a decimal point and an ASCII minus, on
  every server. On a server whose format writes a decimal comma this
  changes text Mascope serves and stores: the trailer columns of
  `GET /api/sample/files/{id}/scans`, which the SDK's `get_scans` returns,
  read with a point from now on for every file, since they are read from
  the raw file on each request, and so does the `acquisition_params` a file
  records when it is converted. A file converted earlier keeps the text it
  recorded, and Mascope still reads the numbers in it. Servers whose format
  writes a decimal point see no change.

- **An SDK load above `confirm_above` no longer goes ahead unasked in a
  script.** With no interactive input to read the confirmation prompt from
  (stdin closed or at end of file, as in a pipeline or an agent's shell),
  `load_peaks`, `load_assignments` and `load_peak_timeseries` used to load
  without asking; they now raise the new `ConfirmationRequiredError`, with
  the sample count and threshold, before loading anything. Pass
  `confirm_above=None` to load without asking.

- **The SDK raises `PermissionDeniedError` on a 403.** It was an
  `AuthenticationError` telling you to check your API token, which a 403
  never needs: the token was accepted, and its user lacks the role. The new
  error is a subclass of `AuthenticationError`, so code catching that still
  catches it, and a write method's error names what the call acted on and
  the role it needs (`object_type`, `object_id`, `required_role`), which the
  server's answer does not.

### Performance

- **The Raw files list reads its page off an index, newest or oldest
  first.** Each page load runs two statements, the page and a count for the
  paginator, and both scanned every sample file on the server: nothing
  indexed the acquisition time, the instrument or the processing time they
  filter on, and the count sorted every row it kept, in the list's order. So
  the cost grew with the look-back, and for all time with everything the
  server had acquired. `sample_file` gains three indexes - acquisition time,
  the same per instrument, and processing time - and the list is ordered so
  that one index serves it in either direction. The count now has no order.
  Files that tie on the sorted column follow it in the sort's direction, so
  on a descending sort they come back in descending id order where they used
  to come back ascending. Measured on a synthetic year of half a million
  files from four instruments, page and count: the last 7 days from 46 and
  42 ms to 0.1 and 3 ms; 30 days from 52 and 58 ms to 0.1 and 6 ms, and the
  same oldest first; one instrument over 30 days from 50 and 49 ms to 0.1
  and 3 ms; all time from 124 and 240 ms to 0.1 and 22 ms; 7 days by
  processing time from 50 and 52 ms to 0.1 and 3 ms. One migration, indexes
  only; it builds in under two seconds on a table that size.

### Fixed

- **Machine accounts are exempt from the two-factor requirement.** On a
  deployment whose `mfa_required_min_role` covers editors, every instrument
  agent's machine account was reported as owing an enrolment it can never
  complete, since it never signs in at a browser. The policy now exempts
  machine accounts by their kind, whatever their role: the users API reports
  them `mfa_exempt: true` and never `mfa_enrollment_required`, and Manage users
  shows them as exempt rather than pending, so "pending" is the set of people
  who still owe an enrolment. A person at the same role is covered as before.
  The second-factor sign-in step now refuses a machine account on its own, as
  the password step already did (`docs/authorization.md`).

- **A TOF peak's signal-to-noise follows its height.** The noise a TOF
  peak's `signal_to_noise` divides by was the standard deviation of the
  summed spectrum between one and ten peak widths of it, which is the peak's
  own wings and its neighbours at the same unit mass: the noise grew with
  the heights around the peak, a strong peak beside a stronger one read
  near zero, and over a file's peak list the column did not track height.
  The noise is now the spread (MAD) of the baseline within half a unit of
  mass, with every fitted peak's core cut out. On synthetic TOF spectra
  the column's rank correlation with height rises from about 0.7 to 0.92
  or above. The peak-assignment engine and the v2 match score read the
  column, and so does TOF m/z calibration, which keeps a calibrant
  candidate at a signal-to-noise of 10 or more: that gate now means ten
  times the baseline's noise. Each calibrant still anchors on the most
  intense candidate within its window, so the gate no longer drops a strong
  calibrant beside a stronger peak, and it lets through weaker but clearly
  detected peaks it used to drop. A TOF file's stored peak list keeps the
  old values until its peaks are detected again. Orbitrap files are
  unchanged: a raw file's signal-to-noise is the instrument's own, and one
  without its raw file keeps the earlier estimate.

- **The batch charts keep the selected samples highlighted through a
  reload.** When a sample list or match reload redrew the Batch overview or
  Batch assignments chart, the new data was drawn with nothing selected and
  the selection was put back about 50 ms later, so the highlighted samples
  blinked off and on. The selection is now drawn in the same redraw as the
  data.

- **A file uploaded from the web app has its acquisition time read in the
  browser's timezone.** A raw file records its acquisition time as the
  instrument PC's wall clock, with no offset, and the server can only place
  it in UTC if the upload says which zone that clock was in. A File Agent
  reports its machine's zone with every upload; the web app reported none,
  and the converter then read the wall clock in its own zone, which is UTC
  in the production image. Every file uploaded from a browser at a site
  east of UTC was therefore stored hours late - two hours in central
  European summer time - with `utc_offset_source` `guess` and no
  `acquisition_timezone`, and its ingest appeared to precede its
  acquisition. The web app now sends the browser's zone with each upload,
  read as the upload starts, and the upload dialog says which zone it will
  report. The converter ranks it below an agent's zone and above its own
  guess, and records such a file with its `acquisition_timezone` set and
  `utc_offset_source` `browser`, a new value: the browser is wherever the
  person uploading sits rather than at the instrument, so a file uploaded
  from another zone than the instrument's is still read in the browser's,
  and the value says so. Only a geographic zone is sent; a browser that
  reports a placeholder such as `UTC`, as fingerprinting-resistant,
  headless and kiosk browsers do, sends none, and the server falls back as
  before. Files already stored are not changed.

- **A peak assigned with no isotopologue line shows its predicted position.**
  Focusing a peak whose assignment has no isotopologue row drew no theoretical
  envelope on the sample spectrum at all, because the envelope needed at least
  two family members. It now draws the lone M0 as one circle at its predicted
  m/z and height beside the measured stick, so its m/z error can be judged by
  eye like any other row's.

- **The theoretical envelope rests on the trace on a TOF.** The focused
  assignment's predicted isotopologue sticks were drawn from the stored peak
  intensity, which on a TOF is the peak's area, so they stood 1.5 to 5.5 times
  above the measured stick and the trace, more the heavier the ion. Each member
  is now drawn at its own measured height over its abundance error, in the
  trace's unit on both instruments; an Orbitrap draws as before.

- **A targeted MS2 file with a named inclusion list reads as what it
  recorded.** In a version-66 Orbitrap file a targeted MS2 scan stores its
  inclusion-list entry's name in its scan-event record, so the records of
  such a file are not all one size, and OpenTFRaw 2.0.0 reads them all at
  one inferred size. From the second record on it decoded noise: the file
  was stored with both polarities and parked, most of its MS2 scans read as
  MS1, and the profile of nearly every scan was drawn on a wrong m/z axis.
  The OpenTFRaw backend now reads these records itself, each at its own
  size, and only for a file whose records walk exactly to the end of the
  stream and differ from what the reader reads; every other file is read as
  before (`mascope_thermo/v66_scan_events.py`). Such a file logs one
  warning, and one whose scan events still cannot be right - an analyzer an
  Orbitrap-only instrument does not have, or one scan event read as two MS
  orders - is refused with the reason in its status. An interim until the
  pinned reader reads these records (GitHub #2391); files parked by it need
  processing again.

- **An Orbitrap file whose scan events the reader misreads is refused
  instead of processed on noise.** OpenTFRaw derives each scan's analyzer,
  polarity, MS order, filter and profile calibration from its scan event,
  and a file whose events it reads from the wrong bytes gets noise in all
  of them: a public Q Exactive HF-X PRM run read as both polarities and
  none, MS orders 1 to 8 and five analyzers. On an Exploris or a Q Exactive,
  a scan read as an analyzer no Orbitrap instrument has, or as none, now
  refuses the file, whatever made it misread, with the reason and the scans
  read as each analyzer in its status. An ion-trap scan does not: the model
  is read from the file's free text, which can name a Q Exactive in a
  hybrid's file. Opening a file costs what it did, and every scan of the
  demo bundle's files and of two public Q Exactive Plus runs reads as
  before. A file converted on misread events before this release is
  refused by every raw read of it since (GitHub #2394).

- **Editing an SDK listing no longer edits the SDK's cache.** Workspace,
  dataset, batch, sample and ionization-mechanism listings were handed out
  as the cached frames themselves, so a caller that changed one changed what
  every later call, and the SDK's own name resolution, saw. Each call now
  returns a copy.

- **A sample file's peak read gives every peak its height and area.**
  `GET /api/sample/files/{id}/peaks` averaged each peak's per-scan
  timeseries, which is computed only once something asks for it, so every
  other peak of a raw file came back `null` - on routine files most of them,
  the strongest ions included, and more or fewer from one day to the next.
  It now reads each peak's stored sums, as `GET /api/samples/{id}/peaks`
  does, and gives the same values: a peak averaged over its own polarity's
  scans in a file that holds both. A file with no source data lists the
  peaks it used to leave out. The batch peak CSV export, which summed the
  same timeseries and wrote 0 for those peaks, writes their stored sums.

- **The SDK reads the peaks of a stitched sample again.** Since 1.12.0 the
  peak listing names a stitched sample's segments beside its peaks, one
  entry per scan stream, and `samples.get_peaks` put that list into the
  frame with the per-peak columns, so every read of a stitched sample
  raised `ValueError: All arrays must be of the same length` - and so did
  `load_peaks`, `load_peaks_by_stage` and `load_peak_timeseries` over one.
  The segments are now in `df.attrs["segments"]` (None for a sample that is
  not stitched) beside the per-peak `segment` column, the loaders carry
  them per sample, and anything else the server sends beside the per-peak
  lists goes to `df.attrs` instead of the frame.

- **The Thermo reader summarises the MS2 scans of a file that names the
  collision energy otherwise.** For servers that read raw files with the
  Thermo RawFileReader library (`MASCOPE_THERMO_DLL_DIR`). Some instruments
  label the energy in a scan's trailer `HCD Energy:` or `HCD Energy eV:`,
  with no `HCD Energy V:`, as a Q Exactive Plus DDA run does. The MS2
  summary of such a file (`GET /api/samples/{id}/ms2/summary`) failed with
  `'HCD Energy V:' is not in list`. It now gives its groups no energy, as
  the default OpenTFRaw reader already did.

- **A migration update installed by hand no longer shows as pending.** When
  the update timer (`mascope prod update --auto`) has recorded a migration
  release as pending, and an operator then deploys that release with
  `mascope prod update`, the record is now cleared. Before, it stayed until the
  next timer run, so `mascope prod doctor` kept saying a migration was waiting
  after it had already run. Deploying a later release, or a candidate for one,
  clears it too. Rolling back to an older release keeps it, because that update
  is still outstanding, and so does deploying `latest`, which the next timer run
  sorts out. The clear is written to the updater's status log.

- **The Match tab's time series chart no longer disappears.** The chart
  held its height in its Plotly layout, and Plotly's responsive resize
  deletes such a height and fits the chart to its container instead, which
  had no height of its own: the chart shrank to nothing until a splitter was
  moved. Plotly 4.1.2, which 1.12.0 ships, runs that resize whenever the
  chart's own box changes size, not only when the browser window does, so
  a slightly narrower panel was enough. The chart now fills its panel, as
  the other charts do, so it also reaches the panel's bottom edge, where it
  used to stop some 40 px short and, with a long compound name wrapping the
  heading, could have its time axis cut off.

- **The MS2 summary answers for a file whose MS2 events use different
  isolation widths.** A targeted method sets the width per event, as one
  with a wide event and a narrow one does; `GET /api/samples/{id}/ms2/summary`
  refused such a file with a 400 although its centroids and timeseries
  answered. Each entry of `groups` now carries its own `isolation_width`,
  and the top-level `isolation_width` is `null` when the scans do not share
  one (unchanged when they do). A file none of whose MS2 scans stores a
  width is still refused, now with a message that ends in one full stop.
  The MS2 notebook toolkit reads each group's width, and the file's one
  from an older server. (#2421)

### Security

- **A web session can be ended before it expires.** Until now a signed-in
  browser stayed signed in for its full seven days whatever happened to the
  account: a password change, a disable or a forced password change left
  every open session running, and signing out only cleared the one browser's
  cookie. The session token now records when it was issued, and a session
  issued before the account's cutoff is refused with the usual 401. A password
  change, disabling the account and the owner's "require a new password of
  everyone" all move the cutoff, and so does the new sign-out-everywhere
  action: `POST /api/users/me/sign-out-everywhere` for one's own account,
  `POST /api/users/owner/{id}/sign-out-everywhere` for an owner on any
  account. A socket whose session has been ended, or whose account was
  disabled, can no longer join rooms other than its own user room. A session
  issued in the minute before the cutoff survives it, to allow for clock skew
  between workers. API access tokens are unaffected. **Upgrading signs most
  web users out once**: a session issued by an earlier version carries no
  issue time, so it cannot show it postdates the account's last password
  write and is refused for every account that has one - any account created,
  reset or whose password changed since the forced-password-change release
  (`docs/authorization.md`, "Sessions").

- **An open tab stops receiving live updates as soon as its session ends.**
  A socket already subscribed to a workspace's room kept receiving its
  record events after the account was held at a forced password change, had
  its password changed or reset, was disabled or was signed out everywhere,
  until the tab disconnected: the gate only refused new subscriptions. Each of
  those now makes the account's open sockets leave every room but their own
  user room, on whichever backend worker holds them. The connection stays
  open, so the tab still hears that its session is over. A session started in
  the minute before the change, which the cutoff's tolerance keeps, keeps its
  rooms too. The security suite's RT-03 now checks a socket subscribed before
  the account is armed as well as one subscribing after.

- **Bearer tokens are stored hashed.** The `access_token` table now holds a
  SHA-256 digest of each SDK, agent and file-converter token instead of the
  token itself, so a copy of the database hands out no working credential;
  the upgrade hashes the stored tokens in place, and every token already
  issued keeps working. A token still expires 360 days after it is
  generated, and the SDK guide now says how to rotate one. Device-bound
  agent tokens keep their 30-day lifetime and renew themselves as before.

  The server can no longer hand out a token it issued earlier, so the file
  converter's token is minted for each upload or peak request and carried
  with that work, valid for 30 days; a sign-in, a promotion to editor and a
  pairing no longer mint one. Downgrading past this revision deletes every
  access token, since a digest gives no token back.

- **Only the file converter's token can start a sample rematch.**
  `POST /api/match/rematch/sample/{id}` deletes a sample's matches (all of
  them with `full_remove`) and recomputes them. It answered every API token,
  so anyone holding an SDK or agent token could do that to any sample their
  account may edit. It now answers the `file-converter` token alone, which the
  converter uses to rematch after a peak recompute; an SDK or agent token gets
  401, and the web app is unaffected. Each token-driven rematch is logged with
  the service and the user. A route can now be opened to some services' tokens
  only, with `api_route(token_access=("file-converter",))`. (#2354)

- **An API token can organise data, on the routes opened for it one by one.**
  The SDK's coming write methods need nineteen write routes that refused a
  token with 401, and they now accept one: dataset create, update, move and
  delete; batch update, copy and delete; sample update, move and copy; target
  collection create, update (which also associates batches) and delete;
  target compound add, update and remove; and saving or rebuilding a sample's
  or batch's aggregate matches. Each keeps its ACL, which a token passes as
  its user's session does, and each was read before it was opened; the rest
  of the write API still refuses a token. "What a token may change" in the
  SDK docs lists them with the role each needs. The pen-test suite's new
  TOKEN-01 reports any write a deployment opens to tokens beyond the declared
  list in `security/pentest/token_writes.json`, which the backend's tests keep
  equal to the routes.

## [1.12.0] - 2026.10.14

### Added

- **A sample file's scans can be read without their centroids.**
  `GET /api/sample/files/{id}/scans` returns the scan table of a raw Orbitrap
  file: one row per scan with its statistics and its trailer under the
  instrument's own labels (`FT Resolution:`, `Conversion Parameter B:`, the
  lock-mass fields), and the file's statistics, as
  `GET /api/sample/files/{id}/metadata` gives them. Until now those came only
  with every centroid of every scan, which is 99.9 % of that response: a
  file whose metadata is 294 MB has a scan table of 0.4 MB, answered in a
  fifth of a second, since no peak is read for it. The table describes the
  file, so scans of every MS order are in it (`MsType` says which) and none
  is left out. `fields` keeps the named entries of each row (repeat it for
  several; `ScanNumber` always stays), and `first_scan` / `last_scan`,
  `t_min` / `t_max` in seconds and `polarity` narrow the scans. The route
  takes an API token, and the SDK reads it as a DataFrame with
  `mascope.sample_files.get_scans(sample_file_id, fields=..., ...)`.
  `/metadata` itself takes `include_centroids=false` for the same rows of
  the scans it has always listed; the default is unchanged.

- **What bound a sample's chemistry is readable through the API.** A sample
  item records which rung of the binding ladder auto-processing bound it by
  (`bound_by`: `declared`, `explicit`, `token` or `method`) and, for a method
  binding, which one (`method_binding_id`), and until now only SQL could read
  either. Both are returned with every sample item: by
  `GET /api/sample/items` and `GET /api/sample/items/{id}`, and through the
  sample view, so by `GET /api/samples`, which the web app and the SDK list
  samples with. A sample of a file its acquisition record bound reads
  `"bound_by": "declared"`; an item nothing routed reads null. The fields are
  output only: a request that sends them is read as if it had not, so none
  can claim a rung for an item nobody routed. Changing an item's ionization
  mode clears them, as before (`docs/dev/acquisition_sidecar.md`).

- **A report of what a stitched file's scan ranges read where two of them
  overlap**: `db script run report_stitch_overlaps`. For servers that run
  `composite_scan_streams`. It reads the newest raw Orbitrap files, newest
  first (`STITCH_REPORT_FILES`, 5,000 by default), and says for each
  layout and each pair of ranges that overlap: which range owns the
  overlap, how many ions both hold and how the second reads them against
  the first, how many peaks each holds there that the other does not, and
  which ions most of the files read very differently in the two. It
  writes nothing, so no backup is taken before it. It is what the choice
  of which range should own an overlap is to be made on.

- **A machine can pair as the File Agent inside a program that controls
  the instrument.** Pairing takes a second agent service, `instrument-agent`,
  beside `file-agent`: the same agent, pairing, renewal and uploads, under a
  name of its own, so Paired machines lists such a machine as an Instrument
  Agent rather than a File Agent. `require_device_tokens` covers it as it
  covers the File Agent, and like the File Agent it is not offered a token
  by hand in Settings. In `mascope-file-agent`, setup pairs under the
  service and reports the version the process named in `identity()`, where
  it asked for `file-agent` and gave the library's version whatever they
  were, and when the server refuses to pair, it prints the server's reason,
  which from a server older than `instrument-agent` names the service. The
  agent saves with every token the name it was paired as, in `config.toml`
  (`paired_as`), and `AgentSettings.service_name()` gives it back: a token
  saved before the name was recorded is a File Agent's, so a program that
  pairs new machines as `instrument-agent` keeps every machine it already
  has, a File Agent configuration it took over among them, under the name
  the server knows. Nothing changes for an agent already paired: updating
  the server or the agent leaves every credential valid.

- **An Orbitrap acquisition that records only fragmentation (MS2) scans is now
  imported** instead of being refused with "contains no MS1 scans" (#2068).
  Mascope detects peaks in MS1, so such a file has none: it is stored the way
  a blank measurement is - no peaks, no instrument config - and skips m/z
  calibration, matching and peak assignment for the same reason. It is not a
  blank, though, and no longer reads as one: its Raw files status says it
  records no MS1 scans, where a blank's says blank measurement.

  It needs no chemistry either, since a chemistry is what MS1 peaks are
  matched under. So when nothing binds it - no filename token, no method
  binding - it does not wait as **Needs a chemistry** with no samples: each
  polarity that holds fragmentation scans gets an acquisition sample with no
  ionization mode, in the daily batch `<date> MS2 acquisition (no chemistry)`
  of the instrument's year dataset, and the file ends **Done**. That name
  cannot be a chemistry's daily batch, whatever the chemistry is called. Its
  status still says what a person may want to fix: an acquisition record
  naming a chemistry no mode answers to, or a chemistry chosen for it that
  binds it no longer. Processing it again, by Re-process or on request,
  files it again. A file a token or a method does bind gets its sample in
  its mode's daily batch, as any file does. A file whose name is ambiguous -
  tokens of two modes of one polarity - waits as **Needs a chemistry** as
  any such file does, and so does a file that records MS1 scans too, MS2
  scans or not. Which scans a file records is read from the scan census
  stored with it, so a file converted before the census existed waits as
  before.

  Its fragmentation scans are read through its sample like any other file's,
  by the MS2 routes and `mascope.samples.ms2(...)` in the SDK. The sample's
  TIC is that of the scans it has, since there is no MS1 TIC to report; it is
  comparable only among such samples. A file with no scans at all is still
  refused as the empty acquisition it is.

  Its MS1 reads answer empty rather than failing: the sample's spectrum, its
  peak timeseries and the MS1 centroids of the MS2 routes return no points,
  and its per-sample peak export has no rows, where the raw reader's "no
  scans found" used to come back as a 400 quoting a scan filter, or end the
  export. The browser therefore shows such a sample with an empty spectrum
  and no peaks instead of an error and a chart that never finishes
  loading, and a client that reads the precursor's intensity from the MS1
  centroids - the MS2 notebook toolkit does - gets the empty answer it
  already handles. Only such a sample answers so, as its scan census says:
  a selection of a sample with MS1 scans that holds none, and a request
  that is itself wrong, still fail as before.
  Nothing in the browser shows the fragmentation scans yet; they are read
  with the SDK. The import guide gains a section on fragmentation
  acquisitions, with the SDK calls that read them.

### Changed

- **A file bound by its acquisition record goes on saying so once it is
  processed.** Its status in Raw files read "Bound to ... by its acquisition
  record." only until the next stage replaced it, so a processed file said
  "Matched 1 sample." like any other and nothing showed that its record had
  bound it. The sentence is now kept in every status from the binding on,
  the last included: "Matched 1 sample. Bound to 'Nitrate' (-) by its
  acquisition record." Files bound by a token or a method end on the status
  they did before.

- **A chemistry chosen by hand outlasts a re-process, whatever the file's
  name says.** Choose chemistry in Raw files binds a file to the ionization
  modes a person picks, and re-processing kept that choice only for a file
  with no ionization mode token in its name. A file whose name carried a
  token went back through the binding ladder, so its acquisition record, or
  that token, bound it again: the choice was undone, and the run reported
  nothing but success. A record cannot be corrected once it is stored, so
  for a file named with a token there was no lasting way to overrule a
  record that named the wrong chemistry. Re-process, and processing one
  file on request, now keep a person's choice ahead of the record and of
  the name alike, until somebody chooses again; a name that matches two
  modes of one polarity no longer refuses such a file. To put a file back
  under the mode its record or its name would bind it to, choose that mode:
  fixing the tokens and re-processing no longer moves a file somebody chose
  the chemistry of. Its status says "Bound to ... as chosen by hand." and
  goes on saying it once the file is processed ("Matched 1 sample. Bound to
  'Nitrate' (-) as chosen by hand."), where it read "Bound to ... without a
  file-name token." and only while the file was bound. Files bound by a
  record, a token or a method, and ones given a chemistry before samples
  recorded how they were bound, are re-processed as before
  (`docs/dev/acquisition_sidecar.md`).

- **Re-processing a file detects its peaks again under the server's
  `composite_scan_streams` setting as it is then.** Whether the peaks of a
  raw Orbitrap file are detected per experiment was decided once, when the
  file was converted, and every rebuild and re-processing after that went
  by it, so switching the setting on reached only the files converted
  afterwards. Re-processing a file from Raw files now decides again. With
  the setting on, a file whose method measures more than one thing in a
  polarity has its peaks detected per experiment and stitched before its
  samples are made; with it off, a stitched file is pooled again. A file
  with one experiment in each polarity - nearly every file - keeps its
  peak data as it is. A file whose scan streams cannot be read is refused
  with nothing of it changed. The backend reads the setting when it starts,
  so restart it as well as the file converter after changing the setting,
  which is still off by default and not yet for production.

- **A sample's spectrum that cannot be read until its file's peak data is
  rebuilt asks for the rebuild.** Opening such a sample answered that peak
  detection has to be run again, and nothing ran it until somebody
  refreshed the batch's matches. The spectrum now queues the detection
  itself, for an editor of the sample's workspace whose global role is
  editor or above, and says so; the sample's matches are recomputed when it
  finishes. Asked for several samples at once (`GET /api/samples/spectra`),
  the spectra of the other samples are returned: a sample whose file is
  being rebuilt has an empty spectrum in its place, is listed under `stale`
  and is named in the response's `warnings`, where the whole request failed
  before. The SDK's `get_spectra` logs that warning, from the SDK released
  with v1.11.0 on; the frame it returns holds no rows for such a sample,
  and an older SDK is given that frame with no word of it. A workspace
  editor whose global role is guest has no rebuild queued, by a spectrum or
  by a refresh of a batch's matches, and the server no longer logs that as
  an error.

- **With `composite_scan_streams` on, a sample of a stitched file counts
  the scans its peaks were detected over.** Its TIC is summed over the
  scans of each experiment as that experiment selects them, which keeps a
  first reagent scan that a read of the whole polarity leaves out, and a
  sample made by hand from such a file reads the same stitched spectrum
  row as the sample the pipeline made. Files with one experiment in each
  polarity are read as before.

- **With `composite_scan_streams` on, each scan range of a stitched file
  is m/z calibrated on its own.** Two ranges of one file read an ion up to
  a ppm apart, and one factor for the file left every range but one off by
  that much. A range is now fitted on the calibrants it holds itself; one
  that holds none takes a neighbouring range's calibration, shifted by what
  the two read in their overlap where they share at least five ions, and as
  it is where they do not. The calibration's quality record lists each
  range with how it came by its calibration, and a range fitted on a wrong
  peak marks the file's calibration as below the bar, naming the range.
  Files that are not stitched are calibrated exactly as before.

- **A scan range calibrated on a single calibrant is backed by the other
  ranges of its file.** Each range of a stitched file is held to the
  quality bar on its own calibrants, and a fit on one calibrant is trusted
  to move the axis at most 10 ppm. On an instrument whose axis is further
  off than that, every file with such a range was marked below the bar,
  though the range read the same offset as the file's other ranges, within
  a ppm. Such a range now clears the bar where another range of the file,
  fitted on calibrants of two or more ions and clearing the bar itself,
  makes a correction within 2 ppm of its own, and the file shows the drift
  badge it showed when fitted as one. A file calibrated already keeps its
  badge until it is calibrated again.

- **A stitched file with one scan range fitted on calibrants of its own
  gives each reason it misses the quality bar once.** The calibrants of
  such a file are all that range's, so the file's fit and the range's are
  one fit. A reason that holds for both is given once, naming the range -
  in the processing detail, in the calibration dialog and in the badge's
  tooltip - and the file is still marked below the bar. A file with two or
  more ranges fitted also gives the reasons of its fit as a whole, which
  is over the calibrants of all of them.

- **The calibration dialog and the sample's calibration badge say how each
  scan range of a stitched sample was calibrated.** The dialog lists the
  ranges above the calibrants: fitted on how many calibrants, or whose
  calibration it took and over how many shared ions, with the reason the
  fit recorded for it and how far that moves the range. Where the
  calibration applied reads otherwise than the fit the dialog previews, as
  one the pipeline made at a wider tolerance does, it lists both. A range
  below the quality bar says why on its own line, in the warning colour,
  rather than again in the warning above the list. The calibrants say which
  range each was found in, and the badge names the ranges that were not
  fitted on calibrants of their own. To leave the calibrants' table more
  room, the dialog folds its settings into one line until they are opened.

- **A stitched file's processing detail says what its scan ranges read
  where they overlap, and which ranges have no calibration fit of their
  own.** For each pair of ranges that share an ion: how far apart in ppm
  the two read the shared ions and at how many times the intensity, so
  that a file whose ranges have drifted apart shows in Raw files. And once
  the file is calibrated and matched, which of its ranges were given a
  neighbouring range's calibration, with the reason the fit recorded - no
  calibrant of the collection found in the window, or ones that could not
  be fitted. The detail names a stitched file's ranges by their scan range
  ("m/z 66-124") where it used to print each one's full scan filter, and
  for a file stitched in both polarities says which polarity's ranges read
  what. A processing detail may now run to 2,000 characters, where 1,000
  cut off the end of what such a file has to say.

- **A sample stitched from several scan ranges shows where they meet.**
  With `composite_scan_streams` on, the spectrum of such a sample is one
  range after another with nothing rescaled between them, so the signal can
  step at a boundary and a peak's intensity is what its own range measured.
  The sum spectrum now draws each range in its own shade with a dotted line
  where two meet, each drawn up to that line along the baseline, so the
  signal is missing only over m/z that no range covers. The peak table has
  a segment column naming the range each peak came from; hovering the
  signal or a peak names it too, with its scan and microscan counts. The
  spectrum and peak-listing routes return the segments (`segments`, `runs`,
  and a `segment` per peak), null for every sample of one range.

### Fixed

- **Ion focus draws a sample that has no detected peaks.** Opening ion
  focus on a sample whose peak list is empty, such as a TOF file in which
  peak detection found nothing, failed with an unexpected error instead of
  drawing the sample's spectrum. The main isotope now takes its height from
  the spectrum, as it already did when no peak lay near it.

- **An Orbitrap-only read of another sample is refused as a request, not
  reported as a fault.** Per-scan centroids (`GET /api/samples/centroids`,
  the SDK's `get_centroids`) and a sample file's metadata
  (`GET /api/sample/files/{id}/metadata`) are read from an Orbitrap raw
  file. Asked of a TOF sample, or of one whose raw file is not kept, both
  answered 500 with an unexpected error, and every such request was
  reported to error monitoring. They now answer 422 before anything is
  read, naming the samples that have no raw file to read. A request for
  Orbitrap samples is answered as before.

- **Raw files no longer asks for the updates of instruments the user cannot
  open.** The instrument list includes, disabled, the instruments a user
  has no access to, and with all instruments shown Raw files joined the
  update channel of every one. The server refused those, and logged a
  warning for each refusal every time the list was opened. Raw files now
  joins only the instruments the user can open.

- **An Orbitrap acquisition that was never finished fails as one.** An
  acquisition that is aborted before it records a scan leaves a small raw
  file holding the instrument method and no index of scans. The reader
  could not open such a file and did not say why: the upload failed with
  "I/O error: Invalid argument (os error 22)" or with "unexpected end of
  file at offset 0x2700000026 (needed 4 bytes)", the offset another for
  every method, and each one was reported to error monitoring as a fault in
  Mascope. The file is now recognised by what it lacks, and the upload
  fails with "The acquisition was never finished: the file has no index of
  its scans, so nothing in it can be read.", as an empty acquisition does
  and without an error report. A file that is damaged or was cut short in
  transfer is still reported as before.

- **The metadata of a long Orbitrap acquisition can be downloaded.**
  `GET /api/sample/files/{id}/metadata` built its whole response, every
  centroid of every scan, before sending the first byte, and for a large file
  the request ended in a 502 on every attempt. The cause was not a proxy
  limit: encoding the finished body as JSON is one uninterrupted step, the
  server's supervisor asks each of its worker processes for a sign of life
  and stops one that has not answered within five seconds, and a worker in
  the middle of that step cannot answer. On the server where it was found a
  response of about 270 MB got through and one of about 290 MB never did,
  and a stopped worker takes the other requests it is serving with it. The
  response is now written one scan at a time: the first byte leaves in a
  fraction of a second, a 294 MB response that took 20 seconds where it was
  served at all takes 8, and the server holds one scan's centroids rather
  than 1.6 GB. It is the same JSON
  document, with the two members of `centroids_meta` in the order `data`,
  `time`, and it is sent without a `Content-Length`. A file that cannot be
  read is still answered with an error status. A read that fails part way
  leaves the JSON unclosed, so no parser takes it for a document without the
  missing scans, and the server logs why; the response itself still ends as
  a 200, so a client that saves the body without parsing it sees a success.

- **A Ctrl+C can no longer leave the File Agent hung.** Python raises an
  interrupt on the main thread at whichever instruction that thread has
  reached, and the agent's main thread spends its time in events and queues,
  which Python builds around a lock. An interrupt that landed in the instant
  after such a lock was taken, and before the code that releases it was
  under way, left the lock held: the agent logged "Shutdown requested by
  user." and then waited for its own lock for ever, deaf to any further
  Ctrl+C, until its window was closed. It was rare in use, and common enough
  in the agent's own console tests, whose interrupts fall just as the upload
  loop wakes, to hang a few runs in a hundred on Windows. While
  `Agent.run_until_complete()` runs on the main thread, interrupts are now
  counted instead of raised, and the agent acts on each itself between two
  of its waits, within a second or so and with no lock in hand. What the
  three of them do is unchanged: the first stops the agent and waits for the
  uploads under way, a second keeps it waiting, a third stops it without
  them. Python's own handling of Ctrl+C is put back when the agent returns;
  a handler a program has set itself and a process started with interrupts
  ignored are left as they are, and an agent run on any other thread
  replaces nothing. An interrupt that arrives while the agent asks the
  server about its credential at start now stops the agent as any other
  does, where it used to end the program with a traceback, and a credential
  the server refuses in that moment is logged and not asked about. Ctrl+C
  at the offer to pair the machine again still only declines the offer.

- **The demo bundle download survives a transfer that is cut short.** A
  download host that closed the connection early left `mascope demo fetch`
  with a short file and no error, so the first thing to notice was the
  archive's checksum: the demo stack, the end-to-end job and the
  reproducibility check failed with "Archive checksum mismatch" and a
  different wrong checksum each time. The download now counts what arrives
  against the length the server announced, and an attempt that falls short,
  stalls for 60 seconds or is refused for now (a server error, or a 429
  from a rate limit) is made again, up to five attempts with a growing
  pause between them. A server that says how long to stay away
  (`Retry-After`) is given that long where it is longer, up to 60 seconds.
  A retry asks only for the bytes still missing and appends them where the
  host honors a `Range` request, and starts the file over where it does
  not; when the attempts run out, the error says how many bytes of how many
  arrived, or what the server answered. The archive's checksum still
  decides: a file of the full length that fails it is downloaded once more
  from the start, with a warning, and a second mismatch is reported as
  before.

- **Re-processing no longer clears the samples of a file whose ionization
  mode was deleted, on a server that binds files by their acquisition
  method.** A file with no mode's token in its name is re-processed under
  the modes its samples have, and one with no such modes is refused
  untouched. With `backend.method_binding = "route"` it was sent on to the
  pipeline instead, for its acquisition method to bind, on the reading that
  a file with no modes to keep is a parked file with no samples. A file
  whose mode was deleted since says the same - its samples are still there,
  with no mode - and so does one whose samples could not be read, and a run
  clears a file's samples and resets its calibration before the method is
  asked: where the method could not place the file, it parked with its
  samples gone. Only a file with no samples is left to the method unasked
  now. For one that has samples no mode binds, re-processing asks the
  file's acquisition method first, as the pipeline asks it, just before it
  starts on that file: a file the method binds is rebuilt under the
  chemistry its method was seen running, and one it declines is left as it
  is, with the method's own reason and remedy. So is one whose samples
  could not be read, or whose method could not be asked. The method is
  asked that late because the files ahead of it in the selection can change
  its answer as they are bound, and the files are taken in the order the
  request lists them. A method that stops binding a file between that
  question and the file's run parks it with its samples cleared, as a token
  changed while the selection waits does. Servers that do not route on
  method bindings, the default, were not affected.

- **Processing one file on request no longer clears the samples of a file
  whose ionization mode was deleted.** `POST /api/sample/files/{id}/process`
  processes a file with no mode's token in its name under the modes its
  samples have. A file whose samples no longer give those modes - a mode
  deleted since leaves them with none - was started with no modes at all,
  as a parked file with no samples is, and a run clears a file's samples
  before it binds the file: nothing bound this one, so it parked as needing
  a chemistry with its samples gone. Unlike re-processing, that happened
  whether or not the server routes on method bindings. The request is now
  refused (422) before anything of the file is claimed or cleared, with a
  reason that says the modes its samples were made under no longer bind it,
  and choosing its chemistry in Raw files rebuilds it. On a server that
  routes on method bindings (`backend.method_binding = "route"`), the
  file's acquisition method is asked first, as the run asks it: a file the
  method binds is started, and rebuilt under the chemistry its method was
  seen running, and one it declines is refused with the method's own reason
  and remedy. A file with no samples is started as before, and samples that
  cannot be read fail the request. A file with samples whose name matches
  tokens ambiguously - two modes of one polarity, say, after a token was
  added - lost them the same way, since its run parks it on its name, and
  is refused the same way with what the tokens matched, whether or not the
  server routes on method bindings. The route is reached only with a
  signed-in session, and the web app does not call it: Re-process in Raw
  files goes through re-processing.

- **A processing run that cannot bind a file no longer clears its samples
  first.** A run removed the samples an earlier run had made for a file,
  and reset the m/z calibration of a file given a chemistry in Raw files,
  before it bound the file, so a file it then bound to nothing parked as
  needing a chemistry with its samples gone. The checks in front of
  re-processing and of processing a file on request refuse such files, but
  a run starts after them, once the files ahead of it are done, and a mode
  chosen for the file can be deleted, or a token changed, in that time. A
  run now binds the file first. One that parks it leaves it its samples and
  the calibration they were matched on, and its status, still "Needs a
  chemistry", says the samples are an earlier run's; one that binds it
  clears what an earlier run left, and resets the calibration, before it
  makes any sample, on every attempt as before (the reset once per run).
  Samples an earlier attempt of the same run made before it failed are its
  own, not an earlier run's, and a retry that parks the file clears them,
  as before. Re-processing still clears a file before its run, so a file it
  parks has no samples. Raw files and the digest of files that need a chemistry now
  say such a file was not processed, rather than that it has no samples.

- **A re-processing report no longer repeats an internal error's text.**
  Where an unexpected error stopped a file - reading its acquisition record
  or the modes its samples have, resolving its name's tokens, or claiming
  and clearing it before its run - the report named the file with the
  error's own words, which for a database error can be the statement and
  its values. The report now says what failed and that the file was left as
  it is, or names the kind of failure in the words a failed file's status
  uses. What the error said is in the server's log.

- **Exporting a sample's peaks per scan no longer refuses a stitched
  file.** With `composite_scan_streams` on, a file that opens with a
  reagent scan was refused with "Re-run peak detection", which did not
  help: the export compared the file's scans, read as one polarity, with
  the scans its peak data holds per experiment, and the two differ by that
  first scan. The export now reads the scans the way the peak data holds
  them.

- **An m/z calibration applied while a file's peaks are detected moves the
  peaks it should.** A detection places a file's peaks by the calibration
  the file records when it begins, and writes them when it ends. A
  calibration applied to the file in between, by hand while its peaks were
  rebuilt or re-processed, recorded the new calibration and left the
  detected peaks on the old one, so every later read and match of the file
  was off by the difference. An apply now waits for a detection of the file
  in progress, and a detection for an apply, so the peaks always sit on the
  calibration the file records. Where the detection runs in another process
  and takes longer than five minutes, the apply fails without changing
  anything, and the calibration can be applied again once the peaks are in.

- **The calibration dialog's headings show on the light theme.**
  "Calibration Settings" and "Calibration Results" were white on the white
  dialog, and its borders the dark theme's grey: both read colours the app
  does not define, and fell back to fixed ones. They now follow the theme.

- **The calibration dialog stops waiting on a fit that found no
  calibrants.** Such a fit ends in a warning, "No calibration peaks found",
  and has no calibrants to list; the dialog showed the warning and kept a
  spinner turning below it as though the fit were still running. It now
  shows the warning alone.

- **The calibration dialog shows no earlier sample's fit.** Opened on one
  sample after another, or with another sample picked in a batch, it
  showed the fit of the one before under the new sample's name until the
  new fit started, which waits on fetching that sample's settings; if the
  fetch failed, it stayed. It now shows no fit until the sample's own.

- **The composition search no longer fails on a sample with no ionization
  mode.** Opening a sample in the Sample tab reads the mechanisms of its
  ionization mode for the peak search, and that read assumed every sample has
  a mode the browser holds. One that does not - its mode has been deleted,
  or it is an MS2 sample filed without a chemistry - threw an error in the
  pane instead. Such a sample now simply has no mechanisms to search under:
  the search waits until some are picked in the pane, rather than being sent
  with none and refused.

- **A mode can be renamed when another mode's batches only end in its
  name.** Changing an ionization mode is refused while acquisition batches
  are named for it, and that check took any acquisition batch whose name
  contained the mode's name followed by "acquisition": a mode named `A` was
  held back by the batches of a mode named `BA`, and a mode named `MS2` by
  every batch of MS2 samples filed without a chemistry
  (`<date> MS2 acquisition (no chemistry)`). It now reads a batch's whole
  name, `<date> <mode name> acquisition`.

## [1.11.0] - 2026.10.09

### Added

- **The File Agent sends a file's acquisition record with its upload.** A
  program that controls the instrument can leave a JSON document beside
  each file it acquires, `<file>.mascope.json`, saying which step of which
  run the file belongs to, in which mode, and under which chemistry. The
  agent sends it with the upload, together with the file's SHA-256, to a
  server that announces it keeps them. A record never costs a file
  its upload: one the agent cannot use is left behind with a warning, an
  upload refused together with its record is made again without it, and a
  file set aside in `failed_uploads` has its record copied with it. The
  agent now asks the server what it can do once for all its parts and
  again after an hour, so a server updated under a running agent is
  noticed without a restart, by the uploads and by the following of what
  became of each file alike; and an answer that asks for another try, a
  rate limit above all, is no longer taken for a server that can do
  nothing new (`docs/dev/acquisition_sidecar.md`).

- **The server keeps an upload's acquisition record, and binds the file by
  the chemistry it names.** A record sent with an upload is stored on the
  sample file, with its four identifiers - the acquisition, the step, the
  sequence run and the installation - as indexed columns, so every file of
  a run is one query. Where the record names the file's chemistry as the
  token of an ionization mode, the file is bound to that mode before its
  name is read: rung 0, "declared", of the binding ladder. A file bound
  this way reads "Bound to ... by its acquisition record." in Raw files; a
  record naming a token no mode has leaves the file to be bound by its name
  as before, with a status that says what the record named. Re-processing
  asks the record again before the name, and before anything of the file is
  cleared, so the files that waited for a token are bound by their records
  once a mode has it. The file's
  SHA-256, sent the same way, is checked against the
  bytes received and recorded when they have it. The identifiers and the
  hash are in the spreadsheet export's samples sheet. A record that cannot
  be kept is refused when the upload is created, so the agent can say why
  and send the file without it; nothing after that costs a file its place
  on the server. A reverse proxy of a site's own in front of Mascope has
  to let a request header line of 32 KB through on the upload path
  (`docs/hosting.md`); where it does not, files still arrive, without
  their records (`docs/dev/acquisition_sidecar.md`).

- **`mascope_sdk.acquisition` defines the acquisition record,
  `mascope-acquisition/1`.** `AcquisitionRecord` is the model, `parse()`
  and `dump()` read and write the document, and `read_sidecar()` finds a
  data file's. Four UUIDs are the record - the installation, the sequence
  run, the step and the acquisition - and everything else is optional;
  fields the schema does not name are kept. A record is read as strictly
  as it ever will be, since a document read today is a record for good: an
  identifier in the UUID's own spelling, a time as an RFC 3339 date-time
  with its offset, no `NaN` or `Infinity`, no key twice, 32 levels of
  nesting at most. The SDK depends on pydantic from this version on.

- **A file whose name carries no ionization mode token can now be bound by its
  acquisition method**, instead of parking for somebody to pick a chemistry.
  Mascope has been recording which chemistry each acquisition method has been
  seen running since v1.10.0; this is the first thing that reads those records
  back. Off by default - set `method_binding = "route"` in the server's
  `[backend]` config to switch it on.

  It can only ever affect a file that parks today. The rung sits **below** the
  filename token, so a file a token names is bound exactly as it was, and six
  guards hold it back otherwise: a method whose reported name never varies
  recognises nothing, a file whose scans were not recorded has nothing to be
  recognised by, a method seen running more than one chemistry does not say
  which, and a chemistry that has been deleted, that belongs to another
  instrument, or whose polarity has been edited since is not an answer. A file
  the method cannot place still parks, and its status now says what the token
  and the method each failed to tell, with what to do about it - which differs:
  choosing a chemistry for one file is enough where the method has simply not
  been seen before, while an instrument that reports the same method name for
  every acquisition cannot be recognised at all and needs a filename token.

  Re-processing the files already parked is how a site picks up the ones it has
  been collecting, so that path reaches the rung too: select them in Raw files
  and press Re-process.

  Samples bound this way record it: the Raw files status reads "Bound to ... by
  its acquisition method", and each sample names the method record that bound
  it, so what the rung did is a query rather than a guess.

- **A report of what the acquisition methods would route, and where a file name
  says otherwise**: `db script run report_method_binding_disagreements`. For
  every method record it reads a bounded number of the newest files of that
  method and answers two questions about each - what its name binds it to
  today, and what its method would bind it to - using the same code the
  pipeline uses for both, so the report cannot drift from what would actually
  happen. It writes nothing, and says so to the runner, which therefore takes
  no pre-script database dump before it - a restore point for a change it
  cannot make, on every reading, was the one cost of reading it often.

  Read it before switching `method_binding` to `"route"`, and before deciding a
  method record is right. It names the files no token names, which are the only
  ones the rung binds; the records whose files are named for another chemistry,
  saying whether that is a second record for one chemistry or a genuinely
  different one; the records waiting for enough files to agree before they
  follow a move; and the records held back by a guard, with the sentence a
  parked file of each would carry.

- **Every acquisition sample a file is split into now records how its chemistry
  was decided**: which rung of the routing ladder bound it. Today that is a
  filename token or a person's choice, which are the rungs that route; a
  declaration and the acquisition method are recorded by the rungs that read
  them, which are still being built, so their absence is not missing data.
  Until now this could only be reconstructed afterwards, by re-running the
  token rule over stored file names, which cannot say which acquisition method
  a given file would have been routed by because part of that identity is read
  from the file itself.

  Samples processed before this record nothing, and are deliberately left that
  way: the rung is a decision, not a fact a raw file holds, so it is never
  filled in after the event. Re-processing a file under the modes its own
  samples held carries their rung forward unchanged for the same reason -
  copying a decision forward is nobody's decision. Editing a sample's
  ionization mode by hand clears the rung, since what is recorded is how
  automatic processing routed a file and an edited sample is no longer that.
  Nothing about how a file is routed changes.

  One side effect worth knowing if you compare numbers across the release:
  re-processing a file under the modes its own samples held no longer counts
  as an observation of what its acquisition method runs. It did before, and it
  was counted as though a person had vouched for it. The observation was
  already recorded when that mode was first matched or chosen, so nothing is
  lost, but the observation counts on an acquisition method will grow more
  slowly than they did.

- **A batch's *Batch data* spreadsheet can be traced back to what produced
  it.** Every row now carries the ids of the records behind it - the sample
  item and sample file on *Samples*, the target compound and ion on the match
  sheets - and *Samples* gains each sample's acquisition context: its UTC time,
  instrument and instrument type, method file, polarity, m/z range, the
  ionization mode it was processed under, its instrument function, and its m/z
  calibration - the status, whether it is verified, and the post-fit error in
  ppm. The *Batch* sheet adds the dataset, batch and target collection ids and
  names every instrument and method file in the batch, and a new last sheet,
  *Provenance*, names the deployment and the Mascope, match-score and
  peak-assignment engine versions that wrote the file, and the records it was
  built from. Everything is appended: the sheets, columns and rows of earlier
  exports keep their names and their places. Both *Peak data* CSVs, of a batch
  and of a sample, gain `sample_batch_id` and `dataset_id` columns, last.

- **Each deployment has an id, named in the provenance of what it exports.**
  The backend generates it on its first start and keeps it with the data, in
  `deployment.json` at the root of the env's filestore, so updates and a
  restore from backup keep it, while `mascope env sync` and the demo bundle
  leave it behind, so a copy of the data keeps or generates an id of its own.
  `[backend] deployment_id` names a deployment explicitly (`docs/maintaining.md`,
  *Deployment identity*). Signed-in users and API tokens read the id, with the
  versions the server runs, from `GET /api/provenance`.

- **The SDK's loaders record which deployment and build served their data.**
  The frames `load_peaks`, `load_peak_timeseries`, `load_peaks_by_stage`,
  `load_batch_ledger` and `load_assignments` return carry the server's
  provenance on `df.attrs["provenance"]`, and `MascopeClient.provenance()`
  reads it directly. A server that predates it returns its frames without the
  attribute, and the load succeeds as before.

- **A setting for Orbitrap methods that measure a sample as several scan
  ranges - off, and not yet for production.** Mascope averages every MS1
  scan of a polarity into one spectrum and one peak list. A method that runs
  more than one experiment in a polarity - several scan ranges of one
  chemistry, or a short scan while the source settles and then the
  measurement - has them pooled, and each ion is divided by the scans of all
  of them, so an ion only one experiment measures reads too low. With
  `composite_scan_streams = true` in the server's `[backend]` config, the
  file converter detects such a file's peaks per experiment, each over its
  own scans.

  It is built in steps, which is why it is off and should stay off on a
  production server. Detection stitches the experiments' ranges: from their
  scan ranges and microscans alone it decides which experiment owns each
  m/z of the one spectrum they make, marks every peak with whether it
  belongs to that spectrum, and records the map and what two experiments
  read of the ions both measure beside the peaks. Such a file gets one
  sample per polarity, and whatever reads that sample's peaks - the m/z
  calibration, the matching, the peak listing, the batch exports, a peak
  asked for by m/z - reads the stitched spectrum: one reading of each m/z,
  from the experiment that owns it, averaged over that experiment's own
  scans and not over the scans of every experiment. The sample's spectrum
  and the profile behind an ion's match view show that same stitched
  spectrum, each experiment's range averaged over its own scans, so a
  listed peak sits on the profile it was detected in. The readings the
  other experiments made of the same ions, and a peak detected only by an
  experiment that does not own its m/z, stay in the store for what reads
  the overlap. What follows before the setting is for production: the m/z
  calibration and the instrument functions per experiment, assignment and
  the views by experiment, and a hand-made sample's experiment.
  The setting will be announced again when they are in.

  A file with one experiment in each polarity, which is nearly every file, is
  processed exactly as before whichever way this is set. So is a file whose
  method only runs the same experiment again in a polarity, the same scan at
  the same microscans and AGC target: there is nothing in it to tell apart,
  and its runs are averaged together as they always were. A file already
  converted keeps what was decided for it then: rebuilding a store, as
  Mascope does when it finds one out of date, goes by that decision and
  never by this setting.

- **The File Agent is also a Python library, `mascope-file-agent` on PyPI.** A
  program that already runs on the instrument computer can have the uploads in
  its own process instead of a second program beside it: it builds an `Agent`
  from the settings of a File Agent `config.toml`, says who the process is
  with `identity()`, and calls `start()`; `stop()` ends it, with a deadline if
  one is given. `Agent.on_ready()` adds a step that is called with each
  complete file before it is uploaded. The library is versioned by date, as
  the SDK is, and everything exported from `mascope_file_agent` is its public
  API (`docs/dev/developer_guide.md`, *The File Agent as a library*).

  The Windows program is built from the same code, and its installer, its
  configuration and its guided setup are as they were.

- **A table for the scan streams of a file.** Migration `5a0e9de94ed9`
  adds `acquisition_stream` - one row per experiment of a file, and one for
  the spectrum the experiments of a polarity are stitched into, with the
  map that stitched them - and a nullable `sample_item.stream_id`, the
  stream a sample reads. They belong to the per-experiment processing
  above. Every existing sample keeps an empty `stream_id`, which means what
  a sample has always meant: it spans every MS1 scan of its polarity.

- **Every file's scan streams are now rows, and a sample points at the one
  it reads.** When a raw Orbitrap file is processed, each experiment of its
  acquisition method gets a row in `acquisition_stream`, read from the file
  as it is then, and where the experiments of a polarity were detected
  apart and stitched, so does the spectrum they make, with its map. A
  sample made from the file points at that spectrum's row, or at the one
  experiment of its polarity; a sample of a polarity pooled from several
  experiments, or of a file with no census, points at nothing, as every
  sample did before. A copy points at what its source pointed at, and a
  sample moved to another file or polarity by hand points at nothing again.
  A file's processing detail says which polarities are stitched, where it
  said they were pooled, and names a stream the file no longer holds but a
  sample still reads, which is kept for it. A sample of a stitched polarity
  reads the stitched spectrum's peaks, the composite its stream names;
  reading by a single stream is still to come.

### Changed

- **The File Agent names the files it leaves behind when it is stopped.**
  Stopped with Ctrl+C it waits, as before, for every upload it has handed to a
  worker, retries included. A file that had appeared but had not got that far -
  still being written, or still waiting to be left alone - has always been
  dropped at that point without a word; the log now names each one and says
  how to have it uploaded. A second Ctrl+C during the wait used to print a
  traceback and go on waiting, and nothing short of closing the window ended
  it: the agent now logs that it is still waiting, and a third Ctrl+C stops it
  without those uploads and names them. An error that ends an upload worker's
  turn at a file unexpectedly is logged as well, where it used to vanish. An
  agent run from source rather than from the installer reports the library's
  version instead of `dev`.

- **The demo dataset is now bundle v1.3.1**
  ([10.5281/zenodo.23187550](https://doi.org/10.5281/zenodo.23187550)), rebuilt
  now that the averaged Orbitrap profile counts every scan out to the ends of
  its range (under Fixed), so its goldens match what the pipeline produces.
  Same 161 acquisitions and the same reference data. Of the 42,521 golden
  peaks two change height, by 1.9% and by 0.3%, and one its match score;
  every peak's m/z is unchanged to the last digit. `mascope demo` picks it up
  by default, and 1.3.0 stays registered so a pinned run still resolves.

- **Orbitrap spectra now show the signal the instrument measured.** The
  sample spectrum and the Match tab's per-isotope spectra drew the profile as
  one Gaussian per detected peak, built from the peak's position, height and
  resolution, and the spectrum endpoints handed the same drawing to the SDK's
  `get_spectrum` and `get_spectra`. A drawing like that can only show what it
  was built from: a shoulder, an asymmetry, a flat top or an unresolved
  neighbour disappeared from it, so zooming into a peak to judge whether it is
  one ion or two showed a picture that could only ever show one. They now all
  show the measured averaged profile, the same signal the instrument-function
  fit and the peak heights are read from.

  The drawing existed because the measured profile used to sit a few ppm off
  its own peaks. Since the reader moved to opentfraw 2.0.0 it sits on them to
  about a tenth of a ppm, invisible against peaks 4-8 ppm wide. Peaks now look
  more angular, since a raw file keeps about three points across a peak's
  width - but the drawing had no more than that either; it looked smooth
  because every peak in it was symmetric with a point exactly on its top.
  Wherever the points land far enough apart on screen to tell apart - in the
  Match tab's narrow windows usually from the start, in the Sample tab once
  zoomed in - the spectra now dot the points the instrument recorded, so how
  few there are is shown rather than hidden. TOF spectra always showed the
  measured signal, and get the same dots.

  The drawings were cached in each sample file's directory as
  `sum_signal*_recon.zarr`. Nothing reads them any more, and
  `delete-stale-sum-signal` deletes them (see *Fixed*).

- **A method binding now follows the mode its method's files actually use.** A
  binding records which chemistry an acquisition method has been seen running,
  and it was written once: while the chemistry held, nothing moved it. The
  first fleet measurement showed the cost. A site that cannot edit a mode
  already in use makes a second mode for the same reagent, its files bind to
  the new one, and the binding goes on naming the retired one - with nothing
  on it looking wrong, because the two modes are the same chemistry and
  chemistry is what it checks. A binding now also records the mode its newest
  files name, and moves to it once the last three agree. One re-bound file, or
  an afternoon of them, moves nothing; a method in daily use moves within a
  day. Still nothing routes on a binding, so no file is routed differently by
  this, and no sample already processed is re-bound.

  Operators: re-run `mascope prod db script run backfill_method_bindings`
  after upgrading, so the bindings learned since the last release are moved by
  the same rule over the whole history. It merges, and running it twice
  changes nothing.

- **Error monitoring groups a warning by where it was logged, not by what it
  says.** A warning or error logged without an exception was grouped by its
  text, and most such lines name the file, batch or id they are about, so the
  same problem opened an issue - and an alert - for every file it reached.
  They now group by the line of code that logged them. Some keep an issue per
  thing on purpose: the m/z drift warning, one per instrument; the error for a
  file auto-processing gave up on, one per status code; and a file-converter
  worker that is dead for good, one per worker. A peak store still stale after
  its rebuild is now one issue, where its error's scan counts had split it
  close to one per file. An exception event now shows the line it was logged
  with as the event's message, beside the exception, rather than under
  additional data; how it groups is unchanged.

  Operators: every issue for a warning or error logged without an exception
  is regrouped once, the pinned ones above included, and so is the
  still-stale peak store warning. Existing issues stop receiving events and
  each problem opens one new issue under its new grouping, so expect a burst
  of new issues after upgrading; the old ones can be resolved.
  Because a warning is now grouped by the line of code that logs it, an
  upgrade that changes the code around that line can open a new issue for the
  same warning, and servers on different versions can report it as separate
  issues.

- **A file's scan streams now follow the experiments of its acquisition
  method.** The census Mascope takes of every Orbitrap file - what
  `mascope file scans` prints, what a file's `.props` holds as `scan_streams`,
  and the sentence in a file's processing detail when one polarity holds more
  than one stream - grouped scans by what their scan filter says: polarity,
  scan range, scan mode, resolution. A method can define two experiments no
  filter tells apart: a short one at one microscan while the source settles
  and the measurement itself at ten, or the same scan defined again later in
  the run. Those were listed as one stream. Every scan records the experiment
  that produced it, as its scan event, and the census now groups MS1 scans by
  it, so each experiment is listed on its own, with its own scan count, time
  span and acquisition parameters. Where two experiments share a filter, the
  stream's name ends with the event (`... R=120000 event=2`).

  Nothing is processed differently: peak detection still pools every MS1 scan
  of a polarity, and the census still only says so. A file with one experiment
  per filter - nearly every file - is listed exactly as before, and so is one
  acquired with no method loaded, which records no scan event. No file is
  routed differently either: what a method binding knows a method by is what
  its scans measured, which this does not change.

  A stream's name is its name in its own file. The same experiment is named
  by its filter alone in a run that stopped before that filter came round
  again, so compare experiments between files by what they measured and their
  scan event, which `mascope file scans --json` gives for each stream as
  `signature_key`, `scan_segment` and `scan_event`.

### Fixed

- **The File Agent's setup says where "Pair an agent" is.** Its pairing
  step said to click a profile icon to open the sidebar, and the web app
  has neither: the button is in the Home menu (house icon, top-left), on
  the Settings tab, under API Access Tokens, where the user guide puts it.
- **Signing in no longer fails the uploads you still have queued.** Every
  sign-in of an editor or higher replaced the user's file-converter token,
  while each upload of theirs waiting for the converter carried the token it
  was uploaded with: a second tab, another device or a session that expired
  mid-upload made the converter fail every queued file with "Token validation
  failed" and quarantine it. A sign-in now keeps a token that is still valid,
  mints one only where the user holds none that is valid, and within 30 days
  of a token's end mints a new one beside it so that nothing queued lapses
  with it. An upload does the same for the token it is handed, so a script
  or an agent uploading on a person's token is not refused when that token
  nears its end between the owner's sign-ins, and a machine account's own
  token - instrument agents were never affected by the sign-in, since their
  machine accounts do not sign in - is renewed the same way instead of
  lapsing once a year. A guest's upload is refused as before; a mint
  removes only tokens past their lifetime, so two uploads minting at once
  leave each other's token standing.
- **A file the converter fails on leaves no sample directory behind.** The
  converter makes a file's sample directory first and its database record
  last, with the instrument functions and the peak detection between them,
  and only a failure of the record itself removed the directory. A failure
  earlier - the instrument functions refused for a credential the server no
  longer accepted, on a thousand queued files at once - left every directory
  in the filestore with no record pointing at it. Uploading the file again
  then met the directory, and the removal of it through the server that
  follows was refused in turn, so the upload ended in a failed delete (and
  that removal needs the instrument workspace's admin where the upload needs
  its editor). The directory now goes with every failure before the record,
  and stays with the record that points at it whatever fails after. A
  record the server already holds when the converter posts it - its answer
  lost on the way, or a record an earlier run left without a directory - is
  read as the record made, and the directory kept for it; the second case,
  a record that was sitting there without its directory, is logged as a
  warning.

- **A file's m/z calibration no longer depends on the server that calibrates
  it.** Where two ions of a calibration collection match the same peak - the
  main line of one calibrant that is also a minor isotope line of another, as
  with a labelled reagent beside its unlabelled compound - the calibration
  kept the reading of whichever ion had the lower id, and dropped the peak if
  that was the minor reading. The ids are generated at random by each
  database, so the same file was calibrated on different peaks from one
  server to the next, or after its collection was imported again: with a
  15N-nitrate collection either on the reagent base peak alone or on two
  weaker ions, which put every peak of the file 0.14 to 0.55 ppm apart. A
  peak is now read as the line with the highest relative abundance among its
  matches, so every main line found is a calibrant, on every server. Where
  the calibrants of a collection share no lines nothing changes: of 148
  samples from seven sites that have a calibration collection, the eight on a
  15N-nitrate collection moved, by up to 0.5 ppm, and two databases that used
  to disagree on those eight now agree on all 148. A sample already
  calibrated keeps its calibration until it is calibrated again. (#2144)

- **Calibrants that disagree are no longer chosen between by rounding.** An
  Orbitrap fit needs one calibrant, and one calibrant fits itself exactly. So
  when the calibrants of a file disagreed by more than the tolerance, each of
  them was a perfect fit, and the one kept was decided by what rounding left
  of its residual: on the same peaks a fraction of a ppm apart it could be
  the other one, 14 ppm away in the file this was found on. Where rounding
  left nothing to choose by, three such calibrants gave the one furthest
  from the other two. The one kept is now the one closest to its theoretical
  mass before the fit - the smallest correction, since a match that needs a
  large one is more likely a neighbouring peak than the calibrant.

- **A calibration point's match score is its own.** The match score,
  abundance error and relative intensity reported for a calibration point
  were computed against another point's reference isotope whenever an
  isotope of the collection listed before it had found no peak, and came out
  as zero for the last ones: about seven in ten of the points in the same
  148 samples. By default the score does not decide which calibrants are
  used, so no calibration changes; a minimum match score set in the
  calibration dialog now filters on the real value.

- **A Ctrl+C that reaches the File Agent between two looks at its upload
  queue is handled like any other.** On the Python the agent runs on, an
  interrupt that arrived in that instant went past the handling written
  around the loop, so once in a great while the agent ended with a traceback
  where "Shutdown requested by user." belongs. The uploads under way were
  waited for all the same. The wait for a pairing to be approved had the
  same flaw, rarer still, and is mended the same way.

- **The File Agent no longer stops when a new file is gone before its
  upload.** A file deleted or renamed in the seconds between appearing in the
  watched folder and being uploaded ended the agent's upload loop and, with
  it, the agent: nothing was uploaded from then on until somebody started it
  again, and the only trace was an "Unexpected error in the upload loop" in
  its log. It now logs a warning that names the file and carries on. A file
  gone within the second the agent gives a new file to settle is one warning
  line as well, where it was an "Unexpected error handling filesystem
  event" with a traceback. A file the agent cannot look at when its turn
  comes - a network folder that dropped out for a moment, a file something
  holds locked - is not taken for gone: it keeps its place and is uploaded
  once it can be read.

  A file renamed to a name the agent watches for is uploaded under that
  name. One renamed to a name it does not watch for, `x.raw` to `x.raw.bak`
  say, is left alone. The agent used to take up the new name, refuse it for
  its extension, log that it had given up on the file and copy it into
  `failed_uploads`, and it did so whenever a watched file was renamed that
  way, one it had already uploaded included.

- **The File Agent's installer now carries the licences of the open-source
  software in the program.** The program is assembled from some thirty
  open-source Python packages and the Python interpreter, and most of their
  licences make their text a condition of passing the software on. The
  installer installed the exe alone, and the exe holds almost none of that
  text. It now puts `THIRD_PARTY_NOTICES.txt` beside the program, in
  `%LocalAppData%\Programs\Mascope File Agent`, with the licence of each
  package, of the interpreter and of the libraries built into it, generated
  from the build environment as the server image's notices are, and Mascope's
  own `LICENSE.txt` and `NOTICE.txt` with it.

- **The averaged Orbitrap profile sits on its peaks when the calibration moves
  between scans.** Every scan is written out on its own calibration, and when
  the lock mass engages part-way through a file, or its correction wanders
  from scan to scan, those calibrations differ by up to a few ppm. The averaged
  profile was written on one scan's calibration and then fitted to the peaks,
  and the fit could not see the difference: on three such files the profile
  sat 0.6, 1.2 and 2.6 ppm off its peaks, a good part of a peak's width at low
  m/z. It is now written on the mean of the scans' calibrations, which is
  where the peaks themselves sit, and nothing is fitted. The fit was there for
  a reader that left the profile a few ppm off its peaks, which opentfraw 2.0.0
  no longer does, and on files with a steady calibration it added a little
  offset of its own. Over the demo dataset and an internal corpus of production
  acquisitions the profile's peaks now sit a median 0.04-0.05 ppm from the
  peak list, against 0.07-0.08 before, and on the three files above 0.03-0.08.

  Peak positions are unchanged. A peak's height is read off the profile's apex
  where that lies within 3 ppm of the peak, so on files whose calibration
  moves some heights change by a few percent. On the demo dataset 18 of its
  310,095 peaks change height, none above S:N 9. A profile cached by the old
  averaging is not served again; it is averaged anew on first view.

- **The averaged Orbitrap profile sits on its peaks on long acquisitions
  too.** A peak in the peak list is the average of its ion over the scans the
  ion was in, weighted by its intensity in each, so an ion that comes and goes
  sits on the calibration of its own scans and not on the mean of them all.
  Where the calibration drifts over a long acquisition, or the scans alternate
  between mass ranges, no one calibration puts every peak of the profile under
  its peak: on an acquisition of 1,486 scans whose calibration drifted by
  2.6 ppm the profile sat a median 0.33 ppm off its strong peaks, and on one
  alternating between two mass ranges 0.28 ppm. Each peak of the profile is now
  written on the mean of the scans' calibrations weighted the way its peak is,
  and moved as a whole, so its width does not change. Those two acquisitions
  now read 0.07 and 0.02 ppm, and over the 22 drifting acquisitions of an
  internal corpus the ninth decile goes from 0.25 ppm to 0.07. Weak peaks,
  often in a few scans only, gain the most: on files whose lock mass engaged
  part-way, the share of all peaks with a profile peak within 3 ppm rises
  from 94.6% to over 99%. Files with a steady calibration read as before,
  0.053 ppm over the demo dataset.

  Peak positions are unchanged. Of the demo dataset's 310,095 peaks one
  changes height, below S:N 9, and of the corpus's 466,478 peaks 1,293 do,
  ten of them at S:N 9 or above. A profile cached by the old averaging is not
  served again; it is averaged anew on first view.

- **The averaged Orbitrap profile counts every scan out to the ends of its
  range, and its baseline no longer moves with the calibration.** Two
  corrections to how a file's scans are averaged into the profile the spectra
  draw and the instrument-function fit reads.

  A scan is added to the profile over the range of signal it stored, and at
  the first and the last sample of that range it could be left out. It was
  for 376 of the 1,288 such samples in the demo dataset, about half of those
  another scan sampled too, and for 15% of those in an internal corpus. That
  is two samples per scan, usually on the outer skirt of a peak, a median
  4e-7 of an acquisition's signal. It shows where several scans begin on the
  flank of one peak: in a 12-scan acquisition three samples of one flank read
  16 to 39% low, and its fitted resolution coefficient moves by 3.2% with
  them back in.

  The profile drops to zero between clusters of peaks, and where a cluster
  ends was judged on the m/z axis. With each peak of the profile written on a
  calibration of its own, that moved the boundaries as the calibration
  drifted: 2% of them over 22 drifting acquisitions, seven of those falling
  between neighbouring samples with nothing missing in between. They are now
  read off the frequency bins the scans stored signal in, which no
  calibration moves. And where two clusters lie under 4 ppm apart, which
  takes bins finer than 1 ppm, one zero now goes midway between them, where
  two used to pass each other or land among the next cluster's samples.

  Files with a steady calibration read as before. Over the demo dataset the
  profile sits 0.053 ppm from its strong peaks as it did, one of 310,095
  peaks changes height, by 1.9% at S:N 4, and the resolution coefficient
  moves by less than a part in a billion. Of the corpus's 473,670 peaks 106 change
  height, eight of them at S:N 9 or above, by 0.19% at most. Peak positions
  are unchanged. A profile cached by the old averaging is not served again;
  it is averaged anew on first view.

- **A raw Orbitrap file's cached profile no longer outlives the reader that
  averaged it.** Sum signals are cached per time window and polarity, and
  nothing in the cache said which reader computed them, so a file processed
  before 1.10.1 went on serving the profile reader 1.4.0 averaged on the old
  grid - to the instrument-function fit, and to peak detection when it was
  re-run. With the spectra now drawing that profile, it would also have shown
  up a little off its own peaks. A raw Orbitrap file's cache is now named
  after its reader, the reader's version and the averaging generation, as in
  `sum_signal.otf2.0.0-g5.zarr`, and is recomputed when any of them changes;
  the first view of each sample after the upgrade averages it again. TOF and
  zarr files keep their caches.

  A raw Orbitrap file's full sum signal, averaged after the file was
  calibrated, is now put on the calibrated m/z axis like a filtered window.
  It used to come out on the acquisition axis, a calibration factor off the
  file's peaks, which a reset and recalibration then carried forward; that
  only happened after a manual cache clear, and the new cache names would have
  made it happen to every calibrated file at once.

  Operators: the caches left behind are never read again. Reclaim the space
  with `python -m mascope_backend.db.admin.filestore delete-stale-sum-signal`,
  which deletes them from raw Orbitrap files only. The existing
  `delete-sum-signal` is not a substitute: it also deletes a TOF file's full
  sum signal, which carries its calibrated m/z axis.

- **An Orbitrap file kept without its raw file no longer shows its spectra one
  calibration off its own peaks.** Such a file - an `orbi_zarr` file, the way
  Orbitrap acquisitions were stored before Mascope read raw files directly -
  holds its signal as a stored array, and applying a calibration rescales that
  array in place along with the file's peaks and cached spectra. A spectrum
  averaged over a time window or one polarity after the file was calibrated
  then got the calibration factor a second time, so the sample spectrum, the
  Match tab's per-isotope spectra, a sample file's spectrum over a time range,
  and the SDK's `get_spectrum` and `get_spectra` sat as far off the file's
  peaks as the calibration had moved them - and stayed off through every later
  recalibration and reset. They now keep the stored signal's axis. The peaks,
  their timeseries and the file's full spectrum were never affected, and
  neither were raw Orbitrap and TOF files.

  Operators: none of the deployments we know of holds a calibrated `orbi_zarr`
  file. Should yours hold one, the spectra cached since it was calibrated stay
  off until deleted: remove that file's `sum_signal_*.zarr` stores and they
  are averaged again on the next view.

- **The sample browser's assignment status column explains itself in help mode
  again.** Its header card had no snippet behind it, so the popover showed its
  title and the "Learn more" link alone; the card now reads what each badge
  colour means and what its tooltip adds. The manual's own paragraph on the
  badge was the same text written twice, and is now the shared snippet.
- **A large composition search no longer cuts the server's live updates, or
  loses its own results.** The search sent everything it found inside the
  notification that announced it - every candidate with its whole isotope
  pattern, about 14 MB for a peak with a couple of thousand candidates. Every
  notification is published to every backend process through Redis, which
  disconnects a listener that far behind, so each such search knocked the
  backend's live updates off Redis for a moment: whatever was in flight was
  lost, the search's own results often among it, and the search pane was left
  loading. The notification now only says the search is done, and the pane
  fetches the results over HTTP, from
  `GET /api/cheminfo/mz/match/result/{process_id}`, which only the user who ran
  the search can read and which expires after five minutes. A search now lists
  at most its 500 best candidates, by the score the pane ranks them on - the
  count beside the peak still says how many compositions it found - and sends
  only the fields the pane shows. The pane also shows only the search it
  launched last: one finished in another tab, or an earlier search of the same
  peak under other parameters, no longer replaces its results.
- **Copying a large sample batch no longer floods the server's live updates.**
  A batch copy reports its progress six times per sample, and every report
  carried the list of every sample being copied, so each report was the size
  of the batch and the whole copy the square of it. Every notification is
  published to every backend process through Redis, so copying a batch of a
  few thousand samples pushed gigabytes through it, and the server copied that
  list again before every report. A report now carries the batch and the
  progress only.

  Re-processing many files and calibrating a large batch report counts and
  their first ten failures, as a batch rematch already did, instead of a record
  for every file or sample - and the re-processing message, which named every
  file that failed, names ten and counts the rest. A re-processing run that
  failed on some or all of its files now also refreshes the views of the
  batches it changed - a file's samples are cleared before its pipeline runs -
  which it did only when every file succeeded.

  Operators: a notification heavier than 256 KiB is still sent, and now logged
  as a warning naming its type - once an hour per type and server process - so
  a task whose notification grows with the data shows up in error monitoring
  before it costs the server its live updates.

- **A file that switches polarity no longer loses all of its peaks to two that
  share an m/z.** The peaks of both polarities of a raw Orbitrap file are kept
  in one list, and a scan's peaks are recorded in single precision, so a
  positive and a negative peak that were each seen in one scan only can sit on
  exactly the same m/z. Reading the file's peaks left out the weak and
  satellite ones by selecting the rest by m/z, which fails unless every m/z in
  the list is unique, the ones left out included. One such pair anywhere, even
  of two noise peaks that are never shown, and every read of the file's peaks
  failed with "Reindexing only valid with uniquely valued Index objects": its
  peak list, matching, calibration, timeseries and export. The peaks are now
  left out by position, and a peak's timeseries is written to its own row
  where a peak that is left out shares its m/z. Files already processed read
  correctly as they are; nothing needs re-processing.

  On a polarity-switching file of the internal regression corpus two pairs
  among 41,639 peaks shared an m/z, all four of them noise. Nothing in error
  monitoring shows a polarity-switching file having failed this way on a
  deployment. One case was left by it: where both peaks of a pair are kept,
  whatever reads the file's peaks by m/z still failed, matching, calibration
  and timeseries among it. That case has an entry of its own.

- **A file that switches polarity can be read where two peaks that are both
  shown share an m/z.** Where a positive and a negative peak of a raw Orbitrap
  file sit on exactly the same m/z and neither is weak or a satellite,
  everything that reads the file's peaks by m/z failed with "Reindexing only
  valid with uniquely valued Index objects", whichever peak was asked for:
  matching, the calibration fit, timeseries and the file's peak list. When
  such a file's peaks are detected, the negative peak of the pair is now
  stored a part in a trillion above the positive one, far below anything m/z
  values are compared on, so that every peak of the file has an m/z of its
  own. A file of one polarity is stored exactly as before.

  A file already processed that holds such a pair is not repaired by this: it
  has to be re-processed. Nothing in error monitoring shows a deployment
  holding one. In short acquisitions cut from a polarity-switching file of
  the internal regression corpus, 1.7% of those of one scan per polarity and
  0.7% of those of two held such a pair, and none of four scans or more.

- **A peak's timeseries can no longer be written to the peak next to it.** A
  timeseries is stored by the m/z of its peak, and the row found for that m/z
  was accepted up to 10 ppm away from it, where two peaks of a file can be
  closer together than that. The m/z values are read off the file itself, so
  they miss a row only when the file's m/z axis was rewritten after they were
  read, which applying an m/z calibration does. A timeseries being computed
  while a calibration of the same file was applied could then be stored on a
  neighbouring peak, still scaled to the summed intensity of the peak it was
  computed for, and stay there until the file's peaks were detected again.
  The m/z now has to be on the axis exactly. A timeseries that is not is not
  stored at all: it is computed once more for the same peaks, found by their
  ids on the file's m/z axis as it then is, so whatever asked for it still
  gets it. An m/z above the file's last peak is handled the same way, where
  it failed with an IndexError. The second attempt first waits for a
  calibration that is being applied to the file to finish: a raw Orbitrap
  file is read back by the calibration recorded for it, and an Orbitrap
  apply records that last. Should the file's m/z axis be rewritten during
  the second attempt too, the request fails with "Cannot update m/z values
  not present in existing data", which no longer advises detecting the
  file's peaks again: asking again is enough.

  This was found by reading the code, and the overlap has not been
  reproduced. Error monitoring shows no such IndexError on a deployment, and
  would not show a timeseries stored on the wrong peak. A calibration and a
  timeseries of one file can still overlap. The timeseries is then computed
  twice, and whether the two should be kept apart instead depends on how
  often that happens.

  Operators: each time it does, a warning that a peak store's m/z axis "was
  rewritten while peak timeseries were being computed" is logged, as one
  issue in error monitoring whichever file it names. It is there to be
  counted, and needs no action.

- **Selecting a target ion whose main isotope has no detected peak draws its
  isotope plots again.** The spectrum and time series of a selected ion
  failed with "Failed to visualize ion focus. Object of type float32 is not
  JSON serializable" when the ion's most abundant isotope had profile signal
  near its expected m/z but no detected peak there - a target absent from
  the sample, or matched only well off its expected mass. The red
  expected-height markers are then scaled from the profile instead of a
  peak, and that height was sent in a number type the plot message cannot
  carry. This has been so since 1.8.0.

- **A time-ranged peak read from the SDK says when it is short of peaks, and
  how to complete it.** `samples.get_peaks(..., t_min=, t_max=)` and
  `load_peaks_by_stage` are averaged from each peak's per-scan timeseries,
  and leave out every peak whose timeseries has not been computed yet -
  mostly the unmatched peaks, since matching computes the ones it matches.
  On a measured single-stream file a ranged read returned one of its three
  strongest peaks. The server has said so in a warning since 1.0.0 and the
  SDK has logged it, but nothing on the returned frame showed it, a read
  that left out every peak came back empty with no warning at all, and the
  warning's advice - "Re-run peak detection" - leaves every peak out again.

  The frames `get_peaks`, `load_peaks` and `load_peaks_by_stage` return now
  list the warnings in `df.attrs["warnings"]` (empty when there are none;
  the columns are unchanged). A load whose every peak was left out is an
  empty frame carrying the warning, where it was `None`. The new
  `samples.compute_peak_timeseries(sample_id)` requests the timeseries of
  the peaks that have none - all of them, those in an m/z range, or the
  `peak_ids` given - after which a ranged read is whole. It is one request
  per missing peak, so it is slow on a sample that was never matched; it
  skips what is already computed and can be run again after an
  interruption. The `05_peaks_by_stage` example notebook uses it in place of
  its hand-written loop. `mascope.concat` combines loads in place of
  `pd.concat`, which drops the warnings and the provenance of any two loads
  that warned differently - two samples short by different counts, for one.

  API: the peaks response lists its warnings in a `warnings` field beside
  `data` as well as in `message`, an answer with every peak left out carries
  the warning too, and the warning names what works, in the API's terms: a
  peak's timeseries is computed when it is first requested. Against a
  server up to 1.10.1, which gives no warning with such an empty answer, the
  SDK adds one of its own rather than report that nothing was left out. The
  SDK also no longer logs a response as a warning merely because a sample's
  name contains the word.

### Security

- **Creating an ionization mechanism refuses one too long to store while the
  request is validated.** `POST /api/ionization_mechanisms` left the length to
  the database column, 256 characters, so a longer mechanism was parsed whole
  and failed only at the insert, as a 500 "Database operation failed". Parsing
  takes time in proportion to the text, and a mechanism that parsed was kept
  in the parser's cache, so at the bundled nginx's 1 MB body limit an editor's
  requests could hold about 1.9 GiB of a backend process's memory. It is now a
  422 naming the limit, and nothing parses it first. The limit holds for the
  mechanism as sent and for the standard spelling it is stored in, which can
  be the longer of the two (`+H+` is stored as `[M+H]+`). That makes it
  stricter in one case: a mechanism sent with more than 256 characters is
  refused even where its stored spelling would have fit, such as one padded
  with whitespace.

## [1.10.1] - 2026.10.01

### Changed

- **The demo dataset is now bundle v1.3.0**
  ([10.5281/zenodo.23077479](https://doi.org/10.5281/zenodo.23077479)), rebuilt
  with the reader on opentfraw 2.0.0 so its goldens match what the pipeline now
  produces. Same 161 acquisitions and the same reference data; the goldens move
  only in intensity, by about 3.8% at the median, while every peak's m/z is
  unchanged to the last digit. `mascope demo` picks it up by default, and 1.2.1
  stays registered so a pinned run still resolves.
- **The raw reader is on opentfraw 2.0.0, and the averaged profile no longer
  depends on how a reader renders the m/z axis.** The reader was held at 1.4.0
  because 1.4.1 corrected the profile m/z axis and the averaged-centroid heights
  moved with it. The cause was in Mascope: the averaged profile's output grid
  was built at the centres of the native frequency cells, which fall between the
  stored samples, so the averaging read a chord drawn across each peak rather
  than the measured points - and a raw file keeps only about three points per
  peak width, so that costs several percent of the apex. The loss also ramped
  across the mass range, which is why a change of axis moved the heights at all.
  Each grid point now sits at the mean of the real frequencies in its cell, a
  position the instrument actually sampled. Measured on a single scan, where the
  apex must reproduce the instrument's own centroid label because nothing is
  averaged, that reads 0.992 of the label where cell centres read 0.964; and the
  bias against the Thermo library now differs by 0.1 percentage points between
  reader versions, against 1.3 before. The loss was also **mass-dependent** -
  across five m/z bands it ran from 0.978 to 0.954, a 2.4 percentage-point
  spread, so it moved intensities against each other across the mass range and
  distorted the shape of a spectrum, not just its scale. That spread is now
  0.08. Neighbouring peaks were barely affected, so isotope patterns are
  unchanged by this: against the known 79Br/81Br abundance ratio the new grid
  is closer to truth on 49.5% of the same ions, a coin flip. **Peak intensities
  rise by about 3%**:
  the apex of the measured averaged profile genuinely sits there, and Thermo's
  averaging convention reports a little less. The difference is stated rather
  than tuned away, and the demo bundle's goldens move with it.
- The three single-scan files that only the Thermo library could open are
  readable again; the fix has been upstream since 1.5.0 and the pin now carries
  it.

### Added

- Scan statistics report `PacketCount`, `SegmentNumber` and `ScanEventNumber`
  from the scan index under the OpenTFRaw reader, where they were previously
  `None` or read from the trailer as a stand-in. They equal the Thermo library's
  values on every scan measured, and the parity suite now asserts them.
  `CycleNumber` is the only scan statistic the reader still cannot supply.

### Performance

- Scan selection under the OpenTFRaw reader reads scan metadata without
  decoding any peaks. On the longest file of the internal regression corpus
  (1,486 scans) that is 88.9 ms against 19.0 ms.

### Fixed

- **Creating a target compound works again.** Since 1.10.0, adding a new
  compound - directly, by saving a target collection that adds one, or by
  editing a compound's formula, which creates it again - failed with "'shipped'
  is an invalid keyword argument for IonizationMechanism": the compound's ions
  were built from the ionization mechanism listing, whose response now carries
  the computed `shipped` flag. The mechanisms are read as rows instead.
- **A shipped ionization mechanism no longer fails to be created on a server
  holding large compounds.** A low resolution isotope line names every
  isotopologue it merges, and for a large halogenated ion under `[M+Br2]-` the
  names ran past the 4096-character column, which rolled back the whole
  mechanism at every start. When the names do not fit, the most abundant ones
  that do are kept (#1360). More generally, a compound whose ions still would
  not fit their columns no longer blocks a new mechanism: it goes without ions
  under that mechanism, and a warning names it.
- **A failed target compound create or delete no longer leaks a database
  connection.** These controllers open a session of their own and only ever
  committed it, so any failure before the commit left the connection checked
  out until the garbage collector terminated it, logging "The garbage collector
  is trying to clean up non-checked-in connection". Every failed target
  collection save in 1.10.0 leaked one. The session is now closed on every path,
  including a request cancelled while it saves.
- **Creating several target compounds reports each one under its own entry.**
  A compound matching two stored ones - one by CAS number, one by name and
  formula - had its result written over another compound's entry in the
  response's message log, and its own entry left empty.
- **Error monitoring reports less of what needs nobody, and says more about
  what does.** A batch whose only failures are peak data an older Mascope
  built, every file of it already queued for the rebuild that rematches its
  samples, now logs its summary at info rather than warning: after an upgrade
  that was most batches on a server, each opening an issue of its own. A
  rebuild that leaves its store still disagreeing with the file is warned
  about by the worker that ran it instead. A server no file has reached yet no
  longer warns at every start that it has no instruments. An exception event
  now carries the line it was logged with, which names what failed - a file
  the converter could not process, now with its size and how long ago it was
  last written - where the event used to hold the exception alone.

## [1.10.0] - 2026.09.30

### Added

- **Peak assignment names the ions a source makes of itself, each with the
  literature that names it.** The reagent pre-pass claims, beside a CIMS
  reagent's own ladder, the ions a discharge makes of the air it ionizes -
  N2+, N3+, N4+, O2+, NO+ and NO2+ with their hydrates and the protonated
  water ladder in positive mode; hydroxide, superoxide, ozonide, carbonate,
  bicarbonate, nitrite and nitrate with their hydrates, and nitrate and
  bicarbonate clustered with nitric acid in negative, nitrite and nitrate
  except on an iodide source, where bare nitrate is how nitric acid shows -
  and the fluoranthene beam's ions on an Orbitrap's EASY-IC source. Every
  claimed row records the ion's family and the works that name that ion, cited
  only where a work names it. An ion no work names is claimed only where
  Mascope's test spectra show it in every file of a set, which the row then
  says: bromide's trimer, BrO-, bromate and Br-(HBr), urea's protonated
  trimer, and C14H10+. and C15H12+., two polycyclic aromatic ions the
  charge-transfer beam carries, so a PAH of those compositions is not read as
  an analyte on that source. The reagent ladders' other rungs are no longer
  claimed - the higher halide clusters and their hydrates, the iodine oxide
  clusters, the bromide precursors' anions, the urea multimers above the
  trimer and those carrying ammonium, and the fluoranthene dimer. Ions a work
  reads as an analyte's are left to the stages: ammonia's NH4+ and its
  hydrates, bromide with HO2, formate and acetate, trifluoroacetate with CF3-
  and CF3O-, and the cyclic siloxanes. On a wide-window charge-transfer
  acquisition these ions carry most of the signal, its base peak N3+ among
  them, which the mode's calibration compounds had matched as an analyte.
  Fragments of an analyte are claimed after the stages: alpha-pinene's C7H9+,
  C6H9+, C6H8+., C6H7+, C6H5+ and C5H7+ where a monoterpene is committed, the
  fragment is no taller than three times the height the literature gives it,
  and no reading of its ion names a molecule the sample shows on a peak of its
  own - which keeps protonated benzene benzene's where benzene's radical
  cation is there. The charge-transfer profile gains a methyl-loss channel,
  `[M-CH3]+`, gated as hydride abstraction is, whose mechanism Mascope ships
  with the rest. The offset a thin library is scored at stays read off the
  reagent's ladder and the beam, not the air's low-mass ions (assignment
  quality plan, step 3.3).

- **A reference list can say how it reads its compounds, and the shipped
  cyclic-siloxane list reads them as background.** A list's header may carry
  `tags`; the one tag, `background`, reaches every compound the list loads,
  and the peak pane shows it beside the list's name, with what it means on
  hover. The tier does not weigh it: the siloxanes are a background of most
  instruments and the analytes of an indoor-air study, and whether they are
  background in a dataset is the batch's question. The list's data version
  moves to 2026.09.3, so the next `mascope reference seed` loads the tag
  (assignment quality plan, step 3.3).

- **The peak browser shows what a reference list calls each formula.** A
  *listed as* column beside the formula names the compound the run matched
  from a list, the list it comes from and the list's tags (*background* on
  the cyclic siloxanes), with how many more names the run matched - what the
  inspector's reference-list field says, without opening the inspector. The
  batch ledger shows the same for its consensus formula, where a sample's run
  matched it from a list; a ledger folded before this shows it once rebuilt.
  Ledger rows carry it as `reference_listing` in the API (assignment quality
  plan, step 3.4d).

- **The peak browser can show a neutral as one row.** A compound committed
  through more than one ionization channel - `[M+H]+` and `[M+NH4]+`, `[M-H]-`
  and `[M+Br]-` - was a row per ion, scattered through the ledger by m/z.
  *Group by formula*, in the ledger's view menu, makes it one row headed by its
  strongest reading, with the other readings a click away under it, each
  keeping its own tier and verdict. Off by default; the filters apply before
  the grouping, and the counts still count readings (assignment quality plan,
  step 3.4d).

- **A reference list is read through the channels a run opens.** Stage A
  matched a list's compounds only through the ionization mechanisms the
  sample's mode declares, so on a charge-transfer source, whose mode declares
  electron transfer alone, nothing named the cyclic siloxanes' methyl-loss
  ions, their base peaks there, or their protonated molecules beside them. A
  list is now also read through the secondary channels the run opened for
  itself, and a reading through one is held to the rules the untargeted
  search's readings through it are: capped at candidate unless its own
  isotope lines or the same compound through one of the mode's own channels
  corroborate it, and, through a channel that needs its compound shown
  elsewhere, standing only where the sample commits the compound through one
  of the mode's own channels. The list's compound stays the row's where the
  partner gate would have moved a search's row to another reading of the ion;
  that reading stays on the row as a rival, and the run's partner-gate summary
  counts such rows (`list_kept`). The target library is still read through the
  mode's mechanisms alone, and a list read through a secondary channel the
  mode declares keeps its tier. The run-less ingest fold reads the same
  channels (assignment quality plan, step 3.3f).

- **Peak assignment reads a charge-transfer source.** On an Orbitrap, a mode
  with no reagent whose mechanisms include electron transfer, `[M]+.` or
  `[M]-.`, the way that instrument's EASY-IC source is declared, resolves to a
  charge-transfer profile of its polarity instead of the generic ESI one: a
  hydrocarbon-sized grid under
  the ambient-air prior, the fluoranthene beam claimed by the reagent pass, and
  the channels such a source also runs - hydride abstraction (`[M-H]+`) and proton
  transfer in positive mode, deprotonation in negative - opened as secondary
  channels where the spectrum shows the source runs them, or where the
  acquisition could not have shown it, and capped at candidate without
  corroboration. A channel the mode declares itself, proton transfer beside
  electron transfer, is the mode's own and is not capped. Such a channel's reading
  of an ion electron transfer also reads stands only where the sample commits its
  molecule through one of the mode's own channels, and between two such
  readings the one whose molecule the sample shows wins: tropylium reads as
  toluene less a hydride because toluene is seen through electron transfer, not as
  protonated C7H6, which the heavier mechanism would otherwise make it. The
  reading set aside stays on the row, marked as not borne out, and is no
  rival to the one that was. The rule is read after the mass gate, so a
  partner is a reading that gate left committed and a reading it lifts stays
  under that gate's ceiling, and a batch search reads it over its own rows. An
  electron-transfer mode on any other instrument, an ambient-ion stream, keeps
  the ESI profile, as does a mode with
  only protonation or deprotonation. Mascope ships the mechanism of each such
  channel, `[M-H]+` included. Read on a chamber dataset measured
  on that source, where the ESI grid with no prior had committed formulas no
  atmosphere makes on 357 of the negative batch's 373 assigned neutrals
  (assignment quality plan, step 3.1).

- **Peak assignment can read a formate adduct on a negative reagent source.**
  The nitrate, 15N-nitrate, bromide and iodide profiles open a formate channel,
  `[M+HCOO]-`, the way they open carbonate: where the spectrum shows formate, its
  dimer with formic acid or its cluster with the reagent's acid, and on a
  nitrate source also where the acquisition starts above every carrier the
  source makes. A peak that reads both as a deprotonated acid and as the
  formate adduct of a molecule 46 Da lighter is one ion read two ways, and
  every acid reads that way: the formate reading is the row's only where the
  lighter molecule is itself committed through one of the mode's own channels,
  which also corroborates it, and otherwise the acid reading stands with the
  formate reading kept on the row as one the sample did not bear out. On a
  chamber dataset the engine had committed a
  series of C11 acids at the top tier, a quarter of one batch's assigned
  intensity, every one of them a C10 oxidation product plus formic acid
  (assignment quality plan, step 3.2). Mascope ships the channel's `[M+HCOO]-`
  mechanism.

- **Mascope now ships curated atmospheric CIMS reference lists, and
  `mascope reference seed` loads them.** The lists:
  - a monoterpene HOM list (Kang 2021), split into its closed-shell molecules
    and an opt-in list of its RO and RO2 radicals
  - mass spectrometry background contaminants (Keller et al. 2008)
  - atmospheric inorganics, reactive iodine, nitrated phenols,
    perfluorocarboxylic acids, cyclic siloxanes, organophosphate esters and
    organophosphorus insecticides
  - the atmospheric organics example list

- **A reference source now records how its compounds may be matched, and
  `mascope reference deactivate` takes a source out.**
  - **What a load records:** a window (the elements a formula may carry, and its
    largest carbon count and mass), whether its radicals may be matched, and the
    polarity its compounds are detected in.
  - **Defaults:** a public database loads at the atmospheric window, C, H, N, O
    and S with at most 40 carbons and 700 Da. A hand-authored CSV, a list file and
    the shipped lists load unbounded, and a list file's header names its own
    radical allowance and polarity. Sources loaded before this release are
    migrated to the atmospheric window.
  - **Setting them:** `reference sync` takes `--elements`, `--max-carbon`,
    `--max-mass`, `--allow-radicals` and `--polarity`. `reference sources` names
    the window each adapter writes, and `reference status` what each load
    recorded.
  - **Seeding:** `reference seed` also brings the row of a list that is already
    loaded up to date with the list, so running it once after upgrading records
    each shipped list's own values.
  - **Deactivating:** `mascope reference deactivate <source>` leaves no version of
    a source active without deleting it; on a server, run
    `python -m mascope_backend.db.scripts.reference_deactivate` inside the backend
    container.
  - Peak assignment reads all three (see the next entry).

- **Peak assignment matches each reference source inside its own window, and
  brings in the families no formula grid reaches.** Stage A used to match every
  loaded reference formula inside one window (C, H, N, O and S, at most 40 carbons
  and 700 Da), so the siloxane, organophosphate, perfluorinated acid and iodine lists
  matched nothing.
  - **Each source's own window,** under a ceiling the sample's chemistry context
    sets. Every shipped context opens Si, P, F, Cl, Br and I at 40 carbons and
    700 Da, and the identity context `none` sets none. A database mirror stays at
    its own window.
  - **Radicals** only from a source that allows them.
  - **Polarity:** a source detected in one polarity is not matched against a sample
    measured in the other.
  - A formula carries the identities of the sources that admit it and no others,
    and a run records the ceiling as `known_window` in its resolved profile.
  - **New lists:** isoprene's gas-phase oxidation products (Wennberg et al. 2018,
    27 formulas) and the linear siloxanes L3 to L5; the cyclic siloxane list gains D7
    and D8. Run `reference_seed` after upgrading, so the lists already loaded record
    their own windows, radical allowances and polarities, and the new lists load.

- **The batch peaks selected in the ledger now show as a filter chip.** In
  Assignments mode the topbar's chips gained one for the Batch peaks ledger's
  selection - the species the batch chart plots - named by formula (or m/z) as
  the chart's legend names them, or counted when there are several, with the
  names in its tooltip. Removing the chip, or clearing all filters, deselects
  them. A selection kept while the browser shows targets gets no chip and is
  left alone, since nothing on screen plots it there.

- **A sample's peaks now carry their own noise estimate over the API.** The
  `/samples/{id}/peaks` response and the SDK's `get_peaks` frame gained a
  `signal_to_noise` column beside `mz`, `area` and `height`; it is null
  throughout for a file that stores no estimate, which is an absent measurement
  and not a peak measured to be noise-free. The engine already scores an
  isotope line's absence against the peak's noise rather than against its
  predicted abundance alone, and it read that estimate off an internal path no
  API client could reach. An outside engine scoring the same spectrum - a
  reference run, a re-analysis, a comparison - can now reach it too, and so
  judge a faint line the way Mascope judges it.

- **The measured mass accuracy of a sample is now part of the public
  `mascope_tools` library** (`mascope_tools.composition.fit_mass_accuracy` and
  the width a fit score is judged at, `scoring_sigma_ppm`). The fit answers how
  well a mass has to agree on this sample - a median and a robust spread over
  the sample's own matched ions, falling back to the instrument class where too
  few matched - and every candidate's mass term is scored against it. It lived
  inside the server, so anything else scoring the same spectrum had to
  re-implement it, and a comparison between two engines then partly measured
  the difference between their two fits. There is now one.

- **The untargeted stage now searches every unexplained peak, not the 300 most
  intense.** The cap was there because the composition search cost grew with the
  number of peaks fed to it, and on a dense spectrum it left most of the sample
  unsearched: on one gate set 4,181 of the peaks the reference engine commits an
  analyte on were never offered to the stage at all. A blank ledger row then
  meant one of two things - searched and unexplained, or never looked at - and
  nothing recorded which. The cap is now unset by default, the 5,000-peak
  ceiling stays as the hard bound on what a single request can schedule, and
  peaks left unsearched for either reason are recorded rather than merely
  omitted: a per-sample run stamps `search_scope` on its own config, and a batch
  search - which has one config for many samples - counts them in its result.
  Both log it. Setting the cap explicitly still works, for a caller that wants a
  run cut short.

- **An isotope envelope is now scored against the whole spectrum, and an
  isotopologue belongs to the peak that owns it.** The untargeted stage used to
  hand the composition finder only the peaks it was about to search, and that
  set was capped at the 300 most intense unexplained peaks - so an ion's
  predicted isotope pattern was checked against at most 300 peaks, a fraction
  of a dense spectrum, and an isotopologue outside that set simply was not found.
  The peak it sits on was then searched on its own account and got a
  composition of its own, which is how an engine ends up committing an analyte
  on a peak that is another ion's isotopologue. The whole peak list is now the
  pattern context while the same remainder is what gets searched, so an
  isotopologue is found wherever it sits - below the stage's intensity threshold,
  past its cap, or on a peak an earlier pass already owns - at no extra search
  cost, because the cost scales with what is enumerated rather than with what
  is looked at. Isotopologue rows are also written by the monoisotopic row that
  claims them and name it from the start: an isotopologue whose ion commits no
  monoisotopic peak is not written at all, and its peak stays unassigned rather
  than becoming a row that says a peak belongs to an envelope the ledger never
  committed. Step 1.5 of `docs/dev/assignment_quality_plan.md`.

- **Instrument ringing is now labelled as ringing.** A very intense centroid in
  an FT spectrum leaves sidelobes around itself, a fraction of a percent of its
  height a few tens of ppm to either side. The peak detector already removes
  the ones it can see when it detects them, but a run averages one sample's own
  time window rather than the file's summed heights, and a ratio that failed
  the test there can pass it here. Those peaks are now claimed before either
  assignment stage and written with `role = artifact` - no assigned formula, so
  they weigh on no tier and no cross-sample vote, and no ion formula either,
  because a sidelobe is not an ion and naming one would invent a species to
  explain a detector's response. The pass runs on FT data only, matching the
  peak detector's own decision not to look for sidelobes in TOF spectra.

- **The ions the source makes are now recognised as the source's, not the
  sample's.** A chemical-ionization reagent clusters with itself, with water
  and with the acid it sheds, and those ions are the brightest peaks in the
  spectrum - the top ten of every sample on the assignment gate, most of the
  total signal - without being sample chemistry at all. A reagent library is
  now matched against the peak list before either assignment stage runs, and
  the peaks it claims are taken out of what those stages may assign. They come
  back as rows with `role = reagent` and `source = reagent`, naming the ion
  formula, which is known exactly, and no assigned formula, because there is no
  analyte: such a row counts toward no cross-sample formula vote and no
  confidence tier, so a bright source background stops reading as either an
  unexplained residual or - the worse failure - a phantom analyte that an
  untargeted search happily fits a neutral to. Isotopologues of a
  claimed ion are claimed too, predicted from the ion's own envelope and gated
  on intensity, so a peak with an analyte co-eluting on top of it is left
  alone. What a claim is matched against is the sample's own reagent ions
  rather than a fixed tolerance: the source's base ions are found first and say
  where that spectrum puts the reagent's masses, and every other rung is then
  claimed at the instrument's own precision against a mass they have corrected.
  That keeps a genuinely miscalibrated ladder - one gate set's bromide ions sit
  about 10 ppm out across every rung - while refusing an ambient compound that
  merely lands near a reagent mass. What the library will *not* claim matters
  as much as what it will: a
  cluster of the reagent with anything the sample supplied IS the analyte's
  adduct channel, so the reagent's organic-acid clusters stay out, the urea
  monomer's ammonium adduct stays out because that ion is ambient ammonia, and
  the iodine oxides stay out because they are iodic acid - the signature
  analyte of an iodide deployment - while the bromine oxides are reagent and
  are claimed. Step 1.4 of `docs/dev/assignment_quality_plan.md`.

- **The untargeted search decides which reading of an ion wins, instead of
  inheriting the order it enumerated the mechanisms in.** Compositions that
  combine into the same ion - `X.[M+NH4]+` and `(X+NH3).[M+H]+`, or a reagent
  adduct and the deprotonated reagent-acid adduct of the same anion - are one
  hypothesis split two ways rather than two candidates: they sit at one mass,
  predict one isotope envelope and score identically, so no spectrum can
  separate them. They are now collapsed into one family, scored once, and
  ranked by policy. First the neutral should be a molecule: where the fragment
  between two readings carries a half-integer DBE of its own, as HCO3 does, one
  of the two neutrals is an odd-electron radical and the molecule is by far the
  likelier analyte. Then, among the readings that key does not separate -
  the ammonium and reagent-cluster families, where both neutrals are molecules
  and it says nothing - the reading whose mechanism carries the mass wins,
  because that is the chemistry a chemical-ionization source runs, and reading
  the reagent into the analyte's own formula invents a neutral nobody sampled.
  Neither key is a filter: where a radical is the only reading of an ion it is
  still committed, which is what a nitrate source measuring RO2 requires. The
  displaced readings are kept on the committed row as alternatives flagged
  `same_ion`, carrying the winner's own fit and mass error because the ion is
  the same one, so the ledger records that the split was a choice and says what
  the alternative was. Hypotheses the measurement *can* separate break their
  ties on the data at every step - score, then mass error, then chemical
  plausibility, then the formula - and never on row order. Step 1.3 of
  `docs/dev/assignment_quality_plan.md`.

- **The untargeted stage searches the adduct channels the source is actually
  running, and only those.** A reagent profile now carries the secondary
  channels its chemistry can produce - ammonium for the urea and ESI presets,
  carbonate and dibromide for bromide, carbonate for nitrate, sodium and
  potassium in the ESI presets only - and each is switched on per sample by its
  own fingerprint: the carrier's cluster ions matched against that spectrum
  above an intensity floor. A channel the source does not show is not searched
  however the mechanism panel is configured, which is what keeps an adduct
  channel from absorbing unexplained mass; on the measured spectra the ammonium
  cluster is present and sodium's is not. A channel the spectrum shows but the
  deployment has no mechanism row for is reported instead, since only that one
  is worth fixing by configuration. An opportunistic channel is additive: it
  takes peaks the declared chemistry leaves unexplained and never displaces a
  reading a declared mechanism won, and a winner on one is capped at
  `candidate` unless a confirmed isotopologue or the same neutral on a declared
  channel corroborates it. The run records every channel considered, whether it
  was found, on which cluster ion, how far off its mass and at what fraction of
  the base peak. A channel whose probes all lie outside the acquisition's own
  mass range is recorded as unobservable rather than absent - the spectrum was
  never asked - and each channel declares what to do then; the nitrate profiles
  default their carbonate channel on, because that source makes no carbonate
  carrier above m/z 126 and an acquisition starting higher can never show it.
  Carbonate's probes include its clusters with the reagent's own acid, built
  from the profile's reagent formula so a labelled reagent's label follows into
  them, which brings the channel within reach of a window starting at m/z 120.
  Step 1.2 of `docs/dev/assignment_quality_plan.md`.

- **The untargeted assignment stage searches the chemistry the sample was
  measured with, instead of one universal element box.** A run now resolves an
  *assignment profile*: a reagent profile (bromide, uronium, nitrate,
  15N-nitrate, iodide, or the generic ESI preset of the polarity) read off the
  sample's ionization mechanisms, paired with a chemistry context (ambient air,
  chamber, indoor air, headspace, combustion, water, food, uronium) that says
  what was sampled. The pair decides the element grid the search enumerates -
  the reagent's grid narrowed by the matrix's heteroatom caps, with carbon
  floored at one - the m/z window (3 ppm on an Orbitrap, 20 ppm on a TOF,
  instead of 10 ppm everywhere), and a set of Van Krevelen ratio windows that
  gate candidates on effective counts (silicon counting as carbon, halogens as
  hydrogen) above a three-carbon floor. That replaces
  `C0-100 H0-100 O0-100 N0-100` at 10 ppm with a search that cannot reach the
  nitrogen-stuffed, oxygen-lattice and carbon-free formulas which made up a
  measured 13-17% of committed answers. The run config gains `profile` and
  `context` (both `auto` by default, `none` for the identity profile that
  reproduces the previous behaviour exactly), `formula_ranges` and
  `mz_precision_ppm` become optional overrides, and the resolved chemistry is
  snapshotted onto the run so a result stays readable after a preset is
  revised. Presets are library data in `mascope_tools.composition.profiles`,
  ported from the reference engine's own profiles; step 1.1 of
  `docs/dev/assignment_quality_plan.md`.

- **Two peak-assignment engines can be compared peak by peak on the same
  samples.** `tooling/assignment_compare/compare_runs.py` reads, per sample,
  the latest completed run of each engine through the SDK - the in-app run
  and one published through `runs/import` - joins the two ledgers on
  `sample_peak_id` and classifies every peak: the same formula, the same ion
  under another neutral/adduct split, a different formula, or committed by
  one engine only. Its summary carries each engine's tiers, the share of its
  assigned rows the other engine does not confirm, mass-error statistics, a
  chemistry sanity check on the committed formulas and agreement by peak
  intensity, as JSON and as Markdown tables. `--engine-b-before <timestamp>`
  reads the second engine's newest run created before that instant instead,
  so a reference that has been re-published can still be read as it was.

- **The peak inspector names the ionization and what a reference list calls
  the formula.** Its heading names the ionization mechanism the ion was read
  through, after the formula. Above the evidence it shows the reference-list
  compound the run matched the formula from, or - marked *potential* - a
  compound a list holds for a formula the run reached through the formula
  search. The same names appear beside the other readings of the ion and
  beside the close alternatives, and a formula many compounds share says how
  many. The assignment detail endpoint returns them as `known_compounds`, with
  `known_compounds_total`, on the row and on each alternative a list holds.
  They are scoped as the run matches: the sample's polarity, each source's
  window under the run's ceiling, radicals only from a source that allows
  them, and the licences the deployment matches against.

- **Mascope now ships the chemistries it knows.** Every deployment named its
  ionization modes itself, so one reagent is spelled many ways and nothing
  could refer to "nitrate" as such - across the production fleet, fifty
  separate mode rows mean uronium and twenty-six mean nitrate. Eleven
  system-owned modes now carry one identity per chemistry, the same on every
  server: nitrate and 15N-labelled nitrate, bromide, iodide, deprotonation and
  ambient for negative polarity; uronium, ammonium and 15N-labelled ammonium,
  protonation and ambient for positive. Routing a file by the acquisition
  method it was measured under needs one such identity to route to.

  They are created at start, after the ionization mechanisms they declare,
  which Mascope ships too.

  A seeded mode changes nothing on its own. It carries no filename token, so
  no file name routes to one, and no target collections, so none calibrates or
  matches anything; the ionization settings leave it out until the deployment
  adopts it by giving it a calibration collection, after which it is listed
  like any other mode. Its name, token, polarity and mechanisms are what say
  which chemistry it is and cannot be edited, and it cannot be deleted; its
  collections are the deployment's own. Modes a deployment made are untouched,
  keep their names, and are still listed, edited and deleted as before.

- **Mascope ships the ionization mechanisms its chemistry needs.** A run
  searches a channel only where the server holds its mechanism, and a fresh
  server held none: it searched nothing an operator had not typed in, and
  seeded none of the shipped ionization modes either, since a mode is seeded
  only where its mechanisms exist. Every server now creates at start each
  mechanism the shipped modes declare and every secondary channel an
  assignment profile can open - hydride abstraction, methyl loss, proton
  transfer, deprotonation, carbonate, formate, the dibromide and diiodide
  clusters, ammonium, sodium and potassium - and then all eleven shipped
  modes, so a fresh server searches under the same chemistry as any other from
  its first run (assignment quality plan, step 3.3e).

  A mechanism is created the way one added under Ionization mechanisms is,
  with the target ions of every compound already in the library, so the first
  start after the upgrade takes longer on a server with a large library, once:
  about a minute and a half on the largest library measured, and each
  mechanism logs its count and time. The backend's healthcheck gives a start
  five minutes before a failed probe counts, where it gave thirty seconds,
  so that a slow first start is not reported unhealthy and the services that
  wait on it are not stopped. A mechanism the server already holds, in either
  spelling, keeps its own row and id.

  The shipped mechanisms cannot be deleted, since the next start would only
  create them again, and the ionization settings show a lock in place of
  their delete button. A row of a shipped mechanism stored under the wrong
  polarity, which no mode can hold, is reported at start and can be deleted,
  after which the next start creates the mechanism as shipped.

- **Mascope now learns which chemistry each acquisition method runs.** Every
  file that routes - by its filename token, or because someone chose its mode -
  says one true thing about the method it was measured under, and that is now
  recorded against the method rather than thrown away. The aim is a file that
  routes on its method alone, so that a site can stop naming its files to say
  what the reagent was.

  **Nothing routes on this yet.** The records are written and not read: what
  they would have decided has to be compared with what the tokens decided, on
  real traffic, before anything is switched over. The setting
  `backend.method_binding` is `"shadow"` by default, which is that; `"off"`
  records nothing.

  Two rules decide what can ever be trusted to route, and both are already in
  force. A method is only a routing key while everything it has been seen with
  agrees on one chemistry - seen with a second, it stops being a candidate and
  the token keeps deciding, which on the production fleet holds back about one
  Orbitrap method in forty. And a configuration name an instrument reports for
  every acquisition it takes, whatever the reagent, is treated as no method
  name at all, because a binding learned from one would outrank the token the
  day the reagent changed.

  A server that has been running for years already holds the evidence. Run
  `mascope prod db script run backfill_method_bindings` (`DRY_RUN=1` first) to
  read it out of the files already routed, instead of waiting for the next few
  weeks of uploads.

- **The scan stream census can be filled in for files converted before it
  existed.** A method binding is keyed on what a file's scans measured, and
  that census is recorded once, when a file is converted. A file converted
  before it shipped carries none, and `backfill_method_bindings` skips exactly
  those - which on a server that has been running for years is its whole
  Orbitrap history, the part where a method name tells chemistries apart at
  all. The evidence is still on disk, in the raw data kept beside each
  converted sample, so `mascope prod db script run backfill_scan_stream_census`
  (`DRY_RUN=1` first) reopens the files that carry no census and records what
  they measured. Nothing is re-converted, no sample changes and no database row
  is touched. Reading a raw file per census is slow, so the run is bounded and
  resumable: a file that has a census is never reopened, `CENSUS_LIMIT=<n>`
  caps how many files one run reads, and a file that could not be filled is
  marked so the next run moves past it instead of retrying the same head of
  the list - `CENSUS_RETRY=1` tries those again once whatever stopped them has
  been dealt with. `DRY_RUN=1` reports the counts and reads a handful of files
  to show what a census looks like, rather than reading them all to write
  none. Run it before the method binding backfill, or run that one again
  afterwards.

- **An ionization mode can belong to one instrument.** A mode left as "Every
  instrument" behaves exactly as every mode did before. Set to an instrument, its
  filename token is only matched against that instrument's files - so two
  instruments can use the same token in their file names and mean a different
  chemistry by it, and a mode only ever run on one instrument stops competing
  for every other instrument's names. Where an instrument has its own mode for a
  polarity and a shared mode also matches, the instrument's own wins as long as
  its token covers the shared one - the same token, or a longer one - so one
  scoped mode can be added without scoping everything else to keep the tokens
  apart. The other way round is refused when it is set up: a shared token more
  specific than an instrument's own would match the same files in that polarity
  and leave them waiting for someone. A name carrying two unrelated tokens is
  still left for someone to decide.

  A token now has to be unique among the modes that could match one file rather
  than unique outright: one unscoped mode per token, one per token and
  instrument, and a scoped mode may share a token with an unscoped one.
  Overlapping tokens stay refused whatever their polarities, as they were
  before. The instrument is matched however its name was recorded, since the
  same instrument arrives spelled more than one way. Set it under Ionization
  settings, on a mode that has already routed files as well. It does not
  restrict a mode someone picks by hand, and it cannot be set on a mode Mascope
  ships: those carry no filename token, so a scope could not change how anything
  routes.

- **The composition search finds a compound at any of its isotopologue
  lines.** *Find more* read the searched peak as the monoisotopic line of every
  candidate's ion, so a peak that is another line of a compound's ion never
  found that compound: a dibromide shows its 79Br81Br line twice as bright as
  its monoisotopic one, and a peak one unit above a compound is its 13C line.
  The search now reads the peak as any line of each candidate's ion at least 1%
  of the brightest - a 13C, 34S, 37Cl or 18O line, or a 15N reagent's unlabelled
  remainder one unit below its labelled line. A candidate found at another line
  is tagged with it (`[13C]`, `[81Br]`), its m/z error is against that line, and
  the hand button assigns the peak as that isotopologue of the compound. That
  finds about twice as many candidates, most of which score low because the
  spectrum lacks their monoisotopic line. The API's composition search reads
  every line when asked with `isotopologues: true` (the default, false, keeps the
  monoisotopic line alone); a result read at another line has that line's m/z
  as its `target_isotope_mz`.

### Changed

- **Peak assignment still ships off, and the assignment work in these notes
  stays dark until a deployment opts in.** The engine at 0.5.0 with tiering
  rule set 9, the chemistry profiles, the reference seed lists and the
  inspector are all behind `peak_assignment`, which has been `false` since
  1.8.0: with it off the assignment views stay hidden, the write routes answer
  403 and nothing is assigned on ingest, so an upgrade changes nothing here by
  itself. Targeted matching is unchanged either way. A deployment that wants
  the feature sets `peak_assignment = true` under `[meta]` in its env config;
  the shipped reference lists load only when `reference seed` is run.

- **The app no longer shows the calibrated probability, and it says the tiers
  are provisional.** The peak browser's P(correct) column and the peak
  inspector's P(correct) row are gone while the calibration curve behind them
  is provisional: a probability read off a curve nobody has verified is the
  one number on the page a reader would take at its word. The engine still
  computes it, and the API and the SDK still serve `p_correct` and
  `p_correct_provisional`. The channel count that sat beside it moves beside
  the ionization, whose channels it counts. The tier column of both ledgers
  and the inspector's tier row carry a *provisional* mark saying the tiering
  rules are still being developed and a peak's tier can change between engine
  versions; it goes when those rules are settled (assignment quality plan,
  step 3.4d).

- **Ionization mechanisms are written in the standard adduct notation.**
  `[M+H]+`, `[M-H]-`, `[M+Br]-`, `[M-H]+`, `[M+CH4N2O+H]+`, `[M]+.`: what is
  added to or removed from the molecule inside the brackets, and the ion's own
  charge after them. The mechanism editor, the inspector, the match tables, the
  exports and the SDK show every mechanism that way, one stored in the older
  spelling included. That spelling, `<operation><moiety><moiety charge>`, put
  the charge of the species moved last rather than the ion's (`-H+` is
  `[M-H]-`, and `-H-` is `[M-H]+`); it is still accepted when a mechanism is
  created, until 2.0, and is stored in the standard one, and a mechanism the
  deployment already holds in the other spelling is refused as a duplicate.
  The terms are kept in alphabetical order, so a mechanism has one spelling
  however it is typed: `[M+H+CH4N2O]+` is stored as `[M+CH4N2O+H]+`, and
  refused where that is already held. The editor now says what is wrong with a
  mechanism as it is typed, or the spelling it will be stored in. A stored
  mechanism in neither spelling, a free-text label an older validator let
  through, is left out of a peak assignment run and reported once in the log
  rather than failing the run. What neither spelling can say is refused rather
  than approximated: a dimer (`[2M+H]+`), a doubly charged ion (`[M+2H]2+`) or
  a mechanism that both adds and removes (`[M+Na-2H]-`). The shipped
  chemistries, the chemistry profiles' fingerprints and secondary channels and
  the provisional corroboration weights are spelled in it, and a weight keyed
  in either spelling applies to an adduct written in the other; where a
  calibration holds both spellings of one adduct, the standard one applies
  (assignment quality plan, step 3.3b). **For callers of
  `mascope_tools`:** `parse_ionization` reads both notations and refuses a
  string in neither, such as `H+` with no leading sign, which it used to read as
  deprotonation; `mascope_tools.composition.mechanism_notation` converts between
  the two.
- **Upgrading rewrites every stored mechanism in the standard adduct
  notation**, and the keys of a stored calibration's corroboration weights
  with them; a downgrade writes them back in the older spelling. A row is
  written as the application reads it, stripped and with its terms in order,
  and every spelling deployments store is already written that way, so a
  round trip leaves those rows as they were. A mechanism that reads as
  neither spelling, and two rows of one mechanism, are left as they are and
  named in the migration's output with what to do; until two such rows are
  merged, a peak assignment run searches the mechanism once. Where a
  calibration holds both spellings of one adduct, the standard one is kept,
  as it is the one that applies. What a run recorded about itself keeps the
  spelling it was recorded in and is shown in the standard one (assignment
  quality plan, step 3.3b).

- **Between two readings of an ion that the sample both bears out, the one it
  shows more strongly wins.** On a charge-transfer source, an ion read through
  proton transfer and through hydride abstraction as two molecules that the
  sample also commits through electron transfer is now read as the molecule the
  sample shows more strongly - on the brighter peak, among the rows that commit
  it at candidate or better through the mode's own channels - instead of the one
  whose mechanism carries more mass. On a certified mixture the benzyl cation
  had read as protonated C7H6, which the mixture does not hold, because a trace
  of C7H6 is seen beside toluene at 27 to 31 times its height; it now reads as
  toluene less a hydride. The weaker reading stays on the row. Where its
  molecule's peak is a tenth as bright or less, it is marked `outweighed` and
  the ion counts as settled (`same_ion_settled`, by `partner`); closer than
  that, the row is held at candidate with it named (`ambiguous_adduct`). The
  row records what the two were weighed on in `provenance.partner_gate.contest`,
  and the run what the gate decided and at what margin in `config.partner_gate`.
  A reading through one of the mode's own channels keeps its formula. The same
  weighing reaches every row: a second channel no longer settles a reading whose
  rival molecule the sample also commits through one of the mode's own channels,
  unless the sample shows the row's own molecule ten times as brightly or more,
  so such a row is held at candidate and the reason says the sample shows the
  rival too. Another peak of the same ion is no observation of either molecule.
  So on an ESI source, whose one channel of its own is protonation, the row's
  molecule has nothing through that channel to be weighed on, and such a row is
  held at candidate however faint the rival. A formula a target library writes
  its own way, such as `C6H4(CH3)2`, now counts as the molecule it spells when
  channels are compared. `config.tiering` records rule set 7 (assignment
  quality plan, step 3.1c).

- **A rival has to be shown ten times as strongly to doubt a reading through
  one of the mode's own channels.** The rule above held such a reading at
  candidate wherever the sample also showed the rival's molecule, unless the
  row's own molecule was shown ten times as brightly. It now reads the same
  margin from the other side: a reading through a channel the mode declares is
  settled by its second channel unless the sample shows the rival's molecule
  ten times as brightly as the row's own or more, or shows the row's own
  molecule through no other of the mode's channels. On a nitrate source,
  pinonic acid deprotonated, whose formate reading's molecule nopinone is seen
  through the nitrate adduct at about twice the acid's own, is assigned again,
  while glycolic acid, against formaldehyde seen a hundred times as brightly,
  stays a candidate with the rival named. The row records the rival it weighed
  with the ratio (`same_ion_settled`, by `second_channel`, with `ratio`), its
  reason says the sample shows the rival too, and the run counts such rows
  (`shown_rival_weighed` in `config.cross_channel`). A reading through a
  channel the run opened for itself keeps the contest's margin, a declared
  channel keeps its formula as before, and an ESI row whose molecule is seen
  through no other channel of the mode's own is still held however faint the
  rival. `config.tiering` records rule set 8 (assignment quality plan, step
  3.1d).

- **A formula the search found on one peak is a candidate at most.** The top
  tier now needs something besides the formula's one peak to have seen it: a
  line of its own isotope pattern committed with it, a second ionization
  channel committing the same molecule, or a list it was matched from. A row
  the formula search elected with none of the three is held at candidate with
  the reason `lone_peak` (*one peak only* in the inspector), whatever its fit:
  a faint line matches its isotope pattern perfectly by having no other line to
  match, and on a TOF its mass error is judged against a width of several ppm.
  An isotope line whose mass error does not follow the row's does not count,
  since the mass gate already reads it as another peak inside the matching
  window. A row that keeps the top tier says what it stands on, `second_line`
  naming the line, `corroborated` the channels or `on_a_list` the list's
  compound, so every assigned row names its second observation. The rows it
  takes are the dim ones: on a customer chamber dataset they were 5 to 44% of a
  batch's assigned rows and under 5% of its assigned intensity.
  `config.tiering` records rule set 9 (assignment quality plan, step 3.4b).

- **The peak inspector is more compact and has a column of its own, and the
  tier chip names the tier alone.**
  - **Find more**, the composition search, starts from the focused sample's
    chemistry profile: left empty, its m/z precision and formula range are
    the window and the grid a run of the sample would search at, and the
    fields show them.
  - **The time series** draws its legend inside the plot, so it lines up
    with the spectrum above it.
  - **Hover text:** every key of the evidence grid, the line under the
    formula, the isotopologue columns, the verdict buttons and *use this*
    say what they are, and the tier chip says what its tier means. The
    help cards are shorter, and *Why this tier* has one of its own.
  - **The Sample tab** puts the inspector in a column of its own, the tab's
    full height, beside the spectrum over the time series (or the
    composition search). The column's width is remembered, and the
    spectrum's share of the rows keeps the split set before.
  - **The tier chip** no longer prints the evidence beside the tier as a
    percentage, which read as the chance that the assignment is right.
    Hovering the chip gives the evidence, and the inspector shows it beside
    the fit score.
  - **The inspector** names a row's isotope once, in the line under the
    formula, rather than again in the evidence grid.
  - **Verifying in the inspector:** each verdict opens a small dialog for an
    optional note, and *Confirm*'s also asks for the evidence level. The
    card no longer shows either field for every peak.

- **The formula search can take a peak a reference list matched.** A run
  that searches formulas now holds an election on every peak it assigned
  from a reference list. The list's compound is one candidate beside the
  formulas the element ranges hold for that mass, and its place on the list
  counts for it: a closed-shell rival takes the peak only where its
  evidence, fit times chemical plausibility, is more than twice the
  compound's and ahead of it by more than a tie, and where it also explains
  the compound's own isotope lines that track it, such as a siloxane's
  silicon lines. The rival's row then lists the compound first among its
  alternatives, marked `displaced_by_rival`, so promoting it restores the
  list's reading, and records the weighing in `provenance.list_reading`. The
  compound's isotopologues leave with it. A compound of the sample's target
  library keeps its peak, and its rivals still count. A kept compound names
  the rival it was held against in `provenance.grid_rivals.held_against`,
  and the run counts the peaks rivals took and the ones they did not in
  `search_scope.list_hits`.

- **A compound matched from a list meets the formula search's rivals for its
  peak.** When a run searches formulas, it now also asks the search about
  every peak it assigned from the target library or a reference list: the
  formulas the element ranges hold for that mass are scored beside the
  list's, and the closed-shell ones the evidence cannot tell apart are added
  to the row's candidate density. The density rule then holds such a row at
  candidate unless a second ionization channel committed the same neutral,
  and its reason names the rivals. Radicals do not count. The row records
  `provenance.grid_rivals`, and the run records `search_scope.list_hits`.

- **The peak assignment engine is version 0.5.0**, and results from it are
  not comparable with a 0.4.0 run of the same sample. The version is stamped
  on every run this server computes, so the two are told apart in the run
  selector and in any export; a sample assigned before the upgrade keeps its
  old run and is re-assigned to get the new one. What changed under it is how
  a committed row earns its tier: the fit judges a candidate at the sample's
  own mass width and noise, the mass gate calibrates on the run's own
  commits, a neutral seen through two channels corroborates itself, a
  compound matched from a list competes with the formula search, a peak an
  assigned compound's isotope pattern predicts is read as its isotopologue,
  and every committed row says why it holds its tier. Measured against a
  reference engine on 43 samples from four instruments and four ionization
  chemistries, the share of assigned rows the reference contradicts is 0.7 to
  3.8% on the Orbitrap sets and 2.7 to 5.1% on the time-of-flight sets, and
  on every set the assigned rows the reference commits on are confirmed to
  within 20%.

- **A halogen molecule read through a halide is no longer held at assigned.**
  IBr read through bromide is the polyhalide anion IBr2-, which a halide source
  makes from the halogens of the air it samples and from its own, so a run now
  caps at candidate a row whose neutral is made only of halogens (I2, IBr, ICl,
  Br2) when it is read through a halide or dihalide channel, and its
  isotopologues follow. The row keeps its formula, the tier reason is
  `polyhalide_cluster` ("polyhalide: air or source" in the peak inspector), and
  a second ionization channel does not lift it. A compound of the workspace's
  target library is exempt. `config.tiering` records rule set 5.

- **A peak whose ion another molecule explains as well is no longer held at
  assigned, whatever the reagent.** Two readings of one ion - dimethylformamide
  with a proton and acrolein with ammonium, a bromide cluster and the
  deprotonated molecule that holds the hydrogen bromide - have the same mass,
  isotope pattern and fit. A run now caps at candidate a row whose ion also
  reads as a closed-shell molecule through another of its channels, unless a
  second channel committed the same neutral, and its isotopologues follow. The
  reason is `ambiguous_nitrogen` where the two readings put a different number
  of nitrogen atoms on the compound, two nitrogen-carrying adducts against each
  other included, and `ambiguous_adduct` ("ambiguous adduct") where they do not.
  A reading that is a radical is no rival, and a compound of the workspace's
  target library is exempt. Where a second channel, the target library or a
  radical settles the question, the row says which (`same_ion_settled`, "same
  ion, settled"). `config.tiering` records rule set 6.

- **A row under the top tier names the band its evidence falls short of,
  first.** The tier is read off the evidence (fit x plausibility) before any
  rule, so a row the bands put below assignability used to list only what it
  stood on - a second channel, no close rival - with nothing saying why it
  stood low. Its first reason is now `evidence_band` ("evidence band"), such
  as "evidence 8% (fit 8% x plausibility 100%) is under the candidate band of
  45%".

- **An ionization mode that declares a channel its chemistry profile also
  opens searches it once, and the channel stays secondary.** Searched twice,
  every reading through it came back as another reading of its own ion.
  Declaring a channel lets the run search it and match target compounds
  through it; it does not make an opportunistic reagent, such as carbonate on
  a nitrate source, the mode's own. An uncorroborated winner through it is
  still held at candidate, as on a mode that does not declare it.

- **A nitrate cluster of a neutral with no oxygen is no longer held at
  assigned.** Nitrate holds on to a molecule by hydrogen bonds from its
  oxygen-bearing groups, so a run now caps at candidate a row read through a
  nitrate channel (the plain or 15N-labelled ion, or its clusters with nitric
  acid) whose neutral carries no oxygen, and its isotopologues follow. The row
  keeps its formula, the tier reason is `oxygen_free_cluster` ("no oxygen to
  cluster on" in the peak inspector), and a second ionization channel does not
  lift it. A compound of the workspace's target library is exempt; a formula
  from a reference list is not. Carbonate clusters are not judged this way.
  `config.tiering` records rule set 4.

- **A peak an assigned compound's isotope pattern predicts is read as that
  compound's isotopologue, and an isotopologue whose mass error misses its
  parent's is no longer held at assigned.** A run caps a monoisotopic row at
  candidate when a committed neighbour's isotope pattern predicts a line on
  its peak and the peak is no more than twice that line's height. Where the
  neighbour is held at assigned, the run now reads the peak as the
  neighbour's isotopologue instead, at candidate, with the formula it had
  committed there as the row's first alternative. The peak keeps its reading
  where it is a compound of the target library, where another channel of the
  run committed its neutral, where the neighbour already holds a line there,
  or where its mass error does not follow the neighbour's. The claimed row's
  own isotopologues go with it where the neighbour's pattern predicts their
  lines too, and are left unassigned where it does not, and the mass gate,
  the cross-channel pass and the tiering pass then run again over what the
  claims left. Whether an isotopologue follows its parent is now judged with
  what its line can deliver. Within the instrument class's precision it
  tracks and corroborates, as before. Beyond that, but within what the line's
  own signal-to-noise and a peak close beside it explain (read off the file's
  resolving power), it is in doubt: held at candidate, and never taken lower
  for its distance from the calibration. Beyond that too, it is capped like
  any other row and held at candidate at least. `config.mass_calibration`
  records how the isotopologues followed (`isotopologues`), what their lines
  were read with (`lines`) and the rows each verdict held (`capped_in_doubt`,
  `capped_untracked`), and a row's `mass_gate` block records its `tracking`.
  `config.tiering` (rule set 3) records `claimed`, `claimed_with_their_lines`,
  `released`, the rows `held` back by reason and the `claim_rounds` the run
  took, and a claimed row carries `provenance.envelope_claim`. The tier
  reasons gain `envelope_claim`, `isotopologue_in_doubt` and
  `isotopologue_untracked`, which the peak inspector names.

- **A sample whose target library is too thin to measure a mass offset is
  scored at the offset its reagent ions show.** Both assignment stages score a
  mass error from the offset the target library's matched lines put the sample
  at, and a sample matching fewer than eight of them was scored as if it sat
  on its nominal masses, however far off it was. Where that happens, the run now
  scores the sample at the median mass error of the lines the reagent pre-pass
  claimed, if at least three were claimed and the median is larger than the
  width the sample is scored at; the width stays the instrument class's. It is
  the median of every claimed line, isotopologues included, not the correction
  the pre-pass claims against: that one comes from the source's brightest ions,
  which on an Orbitrap can sit a ppm or two from where the rest of the spectrum
  does. A library that fits its own offset keeps it, because the reagent lines
  sit at the low end of the range and need not agree with it.
  `config.pattern_scoring` records `mu_source: reagent` where the offset came
  from them, and `reagent_lines` and `reagent_mu_ppm` wherever the pre-pass
  ran. The batch-wide untargeted search runs no pre-pass and is unchanged.

- **The assignment mass gate caps a target library's line off calibration like
  any other.** A run caps a committed row more than three widths from its own
  fitted mass calibration at candidate, and more than six at below
  assignability, unless something beyond the mass fit stands behind it. A
  compound of the workspace's target library counted as such corroboration, so
  none of its lines was ever capped. A list names a compound, not where each of
  its lines has to sit, and the lines that exemption held at the top tier were
  the ones a mass error has reason to doubt: isotopologues three widths off a
  monoisotopic row on calibration, a weak M+2 or one half of a partly resolved
  pair. Only an isotopologue that tracks its parent's mass error now exempts a
  row; a library's rows still anchor the calibration they are judged against.
  `config.mass_calibration` records `capped_curated`, the library rows the gate
  capped, and a library row an isotopologue tracks records
  `corroborated_by: isotopologue` rather than `curated`.

- **The assignment mass gate judges a row at its own m/z where the run's
  calibration drifts with mass.** A run measures its mass calibration over its
  own corroborated commits and caps an uncorroborated row that sits more than
  three widths from it. That centre was one offset for the whole range, and on
  an Orbitrap the residual below about m/z 120 is closer to a fixed offset in
  mDa, which grows in ppm as the mass falls: on one instrument every sample's
  commits sit near 0 ppm above m/z 120 and at -1.4 ppm below m/z 80, so a
  small ion on calibration read four widths off it. The run now also fits
  `ppm = a + b * 1000 / mz` over its committed monoisotopic rows and judges at
  that line where peaky's rules accept it: the slope beyond three standard
  errors, the residual RMS at most 0.8 of the constant model's, `|b|` at most
  0.5 mDa, five kept rows in each half of the fitted range, and the centre
  held at the edges of the m/z the rows covered. Anything else keeps the
  constant centre exactly. The width stays one number, floored by 0.03 mDa at
  low mass where a trend is judged. `config.mass_calibration` records the
  `centre` it judged at (`trend` or `constant`), the `trend` and the rule that
  refused one (`trend_refused`). In `mascope_tools`, `mass_accuracy` gains
  `fit_mass_trend`, `MassTrend` and `trend_width_floor_ppm`.

- **A reference list's match now has its nitrogen count questioned like a
  search result's.** The reagent-nitrogen rule caps a reading whose ion reads
  equally well as a neutral with a different nitrogen count, the nitrogen
  moved between the analyte and a reagent that carries it, unless a second
  ionization channel saw the same neutral. It read the finder's same-ion
  alternatives, which a Stage A row never had, so a formula from a loaded
  reference list went unquestioned: dimethylformamide through `+H+` took peaks
  that are equally acrolein through `+NH4+`. A reference mirror's row now
  carries the other readings of its ion that the untargeted search would have
  held - built under the run's element box and heuristic filter, stored as
  `same_ion` alternatives ahead of its rivals, with the row's own fit and mass
  error - and the rule asks its nitrogen count from both sides, since a list,
  unlike the election, can put the nitrogen on the analyte. A compound of the
  workspace's target library stays exempt. The automatic assignment at sample
  ingest, which folds Stage A's rows into the batch ledger without a run, now
  runs the same check through the channels a run would read, so the batch
  ledger does not show such a row as assigned where a run holds it at
  candidate. An imported ledger is untouched. `config.cross_channel` counts the
  reference rows among the ambiguous and capped readings as
  `ambiguous_nitrogen_mirror` and `capped_mirror`. In `mascope_tools`,
  `heuristic_filter.propose_same_ion_readings` builds such a family for any
  reading, and `grid.admits` asks whether a search's grid would hold one
  composition.

- **"Satellite" means a signal artifact in the assignment layer, never an
  isotopologue.** Peak detection uses the word for the FT side lobes it flags
  around an intense peak, and the assignment engine, manual curation, the peak
  inspector, the SDK's docstrings and the developer docs had drifted into
  calling isotopologue rows satellites as well. They now say isotopologue, and
  the inspector's undo note counts "isotopologues" rather than "isotopologue
  satellites". Two recorded values change with the word. A run's
  `config.cross_channel` counts the isotopologue rows the reagent-N rule capped
  as `capped_isotopologues`, beside step 2.4's tiering counts of the same name;
  runs written before this carry that count as `capped_satellites`, and nothing
  in Mascope reads it back from a stored run, so a script reading stored run
  configs should accept either name. A row stripped by a manual override now
  records `provenance.manual.action` as `demote_isotopologue`; rows demoted
  earlier carry `demote_satellite`, and both the restore and the inspector read
  either as a demotion, so undoing an older override still puts its
  isotopologues back. In `mascope_tools.composition.reagents`,
  `ReagentHit.is_satellite`, `DEFAULT_SATELLITE_MIN_RELATIVE`,
  `DEFAULT_SATELLITE_MAX_EXCESS` and the claim's `satellite_min_relative` /
  `satellite_max_excess` parameters take their `isotopologue` names.

- **Every committed peak assignment now says why it holds the tier it holds.**
  `provenance.tier_reasons` is a list of `{rule, detail, caps}`: a row that was
  demoted names what took it, and a row that was not names what it kept its tier
  on. The evidence bands are unchanged and remain the floor - the new rules only
  ever demote, so no row ends above what its evidence earned.

- **The peak inspector shows why an assignment holds its tier.** Under *Why
  this tier* it lists each reason the run recorded - the rule by name, the
  run's own sentence about the row beneath it, and a mark on every reason that
  holds the tier down. An isotopologue follows its M0, so the M0's reasons are
  shown beneath its own. A row no rule judged - an imported run, a run from
  before the reasons existed, a row assigned by hand or served from the batch
  ledger - shows no list.

- **The assignment launchers let you choose the chemistry a run searches
  under, and say what it will be.**
  - **Choosing it:** *Assign peaks* and the batch's *Search untargeted* offer
    the chemistry profile (how the sample was ionized) and the chemistry
    context (what was sampled), both on *Auto* by default.
  - **What Auto means:** each launcher says what *Auto* resolves to for the
    sample, or for each group of the batch's samples. Where the samples share
    them, the formula range and m/z precision fields show the grid and the
    window the run would search at.
  - **A warning:** a named profile of the other polarity from the samples is
    flagged.
  - **Remembered:** the choice is kept with the other launch settings, and
    *Reset to defaults* puts both back on *Auto*.
  - **On the run:** a run in the run selector names the profile it searched
    under. Hovering the name shows the context, the element grid, the m/z
    window and the extra channels searched.
  - **API:** `GET /api/params` lists the profiles and contexts a run may name.
    `GET /api/peak-assignments/sample/{sample_item_id}/profile-preview` and
    `GET /api/peak-assignments/batch/{sample_batch_id}/profile-preview`
    resolve them without starting a run, with each answer's element grid
    (`element_ranges`) and m/z window (`mz_precision_ppm`, from the samples'
    instrument class).

- **The peak inspector shows where an assignment's mass error sits, and the
  other readings of its ion.**
  - ***mass z***, beside the m/z error, is the row's distance from the run's
    own mass calibration at its m/z, counted in the calibration's widths. It is
    marked when it is past the distance the mass gate caps a row at.
  - ***Same ion, read another way***, under *Why this tier*, lists the neutrals
    the same ion reads as through the run's other channels. No mass or isotope
    pattern tells those readings apart.
  - The close alternatives now mark a same-ion reading, the reading an
    isotopologue claim replaced, and a list compound the formula search took
    the peak from.

- **Reagent and artifact peaks have chips of their own in the assignment
  ledger.** A peak the ionization source made, or a ringing side lobe, used to
  show as a pale *unassigned* chip with a small icon, and was filtered and
  sorted among the peaks nothing explained. It now shows a *reagent* or
  *artifact* chip. The strip above the ledger counts each role apart from the
  tiers and from the other, and the tier column sorts them after the tiers.

- **A run now measures its own mass accuracy and says where each of its
  assignments sits in it.** A sample's assignments do not scatter around zero
  ppm; they scatter around the offset that acquisition sat at, with the spread
  that instrument achieved that day. Both are now fitted from the run's own
  corroborated assignments - the ones a curated identity proposed, or whose
  isotope envelope the spectrum confirmed, counting an isotope peak as
  confirmation only when its own mass error tracks its parent's within the
  instrument's precision, since on a crowded spectrum a peak that is nobody's
  isotopologue lands inside the matching window by coincidence - and every
  assigned peak records
  `mass_z`, its distance from that centre in the run's own widths. An
  assignment resting on the mass fit alone and sitting more than three of those
  widths out is capped at "candidate" (reason `off_calibration`) and more than
  six at "below assignability"; the formula stays on the peak, because what is
  withdrawn is the confidence, not the reading. A corroborated assignment is
  never demoted for its mass error, and a run with too few corroborated
  assignments to measure a calibration gates nothing and records that it stood
  down. The run stores the calibration beside the scoring it searched at.

- **A sample's mass offset is no longer reported as zero when it was never
  measured.** `mascope_tools.composition.fit_mass_accuracy` answered `(0.0,
  None)` for a sample with too few matched ions to fit anything, so a caller
  could not tell "this sample is centred" from "nothing was measured here" -
  opposite claims, differing by more than an Orbitrap's whole accuracy. The
  offset and the width are now reported separately, each absent where it was
  not measured, so a caller decides for itself what to do about a sample whose
  accuracy is unknown instead of being handed a zero that looks like a
  measurement. Both still need the same number of anchors: an offset looks like
  the easier of the two to measure and is not, because an anchor set too small
  to say how wide it is cannot say where its centre is either.

- **An untargeted assignment is now judged the way a database assignment is,
  and "assigned" means the same thing on both.** The untargeted search scored a
  formula by averaging its errors over the isotope lines it found, so a formula
  that predicted three lines and found one scored as well as one that predicted
  one and found it - and a peak with nothing but its own line, which is 80-99%
  of what the stage commits, could be called assigned on its mass alone. Every
  formula the search commits to is now measured again as an ion against the
  sample's own spectrum: a predicted line that is missing where the noise says
  it should have been visible counts against the assignment, one below the
  noise does not, and the mass is judged at the width the instrument actually
  delivers rather than at a fixed five parts per million. The same measurement
  now also decides which reading of a peak wins, so a formula whose lines
  cannot be in the spectrum stops taking peaks from one whose lines are there.
  Measured against a reference engine on 43 samples: the share of assigned-tier
  rows the reference contradicts falls on every Orbitrap set (73% at the start
  of this work, 41.5% after stage 1, 35.4% now on the sparse set; 57%, 24.3%
  and 18.9% on the dense one), what the reference confirms is unchanged or
  better, and confident and contradicted rows now score differently enough to
  tell apart. Fewer rows are called assigned as a result - a third of them on
  the dense set - and no row loses its formula, only the confidence attached to
  it. A time-of-flight sample gains 300-700 committed analytes, because its
  masses are no longer judged against an Orbitrap's precision. Re-assign a
  sample to get the new reading; existing runs are unchanged.

- **The peak assignment engine is version 0.4.0**, and results from it are not
  comparable with a 0.3.0 run of the same sample. The version is stamped on
  every run this server computes, so the two are told apart in the run selector
  and in any export; a sample assigned before the upgrade keeps its old run and
  is re-assigned to get the new one. What changed under it is the whole of the
  search: the element ranges and mass window now come from the ionization
  mode's chemistry rather than from one unbounded default, the source's own
  reagent clusters and ringing artifacts are labelled before any formula is
  proposed, a committed formula claims its own heavy-isotope isotopologues, two
  candidates that describe the same ion are decided by policy instead of by
  enumeration order, and every unexplained peak is searched rather than the 300
  brightest. Measured against a reference engine on 43 samples from four
  instruments and four ionization chemistries, the share of assigned-tier rows
  the reference contradicts falls from 73% to 42% on the sparse Orbitrap set
  and from 57% to 24% on the dense one, and the share of the reference's own
  confident peaks recovered with the same formula rises from 39% to 96% and
  from 12% to 95%.

- **The untargeted composition search enumerates the formulas its element
  ranges allow once per mass band instead of once per peak.** It walked the
  element-count tree from the root for every peak, using that peak's mass window
  as the pruning bound - so the same tree was walked thousands of times for one
  spectrum, and on the densest gate sample that was 90% of the stage's time.
  The compositions a set of element ranges allows do not depend on the peak;
  only the window into them does. They are now enumerated once, sorted by mass,
  and each peak is answered by bisecting into them, in ascending mass bands so
  that a wide element box over a TOF's mass range never has to be held whole.
  Searching a whole spectrum went from 133 to 39 seconds on the densest TOF
  sample and from 27 to 5.6 on the densest Orbitrap one, which is what makes
  searching every peak affordable. Answers are unchanged, with one deliberate
  exception: where a peak has more candidate formulas than the result cap
  allows, the ones kept are now the closest in mass rather than whichever the
  search happened to reach first.

- **A reagent row reads like a row: it shows its ion, and an ion's isotope
  lines are its family.** A peak the source made names its ion and no
  compound, and the assignment ledger's formula column read only the compound,
  so a reagent row showed a dash where a reader looks first, and the inspector
  headed it "Unassigned". The column and the inspector's headline now show the
  ion, written with its charge as an analyte's ion is (`Br-`, `C16H10+`; the
  pre-pass wrote it bare, which read as a neutral). The pass also wrote each
  line of a claimed ion's isotope pattern as a reagent row of its own, so the
  ledger listed an ion's heavier lines beside it as more unexplained source
  peaks. Each line now names the ion's monoisotopic row as its owner, keeping
  the reagent role, and carries how far its height sits from the pattern's
  prediction; the ledger folds the lines under the ion, counted in its +N
  marker, and the inspector lists them in its isotopologue table with their
  predicted abundances. A fragment's lines fold under the fragment the same
  way. No tier and no count moves: the reagent chip still counts every peak
  the source accounts for. Assigning a compound to an ion's peak by hand now
  unassigns its lines with it, as it does an analyte's isotopologues. An
  imported run's reagent rows stay rows of their own - the import still
  accepts an owner only on an isotopologue. The batch-peaks ledger reads a
  reagent peak the same way (below).

- **The batch-peaks ledger reads a peak the source made as the ion it is.**
  A batch peak whose members the reagent or artifact pass claimed carried no
  formula to vote on, so it read as unassigned. Where more of its members were
  claimed than assigned a formula, its consensus now takes the role they
  carry, with their ion: the Formula column shows the ion
  (`Br-`), the tier column the *reagent* or *artifact* chip, the strip above
  the ledger counts it under that chip, the tier filter narrows to it, and an
  ion's isotope lines fold under it as an isotopologue folds under its
  compound. The ledger's CSV export and the API's ledger rows carry the role
  as `consensus_role`. A sample's count of assigned members in the sample
  browser still counts formulas alone, and the batch untargeted search no
  longer writes over a reagent member. A ledger folded before this reads its
  reagent peaks once rebuilt, since the fold did not record their ions
  (assignment quality plan, step 3.4d).

### Fixed

- **An isotope keeps its colour when the match tab reloads the same ion.** The
  spectra chart picks each isotope's colour as it draws the trace and writes it
  back onto the row, and the store meant to carry that colour over the rows a
  reload replaces. It read the colour off the list it was in the middle of
  reassigning, which the same function had already emptied, so every reloaded
  row came back colourless and the swatch in the rating dialog went blank until
  the socket re-streamed the spectra. The store now reads the colours off the
  rows it is replacing, taken before the reset. Removing an ion's instrument
  params blanked the swatch by a second route, which the same reload also fixes:
  it started one reload without waiting for it and then a second, and because a
  reload clears the isotopes before it awaits anything, the second found no rows
  to read the colours off. It now reloads once, which also stops the spectra
  being fetched and re-streamed twice.

- **A sample's properties survive a write that does not finish.** `.props`
  was rewritten in place, so a process that died between truncating it and
  writing the new content left the file empty - and it holds the sample's m/z
  calibration fit, which costs a refit rather than a reread. The properties
  are now written beside the old ones and renamed over them, through the same
  helper the runtime state file uses: the content is flushed to disk before
  the rename, each writer gets its own temporary, the file keeps the
  permissions it had, and on Windows the rename waits out a reader holding the
  file open instead of failing the write.

- **`-H-` means what the notation says.** The composition library read `-H-`
  as deprotonation, one electron mass off the anion and the opposite polarity
  from the one the mechanism validator stores it under: a hydride removed
  leaves a cation. It now follows the grammar like every other mechanism, so
  `-H-` is the `[M-H]+` of a charge-transfer source and deprotonation is
  `-H+`, as the notation help has said since July. No deployment stored a
  `-H-` row, so no assignment on a server changes; the evaluation scripts under
  `tooling/score_eval` that spelled deprotonation the old way now write `-H+`.
  **Breaking for callers of `mascope_tools.composition.utils.parse_ionization`**
  that spelled deprotonation `-H-` themselves: peaky did, as a workaround from
  the time `-H+` was read as a cation, and that fix and this change reach it
  in the same `mascope-tools` release, so peaky drops the workaround and
  requires that release.

- **A target library entry keeps its own line however its formula is
  written.** Stage A compared candidates' formulas as text, and a loaded
  reference list writes its neutrals in Hill order while a library holds what
  a person typed. A monitor's `CH3COOH`, `NH3` or `H2SO4` met the list's
  `C2H4O2`, `H3N` or `H2O4S` on its own peak as a second hypothesis: the tie
  between the two fell to alphabetical order, so the list's copy took the line,
  the library's entry sat beside it as an alternative, and the candidate-density
  rule counted the copy as a rival and capped the row. Stage A now compares a
  formula's composition, and a reference list's copy of a reading the library
  makes on the same peak through the same mechanism is dropped before the peak
  is arbitrated: the library's row owns the line and the list's names ride
  along in its provenance. On the assignment gate this was 27 rows on three
  sets, 12 of them capped.

- **A labelled ion is now read from its labelled line, and Stage A no longer
  writes an isotopologue whose ion won no main peak.** A labelled reagent's atom
  is written in brackets like any substituted isotope, so for a 15N-nitrate ion
  the engine took the one line without a bracket for the ion's monoisotopic
  line: the reagent's unlabelled remainder, 2% of the labelled line and one mass
  unit below it. The ion's own line was then its "M+1", and where the remainder
  found no peak, that line was an isotopologue of an M0 that won nothing and was
  written with no owner. A labelled ion's monoisotopic line is now the one whose
  brackets name exactly its labels. And an isotopologue whose ion did not win
  its monoisotopic peak is left out, the rule the untargeted stage already kept
  for its own rows: such a row said a peak belongs to an envelope whose ion the
  ledger never commits, and the peak now goes to the untargeted stage instead.

- **A peak assigned by hand from the composition search now counts a labelled
  ion from its labelled line, as the assignment engine does.** Committing a
  search result to a peak records which isotopologue of the ion the peak is,
  counted from the ion's monoisotopic line, and the search pane took that line
  to be the one isotopologue formula without a bracket. For a 15N-nitrate ion
  that is the reagent's unlabelled remainder, 2% of the labelled line and one
  mass unit below it, so the ion's own line was committed as its "M+1" and the
  remainder as its "M0". The monoisotopic line is now the isotopologue whose
  brackets name exactly the labels in the ion's formula.

- **The isotopologue tables now count a labelled ion's lines from its labelled
  line.** The peak inspector's isotopologue table, the ledger's unfolded
  isotopologue rows, the assignment time series, and the match tab's isotope
  table and spectrum headings labelled each line by the isotopes in its
  brackets, and the line without a bracket "M0". A labelled reagent's atom is
  bracketed like any substituted isotope, so for a 15N-nitrate ion the reagent's
  unlabelled remainder, 2% of the labelled line and one mass unit below it, read
  "M0", and the ion's own line read "[15N]". Each line is now labelled by how it
  differs from the line whose brackets name exactly the ion's labels, the M0 the
  assignment engine counts from: that line reads "M0", its 13C line "[13C]", and
  the remainder "[14N]", its labelled atom at 14N. An ion without a label reads
  as before. A run stored before the engine counted a labelled ion from its
  labelled line keeps the rows it wrote, so where it made the remainder the
  family's M0 row, the table now labels that row "[14N]"; re-running the sample
  commits the labelled line as the M0.

- **The match tab now opens on the ion's monoisotopic line rather than its
  lightest one.** The spectrum the tab drew first, and the isotope row it showed
  as the selected one, were the first of the ion's isotopes in m/z order. For an
  unlabelled ion that is the M0 - a bromine or chlorine cluster included, whose
  M0 is its lightest line and its tallest line an M+2 or beyond. A labelled
  reagent's atom is bracketed like any substituted isotope, so for a 15N-nitrate
  ion the lightest line is the reagent's unlabelled remainder, 2% of the line
  the ion is measured by and one mass unit below it, and the tab opened on the
  remainder. Both now read the M0 the way the assignment engine's
  `monoisotopic_row` does: the line whose brackets name exactly the ion's
  labels, with the lightest line standing in where no line carries the marker
  that tells them apart. An unlabelled ion opens where it always did. One
  spelling still reads differently on the two sides: where an imported run
  wrote its M0 in the ion's own caret notation rather than in brackets, the
  tab opens on that line while the run's own rows count from the line below
  it. The isotope table's *Substitution* header also loses the tint of a
  sorted column. The table declared itself sorted by a field the isotope rows
  do not carry, so the comparator never moved a row and the tint announced an
  ordering that was not there; the rows were, and remain, in m/z order.

- **A loaded reference database no longer widens the mass width a TOF sample is
  scored and gated at.** Stage A matches a reference list's formulas in the
  same frame as the workspace's target library. On a TOF most of those pairings
  are lines the wide match window reaches by chance.
  - **Scoring width.** It was fitted over every line Stage A matched. With the
    shipped seed loaded, over 90% of those lines were the seed's, and the width
    both stages score at more than doubled on every TOF test set (one went from
    2.6 to 6.5 ppm). A candidate several ppm off then scored like a correct one,
    and thousands of untargeted elections moved.
  - **Mass gate.** It counted every Stage A row as corroborated by its curation.
    The seed's chance lines therefore widened the gate's own calibration and
    were exempt from its cap.
  - **Now.** The width is fitted over the target library's lines alone, and only
    the target library's rows count as curated. A reference list's row is
    corroborated the way a search result is, by an isotopologue that tracks it.
    Without one, a row off calibration is capped, on the run-less ingest fold as
    well as in a run.
  - **Fallback width.** A sample whose target library matches too few lines to
    fit a width is now scored in Stage A at the instrument class's width, as the
    untargeted stage already was, instead of at a generic 2 ppm.

- **An isotope pattern is now anchored on the ion's own line, so a bright peak
  is no longer lost to a faint neighbour two mass units above it.** The matcher
  normalised a predicted envelope to the predictor's first line and matched that
  line before any other. Isotope predictions come back ordered by abundance, so
  for an ion with no heavy-isotope-rich element that line IS the monoisotopic
  one and the assumption held by accident - but for a dibromide the first line
  sits two mass units above the ion. The envelope was then anchored on whatever
  small peak happened to be there, and the real peak measured thousands of
  percent too bright for its own monoisotopic line and went unmatched, while the
  pattern still scored well enough to win. The peak the candidate was proposed
  for got no assignment at all. On a bromide-source Orbitrap that cost 21 peaks
  their assignment across six samples, some of them thousands of counts.
  Anchoring on the monoisotopic line - the peak the composition search started
  from - removes the class. Two requirements go with it, because anchoring
  separated what used to be one row: a pattern is evidence only if both the
  ion's own line and the line the prediction leads with are observed, and a
  candidate whose pattern scored nothing is not committed at all. Without them
  the same phantom returns from the other side, winning the peak it used to
  swallow with no isotope envelope behind it.

- **An untargeted assignment could be committed carrying another composition's
  isotope pattern.** The candidates and their matched envelopes were ranked by
  two separate sorts, one of them unstable, which agree only while no two
  candidates tie on the pattern score - and a tie is ordinary, since every
  candidate whose envelope matched nothing scores the same. Where they
  disagreed, the committed row took a runner-up's matched masses, intensities
  and errors: its isotopologues, its mass error and its fit all belonged to a
  different formula. Both lists now come from one computed order.

- **A labelled reagent's own atom no longer breaks the untargeted search.**
  Keeping the isotope label on a mechanism like `+^NO3-` put the reagent's
  `^N` into the ion formulas the finder builds, and pyteomics - which every
  element-counting helper hands a formula to - cannot parse the caret symbol
  at all, so a 15N-nitrate sample failed its run outright on the first
  isotopologue. `to_pyteomics` now converts the caret form as well as the
  bracket-first one, and the ion formula is rebuilt in the notation it arrived
  in rather than pyteomics', so an isotopologue of a labelled ion carries both
  labels (`[13C]C14H13O10^N-`). Two other callers that would have raised the
  same way - the candidate sort key and the isotope-label extraction - are
  fixed by the same change.

- **Deprotonated candidates are scored at the anion mass, and a labelled
  reagent adduct keeps its label in the untargeted search.** The composition
  finder read the trailing sign of a mechanism notation as the ion's charge,
  so `-H+` (deprotonation) produced a cation and every deprotonated candidate's
  predicted monoisotopic peak sat two electron masses light - a 2-5 ppm phantom
  mass error that biased the winner towards wrong formulas under a wide window
  and mis-tiered the right ones under a tight one, on every negative-mode
  chemistry. The trailing sign is now the charge of the moiety added or
  removed, and the ion's charge follows from the direction. The same parser
  also dropped the isotope label from a bracketed mechanism (`+[15N]O3-`, the
  explicit form of `+^NO3-`), massing the 15N-nitrate reagent as the unlabelled
  one, 0.997 Da light, so every candidate on that channel fitted the wrong
  adduct mass; the label is now kept, and a labelled isotope the finder cannot
  mass is refused instead of silently unlabelled. Both affect the peak
  assignment engine's untargeted stage and the on-demand composition search.

- **The Ionization Mechanisms tab of Edit Ionization Settings sits still.**
  The examples under the mechanism field sit under it rather than beside it,
  on a line of their own, with what is wrong or how the mechanism will be
  stored on a line below that is cut short rather than wrapped, so the dialog
  no longer widens and narrows as you type; the table takes the height the
  dialog leaves and scrolls within it, so the dialog no longer scrolls a few
  pixels; the lock on a shipped mechanism lines up with the trash button of
  the others; and the shipped mechanisms are listed first, the ones added on
  the server after them.

- **Edit Ionization Settings refuses a mechanism the server already has, in
  either spelling.** Typing one that exists - `[M-H]-`, or its legacy
  spelling `-H+` - says so under the field and leaves Add off, rather than
  failing only once Add is pressed.

- **The Ionization Modes tab of Edit Ionization Settings scrolls once.** Its
  table was sized by a fixed guess at the room left in the dialog, which
  overshot it, so on a short screen the table scrolled inside a tab that
  scrolled too - by more when the create form wrapped in a narrow window. The
  table now takes the height the form and the search leave and scrolls its own
  rows, as the mechanisms table does; only when a wrapped form leaves it less
  than its header and a row does the tab scroll instead. The mechanisms table
  keeps the same floor, where on a very short screen it had shrunk away with
  no scrollbar to reach its rows.

- **An expanded result of the composition search can be scrolled through.**
  Expanding a candidate with a long isotope pattern and scrolling down snapped
  the view back to the top, so the rest of the pattern could not be read: the
  results table renders only the rows in view, sliced by a fixed row height,
  and the pattern nested under the candidate was as tall as the pattern. The
  candidate's isotope lines now unfold as rows under it, the way the peak
  ledger unfolds isotopologues, each with its abundance, m/z, error and match
  score; a click on a line, or Enter on it from the keyboard, still previews it
  in the spectrum, and sorting keeps every candidate's lines under it.

- **The composition search answers for a wide element box under adducts far
  apart in mass.** A search enumerated every composition across the whole
  range of neutral masses its ionization mechanisms reach - 64 Da for a
  15N-nitrate, nitrate and deprotonation trio - and where the element box held
  more of them than one grid may, a CHNO box with S, Cl and Br at m/z 700 for
  one, it came back with no candidates at all. It now enumerates only the
  narrow window each mechanism reads, and each isotopologue line.

## [1.9.0] - 2026.09.24

### Added

- **A file whose name binds it to no ionization mode waits for a chemistry
  instead of failing.** That is a name with no mode's token, with tokens
  that match more than one mode of a polarity, or, for a file of both
  polarities, with a token for only one of them. It is converted and stored
  as before, and Raw files shows it as *Needs a chemistry* with no samples.
  The upload is reported as a warning rather than an error, to a paired File
  Agent's sponsor too, and the file is kept under **Needs attention** for the
  people answerable for the instrument. Select such files in Raw files,
  right-click, and **Choose chemistry**: pick a mode for each polarity they
  hold, and they are processed under those modes as if their names carried
  the tokens. Such a file often waits for a mode nobody has configured, so
  the dialog offers the ionization settings as well, and comes back with the
  same files selected and the mode just added among its options. The same
  corrects a wrong choice, rebuilding a file under the new modes, and gives
  a chemistry to a file that failed before its samples were made. Only the
  pipeline's own samples are replaced, and a file someone made a sample from
  keeps its m/z calibration.
  `POST /api/sample/files/bind` does the same and needs editor access to the
  instrument; it refuses a file being processed. A run that has recorded no
  stage for a day has stopped: Raw files says so, and processing the file
  again, or choosing its chemistry, takes it over. Re-processing a file, or
  processing it again on request, keeps the modes its samples have when its
  name matches no token, so a file given its chemistry by hand can be
  processed again too.

- **Raw files lists every instrument at once, and says which one each file
  came from.** The instrument selector has an **All instruments** entry.
  Listing them all was always the state the app started in, but nothing
  offered it and the list reassigned the first instrument after every load,
  so the first instrument picked was final. Choose it and the list spans
  every instrument you can see; the new **Instrument** column, first in the
  table and sortable like the others, says which is which. The column earns
  its place now that a file's name need not begin with its instrument: an
  upload reports the instrument it came from, and the file keeps its own
  name. Files appearing and changing on any of those instruments reach the
  list as they always did for one, including the first file of an instrument
  Mascope has never seen - which announces itself before its instrument
  exists, so before anything could be listening for it. The list follows
  those instruments only while it is on screen, rather than from every open
  tab.

- **The File Agent says what became of each file it uploaded.** "Upload
  succeeded" used to be its last word on a file, so it could not tell a
  processed file from one the server could not process. After each upload it
  now asks the server at a widening interval, for up to three hours, and logs
  a line for each stage it sees the file at: converted, bound, calibrated,
  and then processed, needs a chemistry, calibration failed or processing
  failed, each with the server's reason. The failures are warning or error
  lines, and a file the server could not be asked about is told apart from
  one it has no record of. The agent asks only a server that announces
  `files_listed_by_source_filename`: `GET /api/sample/files` then finds an
  upload by the name the file had on the agent's machine
  (`source_filename`) among the files the asking device uploaded
  (`uploaded_by_me`) and the server registered in the last so many seconds
  (`registered_within`), and `GET /api/version` answers a device token. A
  paired agent also sees its instrument's files however their instrument is
  spelled.

- **The browser uploads a file whose name carries no ionization mode token.**
  The upload used to refuse such a file and offer to rename it. It now goes
  through, with one note for the drop that such files may need their
  chemistry chosen in Raw files. The browser does this only when the server
  announces that it keeps such files: `GET /api/version` now reports the
  server's `capabilities`, including `files_uploads_without_ionization_token`,
  and the File Agent's pairing reads the same set. A server that cannot be
  read is asked again rather than taken to lack them. A name must still start
  with an instrument the server can place.

- **Files that need someone are kept as notifications until read.** When
  auto-processing leaves a file failed, needing a chemistry, or unmatched
  because its calibration failed, the people answerable for the instrument
  are told even if none of them is signed in: the uploader (for a paired File
  Agent, the person who sponsors its device) and the owners of the
  instrument's acquisition workspace. They find it under **Needs attention**
  in the notifications pane, counted on the home button's badge. One entry
  per instrument and kind collects the files until it is marked read, names
  the latest, and is marked resolved once none of its files is left in that
  state; deleting them resolves it too. Marking an entry read dismisses it,
  and one that took another file since it was shown stays. **Show files**
  opens them in Raw files. A server restart that interrupts processing is
  reported the same way. Entries read more than 90 days ago are deleted at
  startup. `GET /api/notifications` lists them, and
  `POST /api/notifications/read` marks them read, each as it was seen, or
  all at once (#1910).

- **Raw files shows how far processing got for each file.** Auto-processing
  records a status on every sample file it handles: converted, bound,
  calibrated, then done, needs a chemistry, calibration failed or failed. A
  file that ended with no samples, or with samples that were never matched,
  now says why, and hovering the status shows the detail. The Raw files table
  has a Status column and a server-side status filter, whose time window
  goes by when each file's status was recorded, and `GET /api/sample/files`
  takes `processing_status` (repeat it for several), so a File Agent can read
  back what became of its upload. When a method alternates scan ranges or scan
  modes within a polarity, the detail also says that peak detection pools
  those scan streams. A server restart marks the files whose processing it
  interrupted as failed, and a file processed again is marked queued before
  anything of it is replaced. A TOF file whose ionization mode has no
  calibration collection is no longer sent to matching, which refuses an
  uncalibrated TOF axis and used to end the run on a warning: it ends
  calibration failed, naming the missing collection. Files processed before
  this change carry no status. Each file also records when it was registered
  (`sample_file_utc_created`, which the file list sorts by), for listing
  recently added files (#482); files registered before this change have no
  registration time.

- **Each Orbitrap file's scan streams are recorded.** The converter groups a
  file's scans by what they measured: the fields of the scan filter (analyzer,
  polarity, data type, source, source fragmentation, FAIMS CV, scan mode, MS
  order, precursors and scan ranges) plus the FT resolution. It stores the
  groups in the file's `.props` as `scan_streams`, each with its scan count,
  its time span, how its scans are laid out between the other streams, and,
  for an MS1 stream, the acquisition parameters of its own scans. Nothing is
  processed per stream yet: peak detection still pools every MS1 scan of a
  polarity into one peak list. A file that pools more than one MS1 stream in
  a polarity, such as a method that alternates two scan ranges, is now logged
  at INFO. On the internal regression corpus that is one file in 182.

- **`mascope file scans <file.raw>` shows what a raw file measured.** It lists
  the file's scan streams, each with its scan count, blocks, time span and
  strongest peaks, and says when a polarity has more than one MS1 stream.
  `--json` prints the full census, parsed signatures and acquisition
  parameters included. A checkout reads the file itself; the operator CLI
  copies it into the running backend container, reads it there and removes
  the copy.

- **The MS2 centroid keys are under test end to end.** By default,
  `GET /api/samples/{id}/ms2/centroids` keys its spectra by the bare parent
  m/z, and the published SDK documents that shape. With `by_activation` it
  keys each one `"<parent m/z>@<activation>"`. A backend test now checks both
  shapes through the route itself. The SDK contract suite checks them with the
  published SDK against a live stack, so the nightly compatibility run catches
  a server that changes them. The demo bundle has no MS2 scans yet, so only
  the MS2 summary is checked there and the centroid tests skip.
  `MASCOPE_SDK_TEST_MS2_SAMPLE` points the suite at an MS2 sample on another
  stack. `docs/demo_dataset.md` describes what adding an MS2 acquisition to the
  bundle takes.

### Changed

- **A browser upload can name the instrument it came from, including one
  Mascope has never seen.** A file whose name starts with no instrument the
  server can place used to be accepted only under a name that said its own
  class - one containing `orbi`, `tof` or `api` - because the name was the
  only thing the browser sent. The upload dialog now reports the instrument
  you pick with the upload, the way a paired File Agent reports the one it
  watches, so it takes any name the server accepts: 1 to 64 letters, digits
  and hyphens. What the file is, an Orbitrap or a TOF acquisition, is
  decided by the file itself when it is converted. The files keep their own
  names - the dialog no longer rewrites them - and the server stores them
  under the same `<instrument>_<name>` as before. A name the server has no
  files for creates an instrument and its acquisitions workspace, so the
  dialog names it and asks you to confirm before it does.

- **Both raw-file readers report every per-scan statistics field.** The
  per-scan statistics a raw-file reader reports (`scan_statistics`, the
  twenty fields named after Thermo's `ScanStats`) held all twenty from the
  Thermo library and seven from OpenTFRaw, the default reader. OpenTFRaw now
  reports all twenty:
  - it also fills `ScanType`, the scan filter as OpenTFRaw renders it,
    `IsCentroidScan` and `ScanEventNumber`;
  - the UV, PDA and analog detector fields get the fixed values the Thermo
    library reports for mass spectra;
  - `PacketCount`, `SegmentNumber` and `CycleNumber` are empty (`null`)
    rather than missing, since OpenTFRaw does not expose them (#1527).

- **Both raw-file readers report each scan's whole trailer.** The trailer is
  the instrument's own table of per-scan acquisition settings, such as
  `FT Resolution:`, `AGC Target:` and `Ion Injection Time (ms):`. The Thermo
  library reported all of it (`scan_acquisition_settings`). OpenTFRaw, the
  default reader, reported five fields under labels of Mascope's own. So in
  `GET /api/sample/files/{id}/metadata`, each scan of `stats_per_scan` had 26
  keys on a committed sample file where the Thermo library gave 99, and
  looking a scan up by `"FT Resolution:"` raised a `KeyError`. OpenTFRaw now
  reports the whole trailer, under the Thermo library's labels and in its
  order. Values keep each reader's types: text from the Thermo library,
  rounded to the digits it displays; numbers, `true`/`false` and `null` from
  OpenTFRaw. The five labels of Mascope's own (`Ion Injection Time (ms)`,
  `Charge State`, `Precursor m/z`, `Isolation Width (m/z)`,
  `Collision Energy`) are gone. The trailer has its own
  `Ion Injection Time (ms):`, `Charge State:` and `MS2 Isolation Width:`, and
  an MS2 scan's precursor and collision energy are in its filter
  (`ScanType`).

### Fixed

- **The File Agent installer's documentation no longer says it is unsigned.**
  The installer has been code-signed since 1.8.0, but the instructions still
  told people to expect an unrecognized app and click through. They now name
  the publisher Windows shows, **Ultra Trace Systems Oy**, and ask the reader
  to check it before running the installer - which is what the signature is
  worth. SmartScreen can still prompt on a fresh release, because reputation
  accrues per file over weeks of downloads, so the way past it stays.

- **The File Agent's configuration file no longer says its instrument name
  may be left empty.** The comment written at the top of every
  `config.toml` offered that as a way "to keep the server reading the
  instrument from the file name alone", but the agent refuses to start
  without a name - the server files this machine's uploads under it - so
  following the file's own guidance left the agent unable to run. The
  guided setup, the documentation and the agent itself all treated the name
  as required; only this comment did not.

- **A NaN in an API response no longer fails the request as a bad one.** One
  NaN or infinite number anywhere in a response failed the whole request with
  400 Bad Request, which told the client its request was at fault, and the
  failure was logged below the level that reaches error monitoring, so nobody
  heard of it. Such numbers are now sent as `null`, and a warning names the
  route so that it can be fixed. The data a warning carries, such as a
  calibration fit's, is sent the same way. A response that cannot be sent as
  JSON for any other reason is answered 500 and logged as an error. The legacy
  `POST /api/sample/files/{id}/peaks/timeseries` failed like this for every
  peak whose timeseries had not been computed yet, in a file that keeps its
  raw data; it returns those heights as `null`.

- **A File Agent upload that fails to process now tells someone.** When
  auto-processing an uploaded file failed, for example because no ionization
  mode token matched its name, the error went only to the uploading account.
  A paired File Agent uploads as a machine account that nobody signs in as,
  so nobody saw the error and the file just had no samples (#1910). The error
  now also goes to everyone viewing that instrument's raw files, and so do
  auto-processing's warnings. An error from a paired agent's upload goes to
  the person who sponsors the agent's device rather than to its machine
  account; warnings stay with the uploading account.

- **Orbitrap sample files record their instrument method again.** Since
  ingestion moved onto the open-source raw-file reader, every Orbitrap file
  was stored with an empty method file, although the name is in the raw file
  itself. Both readers now report it, and it is stored on the sample file and
  on the instrument config fitted for it, as before. Files ingested in the
  meantime are repaired by `mascope prod db script run
  populate_orbitrap_method_file`, which reads only the raw file header and
  takes `DRY_RUN=1` to preview.

- **Reading an Orbitrap sample file's metadata no longer fails.**
  `GET /api/sample/files/{id}/metadata` answered 400 Bad Request for files
  read by OpenTFRaw, the default raw-file reader, with "Out of range float
  values are not JSON compliant: nan". OpenTFRaw leaves the charge state,
  precursor m/z and collision energy empty on most MS1 scans, and building
  the per-scan statistics (`stats_per_scan`) turned those gaps into NaN,
  which JSON cannot represent. They are now `null`, as is any other missing
  value in the metadata and any value that is not a finite number. An
  integer the reader reports, such as a charge state, also stays an integer
  instead of arriving as `1.0`.

- **Deleting an instrument config deletes only that config.** Every sample
  file gets an instrument config of its own, but the delete also removed
  every other config with the same instrument and method file, and unlinked
  all of their sample files. For Orbitrap files converted while the method
  name was not being read, that meant every config on the instrument.
  `DELETE /api/instrument_configs/{id}` now removes the named config, and only
  the sample file that pointed at it loses its link.

- **Dual-polarity files keep the matches of both polarities.** Auto-processing
  a `+-` file creates one sample per polarity and used to calibrate, match and
  assign them one after the other. The m/z calibration belongs to the file, so
  calibrating one polarity removed the matches just computed for the other.
  Every sample of a file is now calibrated before any of them is matched.
  A file with a calibrant collection on both polarities is no longer
  calibrated: the second fit replaced the first, so the polarity processed
  last set the mass axis for both. Both are matched on the acquisition axis
  until each polarity can carry its own calibration.

- **A file name must match one ionization mode per polarity.** Auto-processing
  accepted the ionization mode tokens in a file name as soon as the number of
  matches equalled the number of polarities in the file. A `+-` file whose name
  matched two positive modes and no negative one was therefore processed twice
  as positive and never as negative. Every polarity of the file must now match
  exactly one mode. Otherwise the file gets no samples, and the error names the
  polarity and the modes that matched.

- **Auto-processing no longer opens an error-monitoring issue per file.** Since
  1.8.0 a file whose auto-processing stopped early was logged as an error
  naming the file and the reason, so error monitoring opened a separate issue,
  with its own alert, for every such file: over three hundred in three days on
  one production server. None were faults. Most were blank files: a blank has
  no peaks, so matching refused it with a warning that ended the run and
  reached everyone viewing the instrument's raw files. Blank files now skip
  matching and peak assignment as they already skipped calibration, and finish
  like any other file. A run that a routine outcome ends, such as an m/z
  calibration the match gate does not accept, is logged at INFO, and the user
  is told as before. So is each retry after a transient error, which was a
  warning per file and attempt. A run that a fault ends is reported once,
  under a message that names no file, and the file and the reason are logged
  at INFO beside it.

- **Log checks in the backend tests hold in the full suite.** The migration
  tests run Alembic in-process, and `alembic/env.py` applied `alembic.ini`'s
  logging setup on every command, which cut stdlib loggers off from the
  runtime's loguru sinks for every test after them. A test that a record
  arrives failed in the full suite while passing alone, and a test that no
  WARNING arrives passed whatever the code logged. The setup now applies only
  when Alembic runs from its own command line, where it also keeps existing
  loggers enabled, so a warning a library logs during a migration is shown
  rather than dropped. Deployments are otherwise unaffected: they migrate from
  the command line, in the db-init container.

- **Test selections spanning several directories collect in any order.**
  Fifteen backend and library tests imported shared helpers with
  `from conftest import ...`. pytest registers every conftest.py under the one
  module name `conftest`, so the import reached whichever conftest had loaded
  last, and a hand-picked selection failed to collect unless the right
  directory happened to come last. The helpers now live in plain modules
  beside the tests that use them. Full runs, CI's included, were never
  affected.

## [1.8.1] - 2026.09.16

### Added

- **Pasting a batch or samples where there is no place for them yet offers
  to make one.** Right-clicking the empty space of a workspace with a copied
  batch on the clipboard offers "Paste batch into a new dataset", and with
  copied or cut samples "Paste samples into a new dataset and batch";
  right-clicking the empty space of a dataset offers "Paste samples into a
  new batch". A short dialog asks for a name for each new dataset and batch
  (nothing is filled in for you), creates them, pastes into them and opens
  the result. Previously the empty dataset and batch had to be created by
  hand first.

- **The dataset in the top bar has the full dataset menu.** Right-clicking it
  offered only Edit and Delete; it now opens the same menu as a dataset row
  in the sample browser, including Process > Refresh matches for every batch
  in the dataset, and Cut.

### Fixed

- **Creating a dataset opens it again.** The new dataset appeared in the list
  but stayed closed, and could open by itself later, after switching to
  another workspace and back. Creating a workspace had the same weakness
  whenever its list reloaded before the create request returned. Both now
  open the new record as soon as it reaches the list.

- **The target browser no longer offers "Edit batch targets" with no batch
  open.** Right-clicking its empty space with no batch open still offered the
  entry, which opened the batch dialog with no batch to edit. That menu now
  opens only when a batch is open.
- **A calibration that runs is no longer taken for a good one.** A sample's
  m/z calibration was marked verified whenever a fit completed, and matching
  and peak assignment read that as "this file's mass axis is right". Two
  calibrants that disagree were split down the middle and stamped verified
  with the residual unchanged, a single calibrant fitted itself to zero error,
  and a TOF file never fitted kept the axis the acquisition wrote with nothing
  to say so. An applied fit is now checked against a quality bar: a mean
  residual within 1 ppm (Orbitrap) or 10 ppm (TOF); a correction of at most
  10 ppm from the acquisition axis for a fit nothing corroborates (one point,
  or two isotopes of one ion); and points from at least two ions for a fit on
  three or more. A fit below the bar is still applied, recorded with its
  reasons, and shown with an amber badge. On a corpus of production files
  from every site the bar passes 113 of 122 Orbitrap fits and all 4 TOF fits;
  among those it flags are one-point fits that moved the axis 76 to 81 ppm
  onto the wrong peak and reported a zero residual.

  **What a fit below the bar does is the new `calibration_quality_gate`
  setting in `[backend]`.** The default, `"warn"`, still matches and assigns
  the sample. With `"enforce"`, the sample is left out of matching and peak
  assignment and the user is told why, until it is recalibrated or an
  operator accepts the fit from the calibration dialog (the record names who
  did). Run on `"warn"` first: over the last 60 days about 7% of production
  calibrations would have missed the bar, almost all of them in a few
  ionization modes whose two calibrants disagree by a couple of ppm, which
  want a third calibrant before the gate is enforced.

  A TOF file is marked not calibrated from registration until a fit replaces
  its acquisition axis, and a TOF fit that fails now leaves a failure marker
  instead of no trace. Fits already stored keep their verdict until they are
  recalibrated.

- **The calibration badge tells a bad calibration from an instrument that
  drifted.** Both showed the same warning colour. A file whose acquisition
  axis was far off but which calibrated well now shows a teal badge that
  points at the instrument; amber is kept for calibrations below the quality
  bar, and a failed calibration is red.

- **Orbitrap peak detection no longer joins two weak neighbouring peaks into
  one.** 1.8.0 began merging two averaged centroids up to one and a half peak
  widths apart when the scans hold one or the other and alternate between
  them, which is how a dominant ion whose measured position jitters from scan
  to scan looks. Near the noise, though, a real ion's label misses scans
  routinely, so two weak neighbours that take turns clearing it look the
  same: the 18O and 13C2 isotopologues of one ion, 12 to 13 ppm apart, came
  out as one centroid between them, and a matched isotope moved by several
  ppm, gained up to half again its intensity, or was matched to the wrong
  target. On the published demo dataset, whose files hold four scans each,
  the rule joined 40 such pairs across 38 of the 161 files, and the nightly
  reproducibility check failed on the 1.8.0 release. Both sides must now
  reach a per-scan signal-to-noise of 10. On that dataset a peak misses at
  least one scan in under 3% of cases from there up, against half of them at
  3 to 4; the jittering dominant ions the rule exists for sit far above it,
  and on the demo dataset it now joins nothing. Peak lists detected with
  1.8.0 keep the joined peaks until peak detection is re-run for the sample.

- **One stored row the current rules refuse no longer breaks the listing it
  is in.** Reading ionization mechanisms, datasets and sample batches re-ran
  the *create* validators over every row of the response. Those rules have
  tightened over time and nothing rewrites older rows to match, so a single
  such row made the whole listing answer 400 for every caller - including
  the frontend, which loads all three. For ionization mechanisms it was an
  empty modification such as `++` or an element the formula check does not
  know; for sample batches the database's own `+-` polarity default, which
  an ACQUISITION batch's rules refuse; for datasets a name, type or
  instrument combination refused later. The same held for the single-record
  reads, so such a mechanism could not even be deleted through the API.
  Reading now reports stored rows as they are, for these three and for the
  user listing, whose role name was checked the same way; what may be
  written is validated exactly as before, where it is written. A mechanism
  the write rules refuse is logged once per id when it is read, so it stays
  visible to operators rather than silently offered to clients.

- **Creating an ionization mechanism answers 422 on a malformed body.**
  `POST /api/ionization_mechanisms` derived the polarity before any type
  checking, so a body with no mechanism, a non-string mechanism, or one that
  was not an object at all raised inside the validator and answered 500. The
  unused `IonizationMechanismUpdate` schema, whose validators crashed on the
  partial bodies it existed for, is gone; no route offered it.

### Security

- **A list endpoint's `sort` parameter accepts only the columns that endpoint
  declares.** Every list route that takes `sort` (users, datasets, sample
  batches, items, files and samples, target collections, compounds, ions and
  isotopes and their associations, match results and ratings, ionization
  mechanisms, attribute templates, instrument configs) passed the value
  straight to `getattr` on the model. An unknown name answered 500 - which is
  how `GET /api/users?sort=1' OR '1'='1` failed a pentest injection control,
  though no SQL was ever injected - and any mapped attribute was orderable,
  so any active user could order `/api/users` by the password hash or email
  and use the order as an oracle over values the listing does not show.
  Each endpoint now names its sortable columns explicitly
  (`mascope_backend/api/lib/sorting.py`): anything else is refused with 422
  during request validation, the accepted values are listed as an enum in
  the OpenAPI document, and the controllers check the same list again before
  touching the model. `/api/users` sorts by `id`, `username` or
  `registered_at` only; the other endpoints keep every scalar column they
  return, so the frontend's sorts are unaffected. The match collection,
  compound, ion and sample endpoints used to ignore a name they did not
  recognise and return the results unsorted; they now refuse it like the
  rest. An unexpected `AttributeError` still maps to 500.

  Sorting target ions or isotopes filtered by `sample_batch_id`, or match
  ions with `show_target_collection`, by any column other than the row id
  answered 500 (those queries select `DISTINCT ON` the id, which Postgres
  requires to lead the `ORDER BY`); it now orders as asked.

  A caller below admin reads only ids and usernames from `/api/users`, and
  may now neither filter it by role (`role_name_min` / `role_name_max`,
  which listed who holds a role) nor sort it by `registered_at`: both answer
  403. Such a caller's default order is `id` instead of `registered_at`;
  admins keep `registered_at`.

## [1.8.0] - 2026.09.15

### Added

- **An About tab, legal links on the sign-in screen, and third-party
  attributions in both images.** The home menu gains an About tab: the
  running build, copied in one click together with the browser for a support
  request, with a warning if the server reports a different build than the
  page was loaded from; Ultra Trace Systems Oy and the Apache-2.0 licence,
  with the licence and the notices - NOTICE and both images' third-party
  attributions, as one document - opened in place; and links to
  ultratrace.eu, the user docs, the release notes, support, the security
  policy and the privacy notice. The sign-in screen gains a footer with the copyright line and links to the
  privacy notice (https://ultratrace.eu/mascope/privacy), terms of service and
  support. All three are `[meta]` settings - `privacy_notice_url`,
  `terms_url` and `support_url` (docs/maintaining.md) - so a deployment
  someone else operates can point them at its own documents; an empty value
  hides a link, and terms stay hidden until they are published.
  `GET /api/version` now answers every signed-in user instead of admins only,
  so the About tab can compare builds for whoever opens it; it still
  refuses anonymous callers. The frontend build writes the licence and notice
  files of every npm package in its bundle to
  `/legal/THIRD_PARTY_NOTICES.txt`, with NOTICE and LICENSE beside them; the
  docs build adds `/legal/DOCS_THIRD_PARTY_NOTICES.txt` for the packages that
  build the user documentation and the KaTeX, mermaid and IBM Plex files
  vendored into it, whose licence files now sit beside them; and the backend
  image build does the same for every installed Python distribution
  (`tooling/third-party-notices.py`), served at
  `GET /api/version/third-party-notices`. Each entry names its licence as the
  package declares it. The new-version banner now names the
  build it is offering and links its release notes.

- **The API's OpenAPI document is published with the user docs.** Every
  deployment serves it at `/docs/openapi.json`, linked from the docs' SDK &
  API page, so the API can be imported into an API client or turned into a
  generated client without a dev backend to ask. Each operation lists the
  credentials it accepts - the session cookie, and on the operations the SDK
  uses an API token together with its `X-Service-Name` header - and declares
  its errors in the `{"error", "detail"}` body the API answers them with. It
  is rendered from the backend's routes when the frontend image is built, and
  names the version that image is built for as its `info.version` - in a
  throwaway prod runtime with placeholder secrets, so it is the same for every
  deployment of a release and carries nothing of the machine that built it -
  while the backend itself still serves its schema, `/docs` and `/redoc` in
  dev mode only. Render one from a checkout with
  `uv run mascope-backend openapi --output site/openapi.json`, adding
  `--version` to name a version.

- **Uploads from a paired File Agent are filed under the instrument the agent
  reports, so the file names no longer have to carry it.** An agent whose
  setup named its instrument gets each upload stored under
  `<instrument>_<file name>`, checked against that instrument's workspace and
  converted into its `Acquisitions <instrument>` dataset, whatever the
  acquisition software called the file; a name that already starts with the
  instrument is left alone, and an upload that reports nothing is filed by
  its name as before. The file's name on the instrument PC is kept as
  `sample_file.source_filename`. With that, an instrument's name no longer
  has to contain "orbi" or "tof": the class is the acquisition file's own -
  a `.raw` is an Orbitrap acquisition and a `.h5` a TOF one - recorded by the
  reader that converts the file, in the file's props and as
  `sample_file.instrument_type` (migration `c2d9f4a71b3e`, backfilled from
  the old name rule and carried by `sample_view`), and that recorded class is
  what every place choosing Orbitrap or TOF behaviour reads - the instrument
  list, match and calibration parameters, isotope resolution, the spectrum
  window and the calibrants allowance in the web app. A sample that keeps no
  source file answers from its props, and only a file converted before that
  field existed falls back to its name: a name that merely looks like it says
  its class - "Rapid" and "Capillary" both contain "api" - no longer
  overrules the file itself. The pairing start response now
  announces `capabilities.files_uploads_under_reported_instrument`, and the
  agent's guided setup skips its upload-prefix offer against a server that
  says so. An `.h5` file whose name carries no acquisition time gets it
  inserted after the instrument segment, as `.raw` files always did, so TOF
  acquisition software need not stamp its files either. A browser upload
  still takes the instrument from the file name, and may now name any
  instrument the server already holds files for, so the instruments an agent
  creates can be uploaded to from the web app as well; a name that is neither
  known nor self-describing is refused, rather than quietly bringing a new
  instrument, workspace and dataset into being. **One instrument records one
  kind of file:** an upload whose data file contradicts the class already
  recorded for that instrument is refused, so a name cannot come to hold both
  a `.raw` and a `.h5` and leave every reader of its class to guess.

- **The File Agent now requires an instrument name.** The server files the
  machine's uploads under it, so an agent without one has nowhere to put its
  data: the guided setup no longer lets the answer be left empty or cleared,
  and the agent refuses to start without it, naming the setting and pointing
  at `--setup`. An upload that reports no instrument therefore means an older
  agent, and it now leaves the machine's recorded instrument alone instead of
  clearing it. Setup also offers to remove a `filename_prefix` once paired
  with a server that files by the reported name: that server has no use for
  one, and a prefix left from an earlier instrument name would otherwise have
  every upload stored under both.

- **The File Agent reports which instrument it watches, and its version.** Its
  guided setup now asks for the instrument name (letters, digits and hyphens,
  e.g. `Orbi-Lab2`), offering the name the watched folder's files already start
  with as the default, and the agent sends it when pairing and as metadata with
  every upload, next to the file's on-disk name, plus an `X-Agent-Version`
  header on every request. A server that predates the fields ignores all of
  it; this release's server files uploads under the reported instrument
  instead of reading it from the file name, and shows which release each
  paired machine runs (see the entries around this one). When the files in
  the watched folder would not be filed under a name the server reads, setup
  offers to add the instrument name in front of every uploaded name - the
  `filename_prefix` such sites had to set by hand before. A prefix already
  configured is checked the same way, so one left over from an earlier
  instrument is reported rather than silently kept. The setup's questions
  were reordered so the local ones come first and pairing, which needs a second
  person at a browser, comes last. `instrument` is a new `[file-agent]` setting,
  and a required one: the agent refuses to start without it.
- **Paired machines shows what each agent watches and which release it runs.**
  A paired device now records the instrument its agent reported when pairing
  (or, for a machine paired before the server knew the field, with the first
  upload that names one) and the agent release last seen, taken from the
  `X-Agent-Version` header the File Agent sends on every request and from the
  pairing request. Both appear under Paired machines, and the pairing approval
  message names the instrument. They are what the agent reported, not verified,
  and routing still reads an upload's instrument from the file name. Both
  follow what the agent reports now, so a machine repointed at another
  instrument, or rolled back to an older agent, says so on its next upload
  instead of showing what it first reported. Migration `8e5f0b3a2d71`, two
  nullable columns, no backfill.
- **The peak inspector reads the same for a sample served from the batch ledger.**
  Its *confidence* and *P(correct)* rows stay on the card: the P(correct) recorded
  when the sample was folded into the ledger, said to be so on hover, or a dash with
  the reason there is none; the arbitration confidence, which only a run of the
  sample computes, reads as a dash with the reason. And the isotopologue table now
  lists a lone main peak too, so the focused peak's m/z is read in the same place
  whether or not the pattern has more peaks.
- **P(correct) tooltips in the sample ledger.** The column header says in one line
  what the column is; a dash still explains itself on hover, and a value on a sample
  served from the batch ledger says it was recorded when the sample was folded in.
- **Each ledger keeps its sort.** The column the *Batch peaks* ledger or a sample's
  ledger is sorted by now survives the switch between the two ledgers, and a reload,
  instead of snapping back to the default order every time a sample is focused or
  unfocused.
- **Header tooltips in the batch ledger.** Hovering a column header of the *Batch
  peaks* ledger says in a line what the column holds at batch level - the anchor's
  m/z bin, the brightest sample's intensity, the consensus formula and tier, the
  sample count, the batch-level verdict. (The two headers that already had a
  tooltip declared never showed it.)

- **Verdicts from the sample ledger.** The Verdict column of the per-sample ledger is
  now a button, as in the *Batch peaks* ledger: an unverified row shows a faint seal
  that opens the verdict form in place, recorded on the family's M0.
- **Plot a species in the batch chart from the sample ledger.** A chart icon at the start
  of each row selects the batch peak the row's peak folded into (or takes it out), so the
  batch chart can be built without leaving the sample; a run's own rows now carry
  their batch peak, looked up when the ledger is read.
- **The sample ledger follows the focused peak.** A peak focused from the batch
  chart, the jump beside a batch peak's intensity or the inspector scrolls its row
  into view.

- **Jump from a batch peak to its brightest sample.** The *Batch peaks* ledger's
  rows carry an arrow beside the intensity that opens the brightest sample holding
  the batch peak, with that peak focused, in the Sample tab - the batch chart's
  click-through without having to tell which trace to click. The chart and the
  ledger now share that click-through.
- **Assignment status in the sample browser.** A tag badge beside the match and
  calibration badges says whether a sample has a completed assignment run of its
  own, is served from the batch ledger, or has nothing assigned yet; the tooltip
  names the engine and how many of the sample's peaks are assigned in the ledger.
  Route: `GET /api/batch-peaks/batch/{id}/sample-status`.

- **Inspector evidence for the derived Sample view.** A peak of a sample served from
  the batch ledger carried its fit and tier but showed dashes for everything a run
  computes: the m/z and abundance error of each isotopologue, the isotope labels, the
  plausibility, the evidence. The peak inspector now measures the family's composition
  against the sample's own peaks on request
  (`GET /api/peak-assignments/sample/{id}/assignment/{id}/evidence`), the way it
  measures the finder's alternatives, and fills them in a moment later; nothing is
  stored.

- **Batch import.** An external engine's batch-level result - one identity
  per m/z, such as a batch pipeline's merged ledger - can be imported onto
  the batch ledger as a batch run: `POST /api/batch-peaks/batch/{id}/runs/import`
  and `mascope.batch_peaks.import_run()` in the SDK. Rows are matched to the
  nearest batch peak within a tolerance and measured against every member by
  the server's seeded scorer, so the ledger carries Mascope's fit of the
  engine's formula under the engine's name; curated and isotopologue batch
  peaks are left alone, and the run's summary counts every skipped row by
  reason. The previous run's snapshot keeps the ledger as it was.

- **Batch runs.** The batch ledger now has a history: one run per batch-level
  operation that rewrote it - *Rebuild batch ledger*, *Search untargeted* with
  the parameters it was given, an import - and the folds that built it. Exactly
  one run is current (the live ledger); when a new run starts, the current
  run's ledger is kept as a compact per-anchor snapshot, so the run selector
  beside the batch actions shows the *Batch peaks* ledger and the chart as any
  earlier run left them, read-only. The newest few runs are kept per batch and
  older ones pruned with their snapshots; a second operation on a ledger one is
  still rewriting is refused. Routes: `GET /api/batch-peaks/batch/{id}/runs`,
  and `batch_peak_run_id` on the ledger and series reads; the SDK gained
  `batch_peaks.runs()` and `list(run_id=...)`. Migration `f2a7c9d1e4b8`.

- **The batch ledger in the SDK, and as a CSV.** `mascope.load_batch_ledger(dataset,
  batches=...)` loads a batch's ledger as one flat DataFrame - one row per member
  peak, the batch peak's consensus (formula, tier, support, prevalence, curation)
  beside the sample's own reading (formula, source, tier, role, fit) - with the
  species table on `df.attrs["batch_peaks"]`, or the species table alone with
  `members=False`; per batch, `mascope.batch_peaks.list()`, `.members()` and
  `.verdicts()`. Behind them, `GET /api/batch-peaks/batch/{id}/members` serves the
  ledger as paged flat rows. In the app, *Export ledger (CSV)* in the Batch peaks
  pane's view menu writes the same rows to a CSV the browser downloads
  (`POST /api/batch-peaks/batch/{id}/export`, a background task).

- **Curating a species for the whole batch.** In a sample served from the batch
  ledger, *use this* on a close alternative in the inspector now acts on the batch
  peak: the chosen identity - one the batch's samples have carried at that peak -
  is pinned as the species for the whole batch, measured in every sample that
  holds the peak (a sample where it can be measured reads it with a fit of its
  own; one where it cannot keeps what it had), and the batch peak is recomputed.
  The batch peak claims the pinned formula whatever the samples' vote says, keeps
  the vote's own winner beside it and reads as ambiguous when the two disagree;
  a hand icon marks it in the Batch peaks ledger. *Release*, in the inspector's
  note, undoes it: the re-measured samples go back to what they read before and
  the batch decides again. Routes `POST /api/batch-peaks/batch/{id}/curate`
  (background task) and `.../release-curation`, editor-gated behind the feature
  flag.

- **Batch-level verdicts.** A species can be judged once for a whole batch from the
  new *Verdict* column of the Batch peaks ledger: confirm, reject or unsure with an
  evidence level and a note, re-judge, or retract. The verdict is about the batch
  peak's consensus formula and covers every sample in the batch whose peak folded
  into it and that has no verdict of its own - shown there as a borrowed badge in
  the assignment ledger and a dashed pill in the inspector - while a per-sample
  verdict always wins. It is pinned to the formula judged: a confirm or reject
  names the formula and is refused if the consensus moved since the row was read,
  and a verdict whose formula the consensus has since left stays on record,
  outlined as stale. Its own table, `batch_peak_verification`, keeps batch-level
  judgments structurally out of the calibration label pool. Routes under
  `/api/batch-peaks`: `POST /batch/{id}/verify` and `.../retract` (editor, behind
  the feature flag), `GET /batch/{id}/verdicts` and
  `GET /sample/{id}/anchor-context`. The assignment ledger's verdict filter now
  runs on the verdict a row visibly carries, so *Unverified* no longer lists rows
  that show a borrowed badge.

- **The untargeted composition search runs once per batch peak.** *Search
  untargeted*, beside *Compute batch peaks* in the Batch peaks pane, searches
  every batch peak nothing has assigned yet on its brightest member's real
  spectrum - enumerating compositions for that one peak while the isotope
  pattern is scored against the whole sample - and then measures the
  composition it found against every other sample the species was seen in,
  so each carries a fit of its own and a sample the envelope does not reach
  stays unassigned. On a 32-sample batch that is about nineteen times fewer
  enumerations than the untargeted stage of a per-sample batch assignment. It
  writes no per-sample runs; the results appear in the batch ledger and in
  each sample's derived view, marked as untargeted, and an explicit run on a
  sample still supersedes them there. Route
  `POST /api/batch-peaks/batch/{id}/search-untargeted`, editor-gated behind
  the feature flag like the other batch writes.

- Design note: **batch-primary peak assignment**
  (`docs/dev/peak_assignment_batch_primary.md`). Ingest-time assignment writes
  a per-sample ledger for every processed sample - about 0.84 KB per detected
  peak after the index trim, most of it placeholder rows - and derives the
  batch ledger from it afterwards. Measured on a real batch, the batch ledger's
  anchors are about six percent of its member rows while membership itself is
  dense (half the anchors recur in most samples, and most recurring anchors
  are unassigned), so the note proposes inverting the two: the batch peak
  becomes the object that carries the assignment, its evidence, curation and
  verification; ingest folds a sample in as slim member rows without writing a
  per-sample run; the per-sample run stays as an opt-in deep dive and the
  import target; and the untargeted stage runs once per anchor instead of once
  per sample. Estimated at about a fifth of today's growth per peak, below the
  raw data the samples bring. A design document only; no behaviour changes
  until it is signed off and implemented.

- **Batch peaks: one ledger for a whole batch.** A batch peak is a frozen m/z
  anchor shared across a batch's samples, carrying an evidence-weighted
  consensus of the per-sample assignments that folded into it - so a species can
  be read once for the batch instead of sample by sample. Every observed peak of
  every sample folds into exactly one batch peak, assigned or not, as its
  assignment run completes. The **Batch peaks** ledger and the batch
  **Assignments** overview present them, *Compute batch peaks* backfills a batch
  whose samples were assigned before the feature existed, and
  `GET /api/batch-peaks/batch/{sample_batch_id}` plus
  `POST /api/batch-peaks/batch/{sample_batch_id}/backfill` serve them to
  clients. Two new tables, `batch_peak` and `batch_peak_occurrence` (migration
  `f3b9c7a1e2d4`). Note that the occurrences are the larger of the two by far -
  one row per observed peak per sample - and the assignment retention pass does
  not reclaim them.

- Isotope matches now persist their **signal-to-noise ratio**, and the v2 fit
  score uses it. Real per-peak SNR was already computed on the matching path but
  thrown away before it reached the database, so scores read back from a stored
  match were computed without it. The column is now written (migration
  `355643cd265e`, nullable, no backfill), and the score's detectability gate
  keys on it. **What changes for you:** rows written before the upgrade keep a
  NULL, which is scored honestly as "no SNR for this row" rather than guessed at,
  so a targeted match score can move when a sample is re-processed under this
  release - not at migration time, and not for anything left alone. This is the
  one change here that alters already-released behaviour outside the peak
  assignment flag.
- **An imported assignment run can now record the tier its own engine
  reached**, so a run computed outside Mascope no longer has to be flattened
  into Mascope's reading of it before it can be stored. An imported row's
  `tier` is checked against the run's declared bands and must be the tier its
  evidence earns - which is what lets tiers from two engines sort, filter and
  roll up against one yardstick, and is unchanged. But that also refused a
  *demotion*, and demotions are exactly what a second engine contributes: peaky
  tiers on window uniqueness, isotopologue corroboration and a mass-degeneracy
  audit, none of which is a threshold on evidence. Such a run previously either
  lost its judgement or was refused outright. Rows now carry an optional
  `engine_tier` beside `tier`, exempt from the coherence check, served on the
  ledger and the SDK frame, and filterable both directly and through
  `tier_disagrees` - which excludes rows carrying no engine tier from both
  answers, since silence is not agreement. Nothing ranks on it: the batch
  consensus and `TIER_RANK` stay on `tier`.
  The ledger shows the engine's verdict in its own sortable **engine tier**
  column beside Mascope's, on runs that carry one and nowhere else, so the two
  read side by side rather than one behind a hover, and the peak inspector
  shows both as chips.
  Rows the engine did not tier show a dash, which is most of them - an engine
  typically tiers only the peaks it committed a formula to - and they sort last
  rather than under the 'unassigned' rank they never claimed.
  Curation archives the engine's verdict with the winner it judged and restores
  it on an undo, the same rule the engine's other judgement keys already
  follow, so a hand-edited row never keeps a verdict about a formula it no
  longer holds; a copied run carries none, because the engine that judged the
  source peak never saw the destination's.

- **`mascope-tools` 2026.9.2** exports `formula_plausibility` from
  `mascope_tools.composition`. It is the second factor in the evidence a peak
  assignment is tiered on (`fit x plausibility`), so anything reproducing or
  predicting a tier needs it - including an external engine publishing a run
  into Mascope. It has existed since the graded-plausibility work but only
  inside `composition.heuristic_filter`, which is an uncurated path no outside
  caller had a promise about, and no published release carried it at all. Its
  vectorised sibling `chemical_plausibility` stays unexported: that one is a
  filter stage, shaped to slot into `apply_heuristic_rules` beside four other
  rules that are equally unexported, and bulk scoring is a comprehension over
  the memoized scalar. This is also the first tools release since 2026.6.25.

- **An imported row's `tier` is now optional.** It is a pure function of
  `fit_score`, `assigned_formula` and the run's declared bands - all of which
  the server already holds, and all of which it already computed to check a
  supplied value - so when the field is omitted the server derives it. Sending
  it meant reproducing the deployment's chemical-plausibility function exactly,
  a second implementation of one rule whose drift refused the whole import over
  a number the client had no reason to hold. The invariant now holds by
  construction rather than by refusal. A supplied tier is still accepted and
  still checked. A row that names no `assigned_formula` is 'unassigned'
  whatever fit score rides along, and may not claim otherwise: a fit weighs
  nothing without a formula to weigh it against, which is what the in-app
  ledger has always said.

- A curated sample's assignments can now be **copied to the batch's other
  samples** (*Process → Copy assignments to batch…* in the sample's context
  menu). One sample gets the full treatment - an engine run, inspection,
  curation - and the copy propagates that ledger to every eligible sibling
  without another engine run each: the rows are remapped onto each
  destination's own peaks on a calibration-corrected axis, their evidence
  (fit score, mass error, abundance error) is re-measured against each
  destination's data with the engine's own scorer, and the tier is recomputed
  from that re-measured evidence under the source run's thresholds - so a
  sibling whose data supports a formula less shows that honestly instead of
  inheriting the source's confidence. Each destination gets a new,
  append-only run under the dedicated `mascope-copy` engine (the run
  selector renders it as "copy of" the source), published through the same
  validated import pipeline external engines use, complete with one row per
  destination peak, a copy manifest on the run, per-row `copied_from`
  provenance, and the usual batch fold-in. Blanks, opposite-polarity
  samples, and samples with a run already in flight are skipped and
  reported. Verification verdicts do not copy - a verdict is a judgement
  about one sample's evidence. Design note:
  `docs/dev/peak_assignment_copy.md`.

- **The peak inspector now measures the alternatives it used to only list.**
  Beside a peak's assignment the inspector shows its close alternatives, and
  they came from two places that looked alike and were not. The formulas the
  engine actually competed for the peak carry a fit, a mass error and the
  adduct they were found under. The rest are the composition finder's
  shortlist - every formula whose mass fits the peak, listed before the run
  picked a winner - and they reached the card as a formula and a chemical
  plausibility and nothing else, because measuring them during a run means one
  isotope-envelope match per candidate for every peak of a sample. So they sat
  there with no fit to compare them on and a permanently disabled *use this*:
  visible, unrankable, and impossible to act on. For a single peak the same
  measurement is cheap, so it is now made when somebody is actually looking at
  that peak. Each such formula is seeded against every adduct the sample is
  recorded under, and the one whose main peak lands on this peak with the
  strongest evidence - the fit weighted by chemical plausibility, the same
  measure a tier is read off - is reported with its fit, its mass error and
  its adduct. That is enough to assign it, so *use this* works on it. A
  formula no adduct places on the peak stays blocked and now says which of the
  three reasons it is: the sample has no adducts recorded, the formula makes
  no ion at all, or nothing landed within the mass tolerance. The measurement
  belongs to the session, not to the run: it is never written onto the run's
  rows, and committing one of these formulas is recorded as what it is - a
  composition scored against the sample by hand, re-tiered under the run's own
  thresholds - rather than as promoting something the engine had decided.


- The **Batch peaks** ledger now has an **Intensity** column and folds
  isotopologues under the peak they belong to. The intensity is the
  highest the species reaches in any sample of the batch, in the instrument's
  own unit, and it is sortable - which is how you find the largest thing in the
  batch, including the largest thing nothing was assigned to, since an
  unassigned anchor carries an intensity like any other. Peaks with no
  intensity to report sort last rather than as zero.

  The fold is the *Isotopologues* toggle the per-sample assignment ledger
  already had, and it defaults to folded: an isotopologue peak carries its
  compound's formula, so left in the list it read as a second species and the
  ledger's row count, tier chips and formula filter all counted one compound
  twice. Isotopologues now ride under their main peak, counted in the **+N**
  marker beside the formula, and the toggle unfolds them as indented rows.
  A batch peak is an m/z anchor and carries no compound of its own, so the link
  is derived from the per-sample assignments behind it: a peak is folded only
  when most of the samples that assigned it agree it belongs to another
  anchor's compound. One that is an isotopologue in a single sample and a species
  in its own right in the rest keeps its own row. Ticking rows is unchanged -
  folding an isotopologue away also unticks it, so the chart never draws a trace
  with no ticked row behind it.

  Batches folded before this release get both without being recomputed; the
  values are derived from the per-sample peaks already stored. As with the rest
  of a batch peak's consensus, *Compute batch peaks* is what re-derives them
  after samples are added or removed outside an assignment run.
- Switching samples now keeps you on the **same peak**. A batch peak is one m/z
  anchor shared across a batch, so the peak you are looking at in one sample
  usually has a counterpart in the next one - and moving between samples now
  follows it there, leaving the inspector and the spectrum on the same species
  instead of dropping you back to no selection at all. Comparing one compound
  across a batch previously meant finding it again by m/z in every sample. The
  peak it follows is the one that shares a batch peak, not the nearest m/z, so
  it is the same species by the same definition the batch overview draws its
  traces from. A sample where that species was never observed leaves the
  selection empty exactly as before, and so does a batch whose batch peaks have
  not been computed; nothing is announced either way. An explicit choice still
  wins - clicking a peak, or clearing the selection, is never undone by a
  follow arriving late.
- **You can now assign a peak yourself, and it sticks.** Until now the peak
  inspector's close alternatives were a read-only list and a composition found
  by re-searching a peak could only be added to a target collection - getting
  either into the ledger meant a whole new assignment run, which might well
  award the peak to something else again. Two controls close that: **use this**
  on a close alternative, and a **hand button** on each re-search result that
  puts that composition onto the selected peak. One kind of candidate cannot be
  committed: the compositions the finder lists with no adduct, since a formula
  without the adduct it was seen under is half an assignment and could never
  carry a verdict, which is keyed on the peak, the formula and the adduct
  together. Its *use this* is offered but disabled, with that reason - the
  formula is not unassignable, it just has to be re-searched first, because the
  search finds it under the sample's own adducts and the hand button there
  commits it with one.

  The row is edited in place and marked as assigned by hand, with a hand icon
  beside its tier wherever the row appears. A satellite that the override
  unassigned gets a mark of its own rather than the hand: it is the consequence
  of a decision taken on another peak, not a formula anyone chose. The ledger's
  source filter lists both, so the whole footprint of one override reads off in
  one place. The assignment it replaced becomes the peak's first close
  alternative, so the same button undoes the change. The confidence tier is
  recalculated from the new assignment's own fit under the run's own thresholds
  rather than inherited, and the calibrated P(correct) of the assignment that
  was replaced is *not* carried over - that number was the engine's reading of
  a different formula, and stating it beside a hand-picked one would be a
  probability nothing calibrated. It is kept on the record with the assignment
  it describes. Isotopologue satellites of the replaced formula become
  unassigned: a satellite is the same compound seen through one heavy atom, so
  leaving them would let one family show two compounds. They go only when the
  compound really changes - the formula and the adduct together, so
  re-committing the composition a row already carries leaves its family exactly
  where it stood - and putting the original assignment back restores them along
  with it, which is what makes the undo a whole one rather than half of one.
  The exception is a satellite someone has assigned by hand in the meantime:
  that judgment is the newer one, so the restore reports it and leaves it as it
  stands.

  A hand assignment lives in the run it was made in - **re-assigning the sample
  recomputes the ledger from the data and supersedes it** - and nothing is
  confirmed automatically, because choosing a candidate and vouching for one
  are different acts and a verdict needs the evidence level only you can
  supply. To keep the judgment across re-runs, record a verification: those
  attach to the peak and formula, not to a run. Batch views take their snapshot
  when a sample is folded in, so an override reaches them at the batch's next
  *Compute batch peaks*. Editors only, and only where peak assignment is
  enabled.

- Clicking a point on the **batch assignments chart** now opens the peak behind
  it, not just its sample. Each trace is one batch peak drawn across the batch,
  and the series it is drawn from now carries the sample peak every point was
  measured from - so a click focuses that sample, focuses that peak in its
  ledger and spectrum, and brings the Sample tab forward, the way clicking the
  batch overview lands on the matched ion. Spotting a trend and then asking what
  one of its points actually was previously meant switching to the sample view
  and hunting the m/z by hand. A point on a sample where the batch peak was
  never observed still just focuses the sample.

- The **draw style** setting - Markers / Lines / Both - is now on the batch
  assignments chart too, not only the batch overview. Both charts mount the same
  control, so the two sides of the Targets/Assignments switch no longer offer
  different chart settings depending on which one you are looking at. Line modes
  keep each trace's own color rather than falling back to the default colorway,
  and the marker shape keeps encoding the confidence tier.

- The run selector now says **which engine produced the assignment run** you
  are reading, and at which version. A run computed here is chipped
  *Mascope*; one published into the sample from outside carries that engine's
  own name, so a ledger is never anonymous. This matters because the view
  defaults to the newest completed run whatever produced it - without the chip,
  a published run would be indistinguishable from one this server computed.
  A published run also carries a **calibration** chip: it calibrates on its own
  side rather than passing the m/z verification an in-app run must clear, so it
  has to declare what it calibrated against, and hovering the chip shows that
  declaration. Hovering the engine chip shows the fit-score bands the run tiered
  with, since *assigned* only means the same thing on two runs that used the
  same thresholds. The in-app engine name is reserved, so the chip cannot be
  forged. The same fields (`engine`, `engine_version`, `tier_bands`,
  `calibration`) are on `list_runs()` and `df.attrs["run"]` in the Python SDK,
  which is what lets two engines be compared on one sample: read each run by id
  and join on `sample_peak_id`.

- Design note: **temporal-continuity evidence and anchor-scoped verdicts**
  (`docs/dev/peak_assignment_continuity.md`). Over a time-ordered batch, an
  isotopologue or adduct ratio should hold constant however the source strength
  moves, so the note proposes ratio stability as a computed evidence badge on
  each batch peak - display-only, feeding neither P(correct) nor a tier - and,
  separately, a verdict recorded once per species at the batch-peak anchor that
  overlays the per-sample verdicts without replacing them: a per-sample verdict
  still wins wherever one exists. Anchor verdicts stay out of the calibration
  label pool by living in their own table, so one judgment can never become
  many correlated labels. A design document only; no behaviour changes until it
  is signed off and implemented.

- Design note: **copying peak assignments from a curated sample to the rest of
  its batch** (`docs/dev/peak_assignment_copy.md`). Compares a literal copy
  against a seeded per-sample re-score - both remap the source rows onto each
  destination sample's own peaks and publish through the run-import channel -
  and recommends the re-score: formulas, families and manual curation carry
  over; evidence numbers are re-measured per sample. A design document only;
  no behaviour changes until it is signed off and implemented.

- Matches can now be refreshed for a **whole dataset** in one action:
  right-click a dataset in the *Datasets* pane and choose *Process -> Refresh
  matches*. Its batches are refreshed one after another, newest first, with the
  same rules as refreshing each batch by hand - a batch that is already matched
  is skipped, one that is mid-processing is left alone - and a toast reports
  what was done. Keeping a large dataset current previously meant hunting down
  every flagged batch and clicking each one.
- Help mode now covers the peak assignment feature end to end. Hovering the
  peak inspector, the composition search, the Assignments and Batch peaks
  ledgers, the assignment charts, the Targets/Assignments switch and every
  field of the run-configuration dialog shows a card explaining what the
  element means - the confidence tiers, the four evidence numbers (fit,
  plausibility, confidence, P(correct)), verification and batch peaks are
  authored once as docs snippets shared by the popovers and the user guide,
  which also gains "Verifying assignments" and "Batch peaks" sections, so
  every card's Learn more link has a real landing place. The `v-help`
  directive accepts the same docs-sourced card shape as the component hook,
  so plain elements can reuse those snippets too.

- The notifications tab has a **Clear** button. It empties the log and the
  unread badge with it, so no count is left standing for rows that are gone;
  running processes keep their progress bars, and nothing is deleted on the
  server.
- Peak matches now carry the name of the target collection they came from,
  not just its identifier, so grouping or plotting by collection no longer
  means resolving the identifiers yourself. It appears as
  `target_collection_names` beside `target_collection_ids` in the SDK's peak
  dataframe. The names are for display - they are not unique, and a peak can
  match several collections - so `target_collection_id` remains the key to
  join on. The names come from the server, so an SDK pointed at an older
  deployment still sees the column, with no values in it.
- Peak assignment can be restricted to reference data under licences you
  have accepted. Reference records carry a licence from the moment they are
  loaded, but nothing applied it when matching, so a mirror whose terms need
  checking before commercial use was matched against in every run with
  nothing to say so. Setting `reference_licenses` under `[backend]` limits
  matching to the licences listed; leaving it unset keeps matching against
  everything loaded, which is what deployments do today. The licences are
  matched as exact tags, so an allowlist has to name every tag it keeps -
  `mascope reference status` prints the whole tag vocabulary beside the
  effective set and which of the loaded sources that set admits, and every
  run records what it was allowed to match. Annotation is unaffected - a
  licence outside the set is still shown on results, it is just not matched
  against.
- `mascope env sync` takes `--from` and `--to` (both `YYYY-MM-DD`, both
  inclusive) to transfer only part of the filestore. The window selects on
  acquisition date - the date the data was measured, which is what the
  filestore is laid out by - rather than on when a file was last written.
  It filters the files only: the database is never filtered, so combining a
  window with a full database sync leaves rows whose files were not
  transferred, and the command warns when you do.

- Pairing a machine again is now just starting the agent. On every start it
  asks the server whether this machine's credential is still accepted, and
  offers to pair right there when it is not - so a machine that was revoked,
  or left off long enough for its credential to lapse, is fixed before the
  first acquisition needs it rather than after an upload has already failed.
  The same offer appears if a credential is refused mid-session, and
  approving the code in Mascope resumes the upload the agent was holding.
  Recovery previously meant relaunching the agent from a terminal with a
  flag, which is a lot to ask of whoever is running the instrument.
  A credential that cannot be checked - a machine that just booted with no
  network yet, a server being restarted - is not treated as a refusal: the
  agent says so and carries on, since pairing would not fix it.

- Instrument-agent credentials are now short-lived and renew themselves. A
  paired device's token expires in 30 days instead of 360, and the File Agent
  rotates it in the background well before then, so a token copied off an
  instrument PC is useful for far less time. Renewal issues a fresh token and
  reaps the superseded one once its own lifetime lapses; a token that has
  outlived its lifetime is refused with a message to re-pair. A new endpoint,
  `POST /api/auth/devices/token`, performs the rotation for the agent. The
  machine account's own converter token is issued on demand, so a short device
  lifetime never strands an upload.
- The File Agent now **verifies the server's TLS certificate by default** and
  obtains its credential **only by pairing**. Setup asks whether to verify TLS
  (answer No only for a self-signed or development server, recorded as
  `verify_tls` in the agent config), and the manual token-paste path is gone -
  pairing is the single way in, which is also what keeps the credential a
  revocable, self-renewing per-machine device token.
  **Upgrading an existing agent:** verification was previously always off, and
  a `config.toml` written before this release names no `verify_tls`, so it
  takes the new default and an agent pointed at a self-signed or internal-CA
  server will stop uploading with a TLS error. Add `verify_tls = false` to
  `[file-agent]` before upgrading those machines, or re-run setup and answer No.
- Instrument agents now authenticate as their own **machine accounts**, not as
  the person who paired them. Approving a pairing provisions a dedicated
  account the device authenticates as - capped at the editor role, with no
  usable password - so acquisition no longer depends on a human's credential
  and a person leaving never revokes an agent. The person who approved the
  pairing is recorded as the device's sponsor, and is added as owner of the
  acquisition workspaces their agent's uploads create, so they keep seeing the
  data. The machine account itself joins the acquisition workspaces as an
  editor when it is provisioned - the same reach the approver's token had
  before - so a re-paired agent keeps uploading to instruments that were
  already in use. Machine accounts never sign in interactively, are excluded from the
  deployment-wide forced-password-change sweep and the two-factor requirement
  (both meaningless without a browser), do not appear in the user list, and
  cannot be renamed, re-roled or deleted through user management - they are
  managed entirely through Paired machines. Revoking a device now also
  deactivates its machine account and clears all its tokens.
- Paired instrument agents are now first-class devices. Approving a pairing
  creates a registered device - named after the machine's hostname, sponsored
  by the approving user - and binds the issued token to it, so a deployment can
  finally answer "which machine holds this credential, and who vouched for it".
  A new **Paired machines** list under Settings shows each device with its
  service and when it was last seen, and lets you rename or **revoke one
  machine on its own**. Revoking a machine is now the only thing that stops
  that machine: its credential belongs to its own machine account, so
  Regenerate - which replaces the tokens issued to *you* - no longer affects a
  paired agent. Admins and owners can review and revoke any deployment's
  devices within the usual user-management role ceiling. Uploaded files now
  record who sent them (the device for agent uploads, the user for interactive
  ones); rows created before this land as unattributed rather than guessed.
  A deployment flag `require_device_tokens` under `[backend]` (default off)
  refuses agent tokens that are not bound to a paired device - left off during
  the transition so agents paired before this keep working, and turned on once
  every agent machine has been re-paired. The pen-test suite gained checks for
  per-device revocation isolation and the strict-mode gate.
- Acquisition timestamps now use the instrument PC's timezone. The File Agent
  reports its IANA zone with each upload, and the converter resolves the UTC
  offset from it at the file's own acquisition time - correct for an instrument
  in a different zone from the server, across DST, and for backlogged uploads.
  An offset embedded in the raw file still wins where present (TOF); the old
  "assume the converter host's timezone" behaviour remains only as a last resort
  for uploads that carry no zone, and no longer mis-signs a west-of-UTC offset.
  Each sample file records the zone applied and whether it came from the file,
  the agent, or the fallback.
  The agent detects its zone from the operating system. Windows names a *group*
  of zones rather than a city, so a machine can resolve to a neighbouring city
  whose historical DST rules differ; set `timezone` in the agent configuration
  (e.g. `timezone = 'Europe/Helsinki'`) to report it exactly. A machine that
  cannot name its zone simply reports none and the server falls back as before.
  One case stays inherently uncertain: a file whose acquisition time falls in
  the hour the clocks repeat names two instants, and one in the hour they skip
  names none. Vendors like Thermo record a bare wall clock with no offset, so
  the file cannot say which. The converter resolves those deliberately (as the
  pre-transition reading) and logs a warning naming the file and both candidate
  offsets, so an affected timestamp is explainable rather than silently an hour
  out.
- Assignment runs computed outside Mascope can now be published into a sample's
  run history. `POST /api/peak-assignments/sample/{id}/runs/import` accepts a
  finished ledger from an external engine and stores it as a first-class run -
  same tables, same read model, same batch fold-in as a run the app computed -
  stamped with the producing engine, so a reader always knows whose judgement a
  ledger carries. A dense sample's ledger is too large for one request, so an
  import assembles across several: the first creates the run and returns its id,
  follow-ups carry the next row offset, and the last one finalizes. Offsets are
  server-checked and the client names the import with an id of its own -
  required, since a row offset cannot make the request that *creates* a run
  idempotent - so a request retried after a timeout is an idempotent no-op
  rather than duplicated rows, a second run, or a second batch fold-in. `DELETE
  /api/peak-assignments/sample/{id}/runs/{run_id}` releases an upload that will
  never finish, which would otherwise block new assignment work on that sample
  until the nightly retention pass.
  Every id a row carries into a reference column - ionization mechanism, target
  compound, target ion - is checked before anything is stored, so a stale
  reference is a 422 that names it rather than a constraint violation reported
  as something else entirely, and a refused import never leaves a half-open run
  holding the sample.
  What an import may assert stops short of what the server presents as its own:
  it declares the fit-score bands it tiered with and every row's tier is checked
  against them, it discloses what it calibrated against (an import bypasses the
  m/z verification gate because it calibrates client-side), and the calibrated
  P(correct) columns stay empty on imported rows. The in-app engine name is
  reserved, so the provenance badge cannot be forged. Only one run - imported or
  in-app - can be in flight for a sample at a time; a second is refused with 409
  naming the one already running. Retention now budgets kept runs per sample
  *and* engine, so publishing can never evict a sample's in-app history, and
  imported verdicts are excluded from the instrument-wide confidence
  calibration, whose labels stay to runs this server computed. Tune the new
  grace on unfinished uploads with `MASCOPE_PRUNE_KEEP_IMPORTING_HOURS`
  (default 24) and the ceiling on imported runs kept per sample across all
  engines with `MASCOPE_PRUNE_KEEP_PER_SAMPLE_TOTAL` (default 12; runs this
  server computed are exempt from it). Launching runs from the SDK and the run selector's engine badge
  come next.
- The Python SDK can now read persisted peak-assignment results (read-only
  v1). A new `mascope.peak_assignments` resource reads the peak-centric
  assignment runs launched from the app: `list_runs(sample_id)` returns the
  run history, `get(sample_id)` returns the whole ledger of the latest
  completed run (or a given `run_id`) as one DataFrame - one row per observed
  peak, paged through the API internally, with the run metadata attached on
  `df.attrs["run"]` and server-side `tier`/`role`/`source` filters - and
  `detail(sample_id, peak_assignment_id)` fetches a single assignment in full
  (the `alternatives`/`provenance` inspector JSON the slim list rows omit). A
  high-level `mascope.load_assignments(dataset, batches=...)` loader
  concatenates assignments across batches with batch/sample metadata, in
  parity with `load_peaks`; samples without a completed run are skipped and
  logged. Ships with a new tutorial notebook, `10_peak_assignment.ipynb`
  (tier distribution, database-vs-untargeted source split, tier-colored
  mass-defect map, Van Krevelen, drilling into alternatives). Launching runs
  and verifying assignments stay app-side. (#1737)
- Two-factor authentication (TOTP). Any account can turn it on from its
  settings: scan a QR code with an authenticator app, confirm one code, and
  save the ten single-use recovery codes shown once at that point. A deployment
  can also require it - `mfa_required_min_role` under `[backend]` names the
  lowest role covered (`admin` for admins and owners, `guest` for everyone);
  unset, the default, requires it of nobody and leaves existing deployments
  exactly as they were. A covered account is held at a setup screen after
  signing in until it enrols, and cannot turn the factor off again. A name that
  is not a role stops the backend at startup rather than resolving to "nobody",
  so a typo cannot leave a requirement that looks configured and asks nobody
  for anything.
  The session cookie is minted only after both steps pass: credentials for an
  enrolled account return a short-lived, single-use pending token instead of a
  session, and a second request exchanges it plus a code for the session. Every
  surface that trusts the session - the role checks, the realtime channel - is
  therefore unchanged, because none of them ever sees a half-finished sign-in.
  Generating an API access token and approving an agent pairing now ask for a
  current code as well as a session. Both hand out credentials valid for a year
  that are not tied to the browser they were requested from, so a stolen session
  alone must not be able to obtain one; signing in or enrolling counts as
  presenting a code for the next five minutes, so this rarely means entering one
  twice. Changing a password is deliberately not affected - it already requires
  the current password.
  **Recovery, in escalating order**: a recovery code; an administrator clearing
  the factor for a guest or editor, or an owner for anyone but themselves; and
  `mascope prod mfa reset <email>` on the host for when nobody who could do that
  can sign in either. None of them reveals or changes a password.
  **New secret**: `.runtime/secrets/mfa_encryption_key.txt` encrypts the stored
  TOTP seeds. The 1.8.0 CLI generates it when missing before starting the stack,
  so an existing deployment picks it up on its next start - once that CLI is
  installed. **Upgrading:** reinstall the CLI *before* `mascope prod update`,
  right after checking out the release. The older CLI knows nothing about the
  secret, and compose refuses to create the backend without the file after
  stopping the running one. This applies to the unattended updater too: it
  never reinstalls itself, so on a server running `mascope-update.timer`,
  reinstall the CLI as soon as the timer reports 1.8.0 applied - otherwise the
  next reboot starts the 1.8.0 compose file with the old CLI. See
  [maintaining.md](docs/maintaining.md#rolling-out-a-release-across-several-servers).
  Back it up with the others and do not rotate it casually: replacing it makes
  every enrolled seed undecryptable, and each of those users has to sign in with
  a recovery code and enrol again. It is deliberately separate from
  `jwt_secret_key.txt`, which can be rotated freely. A deployment without the
  key starts normally and refuses only enrolment. See
  [Authorization](docs/authorization.md) and `docs/dev/mfa_totp_plan.md`.
- `GET /api/workspaces` now reports `my_role` on every record: the caller's own
  role in that workspace, plus `instrument` on an acquisition workspace, naming
  the instrument whose raw files it holds. The app uses them to disable an
  action the backend would refuse rather than offering it and surfacing a 403 on
  click - the Recalibrate entries in the sample and batch menus, and the Save
  button in the calibration dialog, are now disabled with an explanation for
  anyone without admin in the relevant instrument workspace. Superusers report
  `owner` everywhere, matching what the workspace checks grant them regardless
  of membership.

- The assignment ledger now says whose peaks it is showing. Its header is a
  breadcrumb - batch, sample, and the number of peaks assigned - instead of the
  word *Assignments*, and the caret at its head drops the sample and returns you
  to the batch's peak ledger. Leaving a sample previously meant a meta-click on
  its row in the sample browser or clearing the filter chip in the far corner of
  the window, neither of them anywhere near the table being read.

- Formulas in the assignment ledger can be copied. Hovering one reveals the same
  copy button the batch-peak ledger has; it copies the bare formula, without the
  superscript count of folded isotopologue peaks beside it, and clicking it does
  not change which row is selected.

- **Contributor License Agreement.** External contributors are now asked to
  accept the Ultra Trace Systems Individual Contributor License Agreement once,
  on their first pull request, by replying to the CLA assistant's comment; the
  `CLA Assistant` check blocks merging until every commit author has. The
  agreement and the signature register live in
  [ultra-trace-systems/cla](https://github.com/ultra-trace-systems/cla) and are
  shared with Peaky, so one acceptance covers both projects. Contributors keep
  their copyright and Mascope stays Apache-2.0. See
  [CONTRIBUTING.md](CONTRIBUTING.md#contributor-license-agreement).

- Design note: **isolated deployments - reaching and updating a server with no
  internet route** (`docs/dev/isolated_deployment_plan.md`). For sites where
  the Mascope server has no route to the internet and only the instrument PC
  next to it goes online, on the customer's say-so. The note inventories every
  place the deployment reaches out today and what breaks without a route, puts
  an egress allow-list first as the option that costs nothing, and then
  proposes: administrator access through a customer-switched subnet route on
  the instrument PC instead of a remote-desktop hop; a signed release bundle
  (images, manifest, git bundle, CLI wheels) dropped into an inbox that the
  existing unattended updater applies with its usual window and grace rules; a
  redacted support bundle travelling the other way; and the host-level hygiene
  (time, TLS, patching, backups) an isolated server needs. A design document
  only; no behaviour changes until it is signed off and implemented.

### Removed

- **Copy assignments to batch, and the batch-wide assignment run.** With the batch
  ledger primary they had nothing left to do: every processed sample folds into
  the ledger without a run, the untargeted search runs once per batch peak, and
  a species is curated once at its batch peak. The sample context menu's *Copy
  assignments to batch...* and the batch context menu's *Assign peaks* are gone,
  with their routes (`GET`/`POST /api/peak-assignments/sample/{id}/copy-to-batch`,
  `POST /api/peak-assignments/batch/{id}/assign`). The reserved `mascope-copy`
  engine name stays reserved, so an import still cannot forge it. The copy
  design note is marked retired.

- SDK: the `09_composition_assignment.ipynb` tutorial is retired. It rolled
  its own untargeted composition assignment client-side, predating the
  server-side assignment engine; next to the engine's persisted, arbitrated,
  calibrated runs it taught a workflow that produces different scores and no
  ledger. The remaining notebooks close the gap: `10_batch_stages.ipynb` is
  now `09_batch_stages.ipynb`, and the supported path is
  `10_peak_assignment.ipynb`. **Upgrading:** `copy_examples` never overwrites or
  removes anything, so an existing `mascope_examples/` folder keeps the old
  files. Delete `09_composition_assignment.ipynb` and `10_batch_stages.ipynb`
  from it before re-running `copy_examples`, or you keep the retired notebook
  and end up with batch-stages twice under two numbers.

### Changed

- **The untargeted search now starts on narrower defaults, and remembers what
  you set.** A composition search opened on 10 ppm over
  `C0-100 H0-100 O0-100 N0-100`, which is wider than high-resolution data
  warrants and slower than it needs to be; it now starts on 3 ppm over
  `C0-80 H0-160 O0-50 N0-20`. The three controls that ask for these
  parameters - the composition search pane, the per-sample "Assign peaks"
  launcher and the batch "Search untargeted" launcher - used to disagree about
  where a value came from: the pane restored its last two values from browser
  storage while both launchers reset to the server defaults on every open, so
  the same parameter had two answers depending on which control you opened,
  and a range narrowed for a search was gone by the time you ran an assignment
  with it. They now share one record: the shipped default until you change
  something, your value afterwards, on every surface and across reloads. Each
  form carries a **Reset to defaults** control, which clears exactly the
  fields that form shows, and is disabled while they are all still at the
  default. Only fields you actually changed are remembered, so a default
  Mascope moves in a later release moves for everyone who never touched that
  knob. The formula range is validated wherever it is typed, so a half-written
  range can no longer be saved or launched with. The batch search still forces
  the untargeted stage on - that button *is* the stage - regardless of the
  shared switch.

- **MS2 spectra can be kept apart by collision energy.** A stepped-energy
  acquisition measures one precursor at several energies as separate scan
  events; grouping on precursor m/z alone averages them into a single spectrum
  whose reported energy is their mean - a number the instrument never used.
  Scans can now be grouped by precursor *and* activation, so such a run yields
  one averaged spectrum per step: `GET
  /api/samples/{id}/ms2/centroids?by_activation=true` keys its spectra
  `"<parent m/z>@<activation>"` (e.g. `"137.096@hcd40.00"`), mirroring the
  instrument's own scan-filter notation. Without the option the route answers
  as before - one spectrum per precursor, keyed by its m/z - so scripts and SDK
  installs written against it keep reading the same keys; every spectrum now
  also carries `parent_peak_mz` and `activation` (empty for one that spans every
  activation). The activation is lower-cased, so the two reader backends key a
  spectrum identically whichever of them read the file. `.../ms2/summary` gains
  `groups`, one record per step with its activation, calibrated `hcd_energy`,
  scan count and time span, ordered by precursor and then by acquisition; its
  `hcd_energy_map` now lists the energies a precursor was measured at instead
  of their mean, flattened across the steps, so read `groups` when the step an
  energy belongs to matters.
  `.../ms2/timeseries` takes an optional `activation` to narrow to one step and
  still spans them all by default, which is the view that shows fragments
  changing as the energy steps. `Ms2Resource` in the SDK passes both options
  through, `by_activation` off by default as on the server, and the MS2
  analysis notebook (`tooling/notebooks/ms2_analysis`) asks for the split and
  selects a group rather than a precursor -
  its dropdowns, fragment table, CSV export and charts now carry one entry per
  step, labelled with its activation.
- **M0 is the monoisotopic peak everywhere.** The assignment engine now takes an ion's
  monoisotopic isotopologue - the formula without an isotope marker, each element at
  its most abundant isotope - as its M0: the row that carries the assignment, the
  reference the M+1, M+2 labels count from, and the peak a family folds under in the
  batch ledger. It took the most abundant isotopologue before, which is the same peak
  for most ions but not for bromine- or chlorine-rich ones, whose assignment now sits on
  the lightest peak of the cluster with the tallest as its M+2, as in an isotope table;
  no isotopologue is labelled below M0 unless an element's most abundant isotope is not
  its lightest (iron's M-2). The inspector's abundance column reads a run's rows as
  fractions of the family's most abundant isotopologue as well. Runs and ledgers
  computed before this keep their old roles until re-assigned or rebuilt.
- **The peak-assignment status badge is a column of its own** in the sample browser,
  after the sample name by default, and can be moved or hidden through the
  table-controls cog like any other column. A stored table configuration gets it in
  the default place.
- **Search untargeted asks for its parameters first.** The Batch peaks pane's
  *Search untargeted* now opens the same parameters dialog as a per-sample run
  - m/z precision, formula ranges, the peak ceiling, the intensity threshold
  and the number of alternatives kept - with the untargeted stage itself
  pinned on, and posts the settings to the search route
  (`POST /api/batch-peaks/batch/{id}/search-untargeted`, which already took
  them). Unset fields fall back to the server defaults, as before.

- **Compute batch peaks is now Rebuild batch ledger**, and it folds every sample
  of the batch: from its assignment run where it has one, otherwise assigned
  from the known compositions and folded without a run, the way ingest does. A
  batch that predates the ledger, or was never assigned, gets one from this
  button alone; the outcome messages say what was folded and why a sample is
  skipped.

- **Ingest folds a sample into the batch ledger without writing a run, by
  default.** `peak_assignment_ingest_ledger` now defaults to `"batch"`: a
  newly processed sample is assigned from the known compositions and folded
  into its batch's peaks as member rows of some 200 bytes per detected peak,
  and its Sample view is served from the batch ledger (the run selector shows
  it as *Batch ledger*). No per-sample run is written unless someone asks for
  one - *Assign peaks* on the sample, or an import - which is also what buys
  the inspector's per-peak alternatives and error figures and hand curation
  for that sample. Set `peak_assignment_ingest_ledger = "sample"` under
  `[meta]` to keep writing a run per ingested sample as before, at about a
  kilobyte per detected peak. The operator guide's cost figures are updated
  to match.

- **The batch ledger's member row stores only what a trace point and a vote
  need.** A member (one row per detected peak per sample in the batch ledger)
  stored its peak's absolute m/z, its formula as text and its tier and role as
  strings, all in double precision. It now stores the m/z as an offset from its
  anchor, the tier and role as small integer codes, intensity, fit and
  probability in single precision, and no formula copy - the anchor's candidate
  registry names it. Measured on a real 32-sample batch whose members are all
  linked to ledger rows: the member tuple went from 165 to 136 bytes and the
  table from 303 to 274 bytes per member with its indexes; a member folded at
  ingest without a run carries no ledger link and no index entry for it, about
  200 bytes in all against the roughly 1,000 a ledger row and its occurrence
  cost before this epic. The m/z recovered from the offset matched the ledger
  row's own to nine decimals on every one of the batch's 28,810 members.
  Nothing changes on the wire: the series, counterpart and derived-ledger reads
  return the same absolute m/z and tier names they always did. One migration,
  converting in place.

- **Ingest can fold a sample into the batch ledger without writing a run.** A
  new `[meta]` setting, `peak_assignment_ingest_ledger`, chooses what an
  ingest-time assignment writes: `"sample"` writes a per-sample run and folds
  it; `"batch"` - the default, see the entry above - runs the same database-first
  assignment and folds the result straight into the batch peaks, writing no
  per-sample run - the Sample view is then served from the batch ledger. That
  removes the per-sample rows, about half of the per-peak database cost and
  mostly placeholders for peaks nothing assigned, while every sample is still
  assigned as it arrives. An explicit run on such a sample still writes one and
  restores what only a run keeps: per-peak alternatives and error figures, and
  hand curation. The ingest ceiling applies to both modes.

- **A sample the batch ledger knows but no run describes still has a Sample
  view.** Deleting or pruning a sample's assignment runs used to leave its
  Sample tab empty - grey spectrum, no ledger - although its peaks were still
  in the batch ledger. The runs listing now carries one derived run per such
  sample (engine `batch`, listed after the real runs), and the ledger and
  inspector reads answer for it from the batch peaks: formula, ion formula,
  mechanism, tier, fit, P(correct), role and isotopologue family come from the
  member rows and their anchor's candidate registry, and the inspector's close
  alternatives are what the rest of the batch saw at that m/z. Derived rows
  carry no mass or abundance error, isotope label, source or target link -
  those are a run's numbers - and cannot be curated (the server answers 409
  and the inspector withholds the controls), but a verdict can be recorded
  against them. An imported run can no longer claim the `batch` engine name.
  This is the read model the next step, ingest folding a sample without
  writing a run, will serve.

- **The batch ledger stands without the per-sample ledger.** A batch peak's
  consensus used to be recomputed by joining every member back to its
  `peak_assignment` row for the ion formula, the mechanism, the calibrated
  probability, the member's role and its isotopologue link - so a run deleted
  or pruned afterwards left members that contributed nothing to those, and a
  later recompute could blank an anchor's ion formula, mechanism and family
  link for good. Each member now carries those fields itself and names its ion
  formula and mechanism by index into its anchor's new append-only candidate
  registry (`batch_peak.candidates`). One migration adds the columns and
  backfills them from the ledger rows still linked; a member whose row is
  already gone keeps its formula and gets an entry with no ion formula behind
  it, which is what a recompute could recover for it before. Nothing changes
  in the API or the UI. First step of the batch-primary design note
  (`docs/dev/peak_assignment_batch_primary.md`).
- **A release can now be published as a candidate first.** A pre-release tag -
  `vX.Y.Z-rc.1`, also `-beta.N` / `-alpha.N` - is a first-class release
  everywhere a version is resolved: the checkout reports it, `mascope prod
  update --version` accepts it, the deploy pulls the images published under
  that name, and a successful update aligns the checkout to it. Previously
  only a bare `vX.Y.Z` matched, so a checkout sitting at a candidate tag fell
  through to the rolling `latest` build **silently** - the fallback's warning
  fires only when git resolves nothing at all - and a reboot would do it again,
  against a database the candidate had already migrated. What a candidate
  deliberately does *not* do is find anyone by itself: `prod update --auto`,
  the update timer and the in-app File Agent download all read GitHub's
  `releases/latest`, which excludes pre-releases, so reaching one is opt-in
  (pin it, pass `--version`, or check the tag out). Dated build tags
  (`v{date}-{sha}`) still resolve as build ids and not as releases, which is
  why the accepted suffixes are the three conventional labels rather than
  SemVer's full grammar - a hexadecimal hash cannot spell `rc`. The label must
  carry a number (`-rc.1` or `-rc1`, not a bare `-rc`), since a candidate is
  one of a numbered series and no image is published under the bare name. The
  `verify-zenodo` release job is skipped for a pre-release, since the concept
  DOI resolves to the most recently archived version and a candidate must not
  become the one the citation badge points at. See the developer guide,
  "Cutting a pre-release", and the maintainer runbook, "Running a release
  candidate".

- **An unattended update never moves a deployment backwards.** `prod update
  --auto` resolves its target from `releases/latest`, which excludes
  pre-releases - so a site piloting a candidate resolved a target *behind*
  what it was running, and nothing downstream ordered the two: the update is
  classified on inequality of the Alembic head and of the image digest, so the
  older release read as a pending update and the nightly timer applied it.
  That ended the pilot silently where the candidate carried no schema change,
  and where it did, booted images whose migrations do not contain the revision
  the candidate had already written - which `db_init` fails and the backend
  never starts from. `--auto` now compares the newest release against what the
  deployment would boot and reports "nothing to do" when it is already ahead,
  so the timer can stay enabled during a pilot and picks the site back up by
  itself once the real `vX.Y.Z` ships.

- **A checkout at a tag that is not a release now says so.** `_deploy_version`
  warned only when git resolved nothing at all, so a checkout deliberately
  moved to a `v`-prefixed tag this codebase does not recognize - a typo, a
  suffix outside `alpha`/`beta`/`rc`, another project's scheme - deployed the
  rolling `latest` build in silence, and `prod doctor` read it as clean
  because both sides of its comparison collapse the same way. The fallback now
  names the tag it refused and the shape it accepts.

- **The highest release tag at HEAD wins**, rather than the first git happens
  to list. Git sorts tags by refname, so a commit carrying both `v2.0.0-rc.1`
  and `v2.0.0-rc.2` reported the superseded candidate, and a checkout
  configured with `tag.sort=version:refname` plus `versionsort.suffix=-rc`
  reported the candidate over the release itself. Ordering is by SemVer
  precedence now: a candidate ranks below its own release, and `-rc.10` above
  `-rc.9`.

- **A mis-flagged release fails its own run.** Whether a release is a
  candidate was asserted twice and reconciled nowhere - by the tag's suffix,
  and by the "Set as a pre-release" checkbox that `releases/latest` (and so
  the update timer and the in-app File Agent download) actually follows. One
  forgotten click published a candidate as the release the whole fleet
  follows. `check-release-kind` now gates the jobs that publish and fails when
  the two disagree in either direction. Because `release` events run the
  workflow from the default branch, the file has to be on `master` before the
  first pre-release is published; the workflow and the developer guide both
  say so.

- **The two consumers that restated the release-tag rule follow it again.**
  The security assessment's currency check could not classify a box running a
  candidate, so its "assessed build is stale" alarm silently never fired for
  the deployments most likely to be forgotten (and it now orders a candidate
  below its own release, which `sort -V` does not). The File Agent installer
  build fell back to `0.0.0.0` for a pre-release tag, shipping a signed,
  published installer whose Windows file version was indistinguishable from a
  dev build's.

- **The assignment ledger stores its JSON leaner, without changing what it
  serves.** Two of the ledger's largest costs were repetition rather than
  information. Every database-sourced row repeated the confidence calibration
  its `p_correct` was read off (instrument, provisional flag, source - 90
  bytes a row) although one curve serves a whole run; it is now recorded once
  per run as `confidence_calibration`, served on the runs endpoint, and folded
  back into each row by the assignment detail read, so the inspector and the
  SDK see the same `provenance.calibrated` / `provenance.calibration` they
  always did. And the untargeted finder's formula-only alternatives - 99 % of
  all stored alternatives, about 70 bytes each for 16 bytes of content - are
  stored as `[formula, plausibility]` and expanded on read, so every API and
  SDK consumer keeps receiving the dict. Together about 13 % off the ledger on
  a measured Stage A+B run; one migration rewrites the rows already stored.

- **The assignment tables cost less disk, and ingest-time assignment can be
  bounded.** Assignment at ingest writes one ledger row and one batch-peak
  occurrence per detected peak - about 1 KB per peak, or 2-8 MB per typical
  sample, growing with everything a deployment acquires. Measured on real
  ledgers, a third to a half of that was index, and the batch-peak table stood
  at eighteen times its compacted size because every fold rewrote every anchor
  it touched. This release trims what it can without changing the data:
  `peak_assignment` loses two redundant indexes (the run-id one duplicated the
  unique constraint, the peak-id one was never used) and indexes its four
  nullable references only where they are set, **12 % off the table**;
  `batch_peak_occurrence` is keyed by (batch peak, sample) instead of a random
  surrogate id nothing read, **27 % off that table**; the batch-peak consensus
  is written only when it changed, a backfill recomputes each anchor once at
  the end instead of once per sample, and the three tables get autovacuum
  thresholds sized for their churn (plus a fill factor on `batch_peak` for
  in-place updates). The retention pass now keeps the newest **2** completed
  runs per sample and engine (was 3) - the current result and the one it
  replaced - and the docs say what it reclaims: re-runs only, never a sample's
  ingest run, which is its only run until someone re-assigns it. Two new
  `[meta]` settings bound the ingest-time cost without switching the feature
  off: `peak_assignment_on_ingest = false` assigns on demand only, for
  high-throughput instruments where ingest ledgers run to tens of gigabytes a
  month; `peak_assignment_ingest_max_peaks` (default 100000, 0 disables) skips
  a single very dense acquisition at ingest, logs it, and leaves the sample
  assignable explicitly. One migration, run before the stack serves; the API
  and UI are unchanged.

- **The "no adduct" explanations in the peak inspector are in plain
  language.** Both said "No adduct:" and then described the machinery -
  a candidate "the finder listed", a formula that "cannot be verified" - using
  *verified* for committing an assignment, which in Mascope means something
  else entirely: a verdict a person records about evidence. The first now says
  the formula is not assignable to this peak and why, or, once the peak's
  alternatives have been measured, gives the specific reason no adduct reached
  it. The second is the one that mattered more: it appears on the assignment a
  hand-made override replaced, where *use this* would normally undo the
  change, and it has to explain that this particular undo cannot be done at
  all because the replaced assignment named no adduct. It said so in a single
  clause and then recommended re-searching, which reads like the undo. It now
  says plainly that the undo is not available here, and that re-searching
  assigns the formula again but as a new assignment - so the isotopologues the
  override cleared stay cleared.

- **The assignments browser header is one row again.** It had grown to four
  controls - run selector, *Isotopologues* toggle, verdict filter and *Assign
  peaks* - in a column the user can drag to half a window, so the last of them
  were simply clipped off the edge of the pane and became unreachable at the
  widths people actually work at. The two that describe the run rather than the
  table, the **run selector** and **Assign peaks**, moved up into the switch bar
  beside *Targets / Assignments*, one row above the ledger they used to sit
  inside; the selector takes whatever width the switch leaves it. The two that
  only change how the table reads, the
  **Isotopologues toggle** and the **verdict filter**, are behind a cog at the
  end of the tier-chip row, so everything that narrows the table is on one row
  and the cog is the same table-controls affordance the sample and ion browsers
  already use. Both keep their setting while the menu is closed. The verdict
  filter is now a chip strip rather than a dropdown, which is what makes the
  menu usable from the keyboard at all: a dropdown inside it swallowed the
  Escape key that closes the menu, in a panel Tab cannot leave either. The bar
  wraps rather than clips if the column is narrowed far enough. Nothing changes
  with peak-centric assignment turned off, and there is still exactly one
  *Assign peaks* button on screen at a time.
- **The batch-peak browser's header now matches the sample one.** The batch
  ledger kept the layout the sample ledger had just moved away from, so
  switching between a batch and one of its samples rearranged the header: the
  *Targets / Assignments* switch sat centred over the batch ledger and to the
  left over the sample one, the *Isotopologues* toggle was on the panel header
  in one and behind the tier row's cog in the other, and *Compute batch peaks*
  was in a corner *Assign peaks* had vacated. The two headers are now the same
  shape. The switch is left-aligned in both. **Compute batch peaks** moved up
  into the switch bar, in the corner and the style *Assign peaks* uses one
  focus level down, so the action that fills the ledger is always in the same
  place. The **Isotopologues toggle** is behind a cog at the end of the
  tier-chip row, keeping its setting while the menu is closed and opening with
  the switch focused, as its counterpart does. A refused or failed compute is
  still reported below the table it is about.
- **An assignment's confidence tier now reflects the chemistry as well as the
  fit.** A tier is meant to say how strong the case for a peak's formula is, but
  it was read off the fit score alone - which measures only how well the
  measured isotope pattern matches the prediction. A formula that matched the
  mass beautifully while describing an unlikely molecule therefore took the
  ledger's strongest word. The engine already weighed both when deciding which
  formula wins a contested peak, so the two could disagree on the same row: a
  formula could win on the combined evidence and then be tiered as though it had
  fit cleanly. The tier now comes off that same combined measure - the fit
  weighted by how chemically plausible the formula is - everywhere a tier is
  decided: both engine stages, a hand-edited row, a row copied to another sample,
  the composition search's preview, and the check an imported ledger is held to.
  The fit score itself is untouched and is still shown as the pure measurement;
  what changed is which number decides the band. The percentage on a tier chip is
  now that combined measure rather than the fit, so the chip's number and its
  label can no longer contradict each other. On the batch-peaks ledger the chip
  shows no percentage at all: a batch peak's tier is a vote across the samples it
  appears in, not a threshold on any one number, and pairing it with one sample's
  figure implied an arithmetic that never existed.

  Practically, most rows do not move. Chemical plausibility is 1.0 for the large
  majority of real formulas, so for them the combined measure is just the fit. On
  the published demo dataset - every sample assigned, 77,911 rows carrying a
  formula - 92.8% score the maximum plausibility, and about 7% of rows change
  tier, in both directions. What moves down is the chemically implausible; what
  moves up is a clean, ordinary formula whose fit sat just under the old line.
  The two thresholds keep their names and move onto the new scale (0.8/0.5 ->
  0.75/0.45), chosen against that demo ledger as the pair that stays closest to
  the split it replaces. They remain directional starting points rather than
  calibrated truth, and per-instrument recalibration is still the open follow-up.

  For anyone publishing a ledger into Mascope from another engine: nothing new
  has to be sent. Declare the run's `tier_bands` on the new scale and keep
  sending each row's `fit_score` and `assigned_formula` as before - plausibility
  is computed from the formula, so the server derives each row's evidence itself
  rather than taking a number on trust.

- **Computing batch peaks** now shows how far along it is. The backfill folds a
  batch one sample at a time but reported only once the whole thing was done, so
  all the button could offer was a spinner - for minutes on a large batch, with
  no way to tell a slow run from a stuck one. It now fills the app's progress bar
  as it walks the batch. The button stops spinning on the same packet as before,
  the one that says the run ended, so a run that failed still releases it. The
  bar counts samples looked at rather than samples folded, so on a batch where
  nothing has been assigned yet it fills and then reports that there was nothing
  to compute - that batch's state, not a contradiction.

- Selecting **every** batch peak no longer locks up the app. The *Batch peaks*
  ledger lists every anchor in the batch, singletons included, so on a large
  batch "select all" is tens of thousands of rows - and everything downstream
  was priced per row: a chart trace and a legend entry each, one series request
  per hundred rows issued strictly one after the next, and, in the shared
  selection plumbing, a log line and a scan of the whole selection per record.
  The tab locked up before the first trace appeared. The ledger now selects at
  most 300 batch peaks at a time, and says so where the gesture was made rather
  than leaving it to be inferred from a chart drawing fewer traces than the
  ledger shows ticked. The list itself is unchanged - every batch peak is still
  there to be selected - and the tier chips and the Formula column's filter are
  how you choose which 300: filter first, then select. The chart's series
  requests now go out together instead of in turn, and changing the selection
  while they are still in flight cancels them, so a plot can no longer be
  assembled from two different selections.

- The strongest assignment tier is now called **assigned** rather than
  *identified*. In mass spectrometry an identification is read as MS2- or
  reference-standard-level evidence, and what the engine actually does is
  assign a molecular formula from accurate mass and an isotope pattern - real
  evidence, but not that. The tier now claims what it can support, and matches
  the vocabulary of the external assignment engine the app interoperates with.
  The other three tiers - *candidate*, *below assignability*, *unassigned* -
  are unchanged.

  Nothing published needs to be re-imported. The API still accepts the old
  spelling wherever a client can send one: as a tier on an imported ledger row,
  as a `tier_bands` key, as the `tier` filter on the per-sample assignment
  ledger and on the batch-peak ledger, and as the run-config key
  `identified_threshold` (now `assigned_threshold`). Each is
  normalised on the way in, so a ledger exported before the rename imports
  unchanged and an SDK client pinned to the old vocabulary keeps working - but
  nothing is ever stored under the old name again. **Responses carry the new
  spelling**: a client that matches on the literal `"identified"` in a tier it
  reads back has to be updated, since the compatibility runs inbound only. A data migration rewrites the
  tier wherever it is already stored: on the per-sample ledger, on batch peaks
  and their per-sample occurrences, and in the two JSON columns whose keys carry
  the name. On any deployment it should rewrite nothing, since none has the
  workflow enabled yet; it is there for databases developers already have, where
  an unrecognised tier would otherwise be quietly counted as *unassigned*.

- **One *Targets* / *Assignments* switch.** The switch above the browser is the
  only one, and it decides both what the browser lists and what the *Batch*
  overview plots, so the two can never sit on different sides. That pairing
  matters: the *Assignments* chart plots exactly the batch peaks selected in the
  ledger, and that ledger is only on screen in *Assignments*, so a chart left on
  the other setting was being driven by a ledger you could not see. The choice
  is remembered across reloads. During development the *Batch* tab carried a
  second switch of its own, unsaved and independent of the first; it never
  reached a release. With peak assignment switched off the switch is hidden and
  everything stays on the targeted view, as before.
- **The interface follows the updated brand guidelines.** Three changes land
  together, all of them appearance only - nothing moves and nothing behaves
  differently.

  *The orange accent is quieter, and the selection wash is finally a wash.* The
  accent is swept from the brand safety orange into eleven shades, and that
  sweep used to carry the seed's full colorfulness to every shade. Almost none
  of them could be shown that way on a normal screen, so each was quietly
  flattened on its way to the display, arriving off its intended brightness and
  off its intended hue - the pale end as a vivid peach rather than a tint, the
  dark end as maroon rather than orange. Every shade now takes the most color
  the screen can actually hold at its brightness, which is how the guidelines
  build their own oranges. Selected rows in the peak and match tables are
  washed in a soft cream instead of banded in orange. On a light theme the
  accent also steps down to the deeper orange the guidelines reserve for
  buttons, links and text on light backgrounds - quieter, and the first version
  of it to carry a white label at full WCAG AA. The dark theme keeps the same
  hue but pulls its intensity back: at full strength the accent is the most
  saturated orange a screen can produce, and carrying tabs, buttons, focus
  rings and every selected row in it at once is tiring to work against. It
  cannot simply use a darker orange there, because the same color is both the
  button fill and the text on the page behind it, and a darker one stops being
  readable as text. Muting it instead leaves every contrast measurement exactly
  where it was.

  *Formulas and m/z values are set in IBM Plex Mono.* The guidelines treat the
  mono face as part of the identity rather than a fallback, and the code labels
  throughout the assignment views had been asking for it all along - they had
  nothing to resolve to, so they rendered in whatever monospace face the system
  happened to offer. It is self-hosted alongside Plex Sans; no font is fetched
  from a third-party CDN.

  *Status colors now have a value per theme.* Success, warning, error and
  information each carry their own color on light and on dark, taken from the
  guidelines. One value used to serve both themes, which left the light theme
  badly short - a warning read at 1.9:1 against the page, far under the 4.5:1
  that text needs. Every status color improves, most of them substantially.
  Orange no longer signals anything: the guidelines keep it as the brand
  accent, and the flags that had borrowed it - poor isotope match, tied
  candidates, provisional assignment - are warnings and now say so.

- **Peak assignment ships off, and switching it on is one setting.** With it on,
  a composition is assigned to every peak of a sample as it is processed (the
  fast database stage only - the untargeted search stays something you launch
  deliberately), the assignment views are present, and the
  `/api/peak-assignments` write routes accept work instead of answering 403. A
  deployment runs without it unless its env config opts in, so an upgrade
  changes nothing here by itself. Targeted matching is unchanged either way:
  assignment is an addition, not a replacement. The target collections, ion
  tables and batch overview behave exactly as before, and the *Match* tab stays
  where it is - with the match-parameter drawer and *Rate Match* it carries,
  which the Sample tab does not. The two views answer different questions and
  are meant to be used together: Match reads one target ion across the batch,
  the Sample tab reads every peak of one sample.
  **What switching it on costs.** Processing a sample also folds it into its
  batch's ledger, so it takes a little longer and uses more database space -
  about 200 bytes per detected peak, permanently; nothing reclaims those member
  rows. An explicit run (*Assign peaks*, or an import) writes a per-sample
  ledger as well, about 0.8 KB per peak, and those runs are what the nightly
  retention timer a `tooling/ubuntu.sh` host runs bounds, keeping the newest
  runs per sample. Budget disk accordingly - see `docs/maintaining.md`. Samples
  processed before it was switched on are not assigned retroactively; *Rebuild
  batch ledger* folds them in.

  To switch it on, set `peak_assignment = true` under `[meta]` in the env
  config:

  ```toml
  [meta]
  peak_assignment = true
  ```

  Then `mascope prod up`. That starts the ingest work, opens the write routes,
  and shows the assignment views - one restart is the whole procedure, see the
  entry below, and `false` plus a restart reverses it.
  (`MASCOPE_PEAK_ASSIGNMENT=1` moves the backend only and is a development knob:
  the web app reads the `[meta]` value, so the assignment views would stay
  hidden over write routes that accept work.)

- **The web app reads the config the server is running on, not the one its image
  was built with.** `[meta]` reached the frontend only as a JSON blob compiled
  into the bundle at image build time. That is the wrong moment. A deployment
  provisioned with `mascope init` keeps its own config layers, which no update
  rewrites, while its images come from the registry built against the
  repository's - so the two could be different revisions of the same file, and
  the UI would offer features the backend answered 403 for. The frontend
  container is now handed the resolved runtime and publishes it to the browser
  at start, so both halves of every `[meta]` flag always agree. Flipping
  `peak_assignment` or raising `tus_max_upload_gb` is a stack restart; it no
  longer needs a frontend rebuild, and nothing needs reconciling by hand after
  the upgrade. A stack that passes no runtime (the demo compose) keeps using the
  baked-in copy exactly as before.

- Target compound formulas are now enforced by the database, not just by the
  API. `validate_compound_formula` already refused a bare numeric mass such as
  `"136.1252"` in place of a composition, but only on the Pydantic request
  models - so the rule held for anything arriving over HTTP and for nothing
  else. A db script, hand-written SQL, or a restored dump from an older server
  could still put one in, and a sweep across deployments found rows that had:
  two databases still held mass-based compounds, one of them with tens of
  thousands of `match_ion` rows depending on them. A
  `CHECK` constraint on `target_compound` now refuses one on every INSERT and
  UPDATE. It is added `NOT VALID`, so a server still holding a legacy row
  upgrades cleanly instead of aborting; clean those rows up and run
  `VALIDATE CONSTRAINT` separately where a hard guarantee is wanted. Note that
  a legacy mass row cannot be edited in place afterwards - changing its formula
  works (that path deletes and re-creates the row), but a partial update that
  leaves the formula alone is refused.

- Explicit **bracket isotope notation** in a target compound formula
  (`[13C]C5H12O6`, `C[13]C5H12O6`) is no longer accepted, on the API and in the
  database. Isotope patterns are always generated from the formula, so pinning
  an isotope on the compound asks for a single monoisotopic species where a
  full pattern gets computed regardless. This spelling was accepted until now,
  so a stored compound that uses it can no longer be saved from the target
  collection editor, even for an unrelated edit - give the unlabelled
  composition instead. **Caret isotopes (`^N` = 15N) are unaffected** and stay
  valid: those name a labelled *reagent*, a genuinely different substance, and
  a natural-abundance pattern is still computed around them.
- Blocking filestore work no longer runs on the API's event loop. Reading a
  spectrum, peak list or timeseries, applying an m/z calibration, aggregating a
  batch and exporting peaks all reach zarr synchronously, and since the zarr 3
  migration those paths take a cross-process lock that another process - a
  sibling API worker, or the file converter - can hold for the length of a whole
  write. On the event loop that stalls every other request the worker is
  serving, not just the one doing the work. Those calls now run in a worker
  thread.
  Two details decided the shape of the fix. The loaders return lazy dask
  objects, so each offload has to span the call *and* the materialization that
  follows it - wrapping only the call moves metadata into the thread and leaves
  every chunk read on the loop. And the two calibration `apply` bodies are
  offloaded whole rather than per write, under a lock covering the whole
  recalibration. Each body rewrites several m/z axes and then records the new
  calibration, and a reader must not catch it half-done - nor a second apply
  slip past the already-applied guard, which on the Orbitrap path would apply
  the cumulative factor twice. Running on the event loop used to give that for
  free, since neither body contains an `await`; moving them to a worker thread
  gives it up, because two callers get two threads and run at the same time.
  Hence the explicit lock, which is also the inter-process one, so it holds
  against a sibling worker and the file converter as well.

- A `delete-sync-dirs` filestore action reclaims the `.sync` directories that
  zarr 2's synchronizer left behind. They are inert after the zarr 3 upgrade -
  nothing reads or writes them - so this is a one-shot cleanup rather than a
  migration, and it removes only `*.sync`, never a store or a live lock.

- Dropped the exact `numcodecs` pin and relaxed `zarr` to a `>=3.3,<4` range,
  closing a long-standing TODO. `numcodecs` is not imported anywhere in Mascope;
  it arrives through `zarr`, which declares `numcodecs>=0.14` itself, so pinning
  it in three places only fought that constraint. It is also what blocked the
  routine 0.15 to 0.16 bump: `numcodecs` 0.16 removed two symbols that `zarr` 2
  imported at module scope, so neither package could move until `zarr` 3 landed.
  The chunking failure the pins were introduced for does not reproduce: TOF files
  from three instruments now convert and load cleanly, so dependency updates to
  either package are ordinary bumps again, judged by the test suites.

- Upgraded `zarr` from 2.18.2 to 3.3.0. Existing sample files are unaffected:
  zarr 3 reads and updates the v2 stores already in the filestore in place, and
  Mascope now pins the default on-disk format to v2 so newly written stores
  match the ones beside them, keeping the filestore in a single format and a
  downgrade to zarr 2 possible.
  zarr 3 removed its synchronizers, which is how concurrent writes to a sample
  file used to be serialized across processes. That protection is now explicit:
  writes take a `fasteners` inter-process lock held for the whole
  read-modify-write, so the backend workers and the file converter still cannot
  interleave writes to the same store. The lock is coarser than the per-chunk
  locking it replaces, and covers a case the old one did not - inside
  `_process_chunk_sync` a chunk's read and its matching write are now in the
  same lock, where previously two processes could interleave between them and
  lose an update. It is taken with a timeout rather than `fasteners`' unbounded
  default, because these writes are entered from async request handlers and a
  holder in another process would otherwise pin a worker's event loop
  indefinitely. Note that zarr 3 still accepts a `synchronizer=` argument and
  ignores it, so this had to be replaced rather than merely removed.
  One further behaviour change is handled explicitly: zarr 3 answers "is this
  variable present", `group_keys()` and `groups()` from a store's consolidated
  metadata when it exists, where zarr 2 always listed the store. Every
  membership test and store listing therefore goes through
  `mascope_file.io.open_zarr_store`, which reads the live store. This matters
  most on the write paths, where the difference is silent rather than loud: a
  recalibration would skip a group that a stale `.zmetadata` omits, leaving one
  store's groups on two different m/z axes, and a partial peak update would
  drop a variable's write entirely. A `peak_timeseries.zarr` whose `sparsity`
  array exists on disk but is missing from a stale `.zmetadata` is likewise
  repaired on the next read exactly as before, rather than being treated as
  absent.
  Two smaller consequences of the swap: the lock is a *file* where zarr 2's
  synchronizer left a `.sync` *directory*, so the glob-and-delete sweeps over a
  sample directory now remove either kind rather than failing on the file; and
  the `.sync` directories written by zarr 2 are left orphaned by the upgrade.
  They are inert - nothing reads or writes them - and any sweep that runs over
  a sample directory clears them, but a long-lived filestore can reclaim the
  inodes early with the new `delete-sync-dirs` filestore action, run inside the
  backend container as
  `python -m mascope_backend.db.admin.filestore delete-sync-dirs`.

- Applying an m/z calibration to a sample file that has no `peak_timeseries.zarr`
  now warns and completes instead of failing the whole calibration. The handlers
  always meant to tolerate that case, but the exception they caught was zarr 2's
  `PathNotFoundError`, a `ValueError`, which never covered the `FileNotFoundError`
  that the loader itself raises for a variable that is simply absent. zarr 3
  raises `GroupNotFoundError`, a subclass of `FileNotFoundError`, so one clause
  now covers both.
- The upload size cap now applies to browser uploads too. Web uploads were
  capped in the browser at 2.5 GB whatever `tus_max_upload_gb` said - below
  even its 5 GB default - so raising the cap only ever helped the SDK and
  the instrument agents. **Upgrading:** the setting moves from `[backend]` to
  `[meta]` in the env config toml. A value left under `[backend]` keeps
  working and is moved automatically with a warning, but move it, because
  only the `[meta]` copy reaches the web app. Both halves read it at start, so
  raising the cap for browsers, the SDK and the agents alike is a stack
  restart - see *The web app reads the config the server is running on*.

- Running an m/z calibration no longer requires the global `admin` role. It now
  requires `admin` in the *instrument* workspace holding the raw file - the
  right scope, because a calibration is written onto the file and every sample
  item referencing it, in any workspace, sees the change, which is the same
  reason deleting and reprocessing that file are governed there. Fitting a
  calibration (`POST /api/calibration/mz_fit`) computes without writing anything
  and is scoped instead to `editor` in the workspace holding the sample, or
  `admin` in its instrument workspace - a caller who may write the calibration
  can preview it. The practical effect is that an analyst who needs to calibrate
  their own instrument's data no longer has to be promoted to a role that also
  carries user administration. Membership of the workspace holding the sample
  does not grant a calibration - the file is shared, so the instrument workspace
  governs it, and unlike deleting a file there is no fallback through the
  workspace an item happens to sit in. Because the instrument role can reach a
  batch or sample the caller could not have listed, the confirmation the route
  returns names it only when a guest-level read would have returned the name.
- Editing and deleting an ionization mode dropped from the global `admin` role
  to `editor`, matching what creating one already required, what the whole
  instrument-config surface requires, and what `docs/authorization.md` states
  for shared reference data. The edit and delete controls in the Ionization
  Modes pane follow, so the widened permission is actually reachable. Guests
  remain read-only. Note that such an edit is retroactive: it changes how
  samples already processed under the mode are calibrated and matched, and
  flags every affected batch - in every workspace, not only the editor's own -
  for recalibration or rematching. Because the mode is read instance-wide, the
  calibration and diagnostic collections it names must now be readable by the
  editor binding them, and a collection a mode uses can no longer be narrowed
  into a single workspace afterwards - either way round, one workspace's
  private collection would otherwise govern how every other workspace's
  samples are matched. Only a binding the edit actually *changes* is checked:
  the pane sends the mode's current collections back with every save, so a
  mode already pointing at a workspace-scoped collection stays editable by
  anyone who may edit modes, and can be moved off it again.
- Launching a peak assignment now answers with the outcome instead of an
  unconditional acknowledgement. `POST /api/peak-assignments/sample/{id}/assign`
  returns 202 carrying the id of the run it just created - so a caller can follow
  that one run instead of diffing run lists to guess which is its own - 409 with
  the id of the run already in flight for that sample, or 422 naming why the
  sample cannot usefully be assigned (a blank, or an unverified m/z
  calibration). Previously both refusals were decided *after* the response had
  been sent and reached only a socket notification, which reported them as a
  success. `POST /api/peak-assignments/batch/{id}/assign` answers with the
  eligibility partition it will execute: the samples it will assign and the ones
  it will skip with their reasons, so an all-skipped batch is distinguishable
  from a refusal. It deliberately reports no per-sample run ids, because a batch
  creates each run only as it reaches that sample. The app's launchers now report
  a refusal where it was asked for - the sample pane shows the reason inline, the
  batch launcher as a notification carrying the server's own wording - instead of
  a generic error toast over a dialog that would not close.
- Creating an account no longer asks the administrator to invent a temporary
  password. The server generates one and shows it once, the same way a password
  reset already worked. The new user had to replace it at first sign-in either
  way, so the password's only job was to survive being handed over once - and a
  generated one cannot be weak, nor a password the administrator uses somewhere
  else. The first owner still chooses their own, since nobody is handing that
  account over. Callers of the registration API that supply a password keep
  working unchanged.

- **Recalibrating a sample by hand now clears its acquisition-drift badge.**
  The amber "acquisition drift" badge is deliberately sticky: a recalibration
  runs on the axis the previous fit already corrected, so its own pre-fit error
  is near zero and clearing the marker on that basis would erase a real
  finding. But the badge quotes the pre-fit error of the calibration that
  raised it, and that fit is not always right - a mis-calibration inflates the
  number, and the file then carried a drift warning that described the bad fit
  rather than the instrument, with no way to retract it short of resetting the
  calibration entirely. Applying a calibration from the calibration dialog is
  now read as what it is (an operator stating that the previous one was wrong)
  and drops the carried marker, leaving the badge green. It leaves the badge
  green even when the bad fit had shifted the m/z axis, which is the usual
  shape of a mis-calibration: the recalibration's own pre-calibration error is
  then the displacement that fit left behind, so blaming the instrument for it
  would re-raise the badge on the very calibration meant to retract it. An
  instrument that really is drifting is still flagged whenever the fit runs on
  the axis the file was acquired with - a first calibration, or any
  calibration after the m/z calibration has been reset - and automatic
  pipeline recalibrations carry the marker forward exactly as before. Clearing
  is recorded on the calibration record (`drift_cleared_at`,
  `drift_cleared_by`), and it also retires the once-a-day suppression the
  stale warning had opened, so a genuine drift on that instrument is reported
  again instead of waiting out the window.

### Fixed

- **Copy and paste work on a deployment served over plain HTTP.** A page
  reached by a network name or address without HTTPS - `MASCOPE_TLS=off`, or a
  dev instance started with `--host` and opened from another machine - has no
  async Clipboard API. The copy buttons beside table values, the MFA secret, a
  generated password and an API token did nothing, with an error only in the
  browser console; copying or cutting datasets, batches and samples in the
  sample browser never offered a paste; and "copy link to this view" only
  warned that it could not copy. They now fall back to the browser's copy
  command, as the About tab already did. A copy button that cannot copy either
  way says so, and a one-time password is still discarded only once it was
  really copied; a share link that cannot be copied either way is shown in the
  notification for copying by hand; and a dataset, batch or sample copied or
  cut in a tab can be pasted in that tab even where the clipboard cannot be
  read back, while a cut stops being offered in the other tabs once it is
  pasted.
  Pasting spreadsheet cells into batch import and the target collection editor
  reads what was pasted from the paste itself, so it works there too, and no
  longer asks for clipboard permission in a browser that would; a paste that
  cannot be read says so instead of doing nothing.

- `POST /api/auth/logout` refuses an API token with 401, as the OpenAPI
  document says: it takes the session cookie alone. A request carrying only
  `Authorization: Bearer <token>` used to authenticate there - with no
  `X-Service-Name` check, although logout does not accept tokens - because
  logout chose its credentials without the backend selector every other
  authenticated route uses. It ended nothing, since a token has no session to
  clear, and nothing in Mascope logs out with a token; signing out of the web
  app works as before.

- The backend suite's Orbitrap calibration-fit test runs on every machine and
  in CI, and checks a result. It fitted whatever Orbitrap samples the
  machine's own runtime database held instead of using the suite's ephemeral
  database, so it failed with a schema error on any checkout newer than that
  database, passed without checking anything where the database held no
  Orbitrap samples, and CI skipped it. It now writes a synthetic Orbitrap file
  to a temporary filestore and seeds its calibration collection in the
  integration database: the fit has to recover the offset the calibrants were
  planted at, and leave out the one calibrant planted off it.

- A backend test selection that interleaves the unit and integration
  directories - `pytest tests/unit/a tests/integration/b tests/unit/c` - no
  longer runs the later tests' application code against the other category's
  database. Each category's conftest points the global session maker at its
  own test database from a session-scoped fixture, which pytest sets up only
  once, so after the integration tests had installed theirs the returning
  unit tests queried the integration database while their fixtures wrote to
  the unit one: the rematch summary's batch-name lookup test failed that way
  after the peak-assignment suites and passed alone. The reverse order broke
  the upload suite, whose agent-token tests could not mint a token for users
  that existed only in the integration database. The binding is now
  re-applied before every test. Running the whole tree was never affected,
  since it visits each category once.

- **Orbitrap peak detection no longer splits a peak in two when the lock mass
  engages part-way through a file.** The averaged centroids behind peak
  detection are built by pooling every scan's centroid labels and binning them
  within 1 ppm. What moves a label between scans is the scan's own
  frequency-to-m/z calibration, and when an instrument finds its lock mass only
  after the first scans, that calibration steps by a few ppm at once. At low
  m/z, where a peak is itself only a few ppm wide, the step is wider than the
  bin and than the half-width merge behind it, so every strong peak came out as
  two centroids about 2.5 ppm apart, each carrying the intensity and
  signal-to-noise of its share of the scans - seen on 20-second acquisitions
  from m/z 40 to 160 whose lock mass was found from the fourth of seven scans.
  The labels are now keyed by physical frequency before binning, each scan's
  re-expressed on one calibration through its conversion parameters the way the
  profile is already averaged, so a peak's centroids bin together whatever the
  calibration did between scans; the reported m/z is still the
  intensity-weighted mean of the labels. On such a file Thermo's own averaged
  spectrum is broadened by the step and reports a lower apex, whereas Mascope
  keeps the per-scan heights, so a file with the step and one without now
  report the same height for the same ion. Readers without conversion
  parameters bin as before. The same pooling also rejoins the halves of a
  dominant ion whose measured position jitters from scan to scan by about its
  own width while the calibration holds still - a base peak at a few million
  counts per scan alternating between two positions, half the scans each,
  which came out as two equal peaks 3 ppm apart. Two neighbouring centroids up
  to one and a half peak widths apart are merged when the scans hold one or
  the other but not both and alternate between them, each side holding a
  substantial share of the scans and the two together covering most of them,
  so a genuine pair of ions resolved within a scan stays two peaks, two ions
  that hand over in time stay two peaks, and noise labels or the wobbling
  fragments beside an intense peak are not joined; Thermo's own averaging
  reports such an ion as two peaks, so there the readers differ by design.
  Peak lists detected earlier keep their split peaks until peak detection is
  re-run for the sample.
- **A raw file with no MS1 scans now fails as data instead of as a fault.**
  Peak detection and the instrument-function fit both read MS1, so an
  acquisition of fragmentation scans alone has nothing for them to run on. Every
  property the extraction reads is answerable from the MS2 scans, though, so
  such a file survived extraction and died inside the fit on the reader's own
  `NoScansFoundError` - logged with a traceback at the level error monitoring
  subscribes to, and reported to the operator as
  `No scans found matching the specified filters: polarity='+', ms_type='Ms'`.
  It is now recognised up front and refused the way an empty acquisition is:
  the file still lands in `failed_files`, but with a message that says what is
  wrong with it and without minting a monitoring event. Importing such files as
  MS2-only samples is a separate question and unchanged - they are still
  refused. Relatedly, asking for a sample item in a polarity the file does not
  carry now returns the "No scans with 'negative' polarity were found" message
  it always intended to: the raw readers raise `NoScansFoundError` there, which
  was not caught, so the request came back a 500.

- **A manual MS2 acquisition no longer loses all of its MS2 scans.** A sample's
  time window was computed from the TIC, which reports MS1 scans only, so it
  ended at the last MS1 scan. Data-dependent acquisition hides that - its
  survey scans bracket the whole run - but a manual MS2 measurement records
  MS1 first and the fragmentation afterwards, so every MS2 scan fell after the
  window and the MS2 summary, centroid and timeseries endpoints reported an
  acquisition with no MS2 data in it at all. The window now spans every scan
  type, which is identical for interleaved files. Samples ingested before this
  keep the short window until repaired: `mascope prod db script run
  fix_acquisition_window` recomputes the ACQUISITION windows that stop before
  their file does, and leaves every deliberately sliced sample item alone
  (`DRY_RUN=1` to preview). This was not a reader-backend difference - the
  OpenTFRaw and Thermo RawFileReader paths were verified to behave
  identically.
- **Sample browser column reordering.** Dragging a column header could duplicate
  columns or empty the table: the custom-attribute columns all shared one field and
  the badge columns had none, so the table's key-based reorder mapped several
  columns onto one, and the browser's own handler counted one fixed column where
  there were three. Every column now carries a key of its own, the handler counts
  the fixed columns it has, and the table's private order is cleared after each
  drop, so the list in the table-controls cog is the one column order there is.
- **Isotopologue abundances on a peak served from the batch ledger** are fractions
  of the most abundant isotopologue, as an isotope table gives them, so nothing
  reads above 100 %; they arrived normalised to the pattern's sum, so the M0 read
  below it. The labels count from the monoisotopic peak, the way an isotope table
  does: a bromine-rich ion reads M0, M+2, M+4, M+6, with M0 the lightest peak of
  the cluster rather than the tallest.
- **The inspector no longer calls a measured pattern "not measured"** when none of
  its predicted isotopologues paired with the family's main peak. The measurement
  stands and the other members keep their numbers; a *main peak* line says which
  prediction came nearest, how far away it lies and whether it paired with a peak
  elsewhere. The old notice compared the wrong peak for bromine- and
  chlorine-rich ions, whose main peak by intensity is not the monoisotopic one, and
  so blamed a peak that had paired perfectly well.
- **Scroll-to-row in production builds.** The sample, ion and peak tables reached
  their virtual scroller through a handle that exists only in development builds,
  so a production build always took a cruder fallback that scrolls the row to the
  top and nudges it afterwards. They now ask the table itself, and scroll the least
  distance that brings the row into view, as the dev server always did.
- **Export file names.** A batch or sample whose name contains a path separator or
  another character no file system accepts (`/`, `\\`, `:`, `*`, `?`, `\"`, `<`, `>`,
  `|`) broke the temp file path of the batch ledger CSV, the peak CSVs and the
  spreadsheet export, and the download failed. Every export now names its file
  through one sanitizer.

- The peak inspector's **close alternatives** no longer include the assignment
  the peak was actually given. The list is meant to be the runners-up a peak
  could have gone to instead, so the committed formula appearing in it - with
  the same ion formula, the same mass error and the same plausibility as the
  card above it - read either as a duplicate assignment or as the engine
  competing a formula against itself. It reached the list two ways, and both are
  now closed at the point the list is built. In the targeted stage the winner
  was excluded by position alone, which is not the same as excluding its
  identity: one formula reaches a peak on more than one row whenever a compound
  is both a curated target and a known reference, or when two targets share a
  formula, so the losing twin became an alternative. In the untargeted stage the
  composition finder's shortlist of other candidates was frozen before the
  heuristic filter and the isotope-pattern ranking had chosen the winner, so it
  named that winner whenever the pattern promoted anything but the
  mass-closest composition - the usual case, not an edge case.

  An entry is now dropped when it reaches the winner's formula through the
  winner's ionization mechanism; the same formula seen through a different
  adduct is a real second sighting and still appears. Screening happens before
  the cap on how many alternatives are kept, so a duplicate can no longer take
  a slot from a genuine rival. The finder's shortlist also stops hiding the
  mass-closest composition, which is exactly the runner-up worth seeing when
  the isotope pattern demoted it. Runs already stored keep the duplicate until
  the sample is assigned again, so the inspector screens the list on display as
  well.

- A verification verdict now covers a compound's whole **isotopologue family**
  rather than one peak of it. An M+1 is not a second thing to judge - it is the
  same compound seen through one heavy atom - but a verdict was looked up by the
  peak it was recorded against, so confirming a compound left every isotopologue
  looking unjudged: focusing one opened an empty confirm / reject / unsure form
  beside its own confirmed parent, and an unfolded family in the assignment
  ledger showed a *Confirmed* badge on the M0 row with blank verdict cells on
  every child row beneath it - even under the ledger's *Confirmed* filter, which
  is what had put the family on screen. Confirming a compound now shows the
  verdict on every member of its family, and verifying while an isotopologue is
  focused records a single verdict against the compound rather than another one
  against that peak, so the confidence calibration is fed one label per family
  instead of several correlated ones. The inspector says which compound a
  verdict captured from an isotopologue applies to - except where there is no
  compound to point at: an isotopologue whose main peak was won by a different
  ion in that run has no family, stands for itself, and is judged on its own
  without any claim to a wider scope. A half-written verdict also survives a
  click inside the isotopologue table now, since moving between peaks of one
  compound no longer counts as starting a different judgment.
- Refitting an instrument's confidence calibration no longer counts a verdict
  somebody changed their mind about **twice**. Verification verdicts are stored
  append-only, and every reader was left to work out which row was the current
  one by taking the latest timestamp within an assignment's identity. The user
  interface did that; the recalibration fit did not, so it trained on the whole
  history - a confirm later switched to a reject contributed a positive *and* a
  negative label, at an identical score. That pair is noise to the curve being
  fitted, it drags the held-out quality metric toward chance, and it counts
  toward the minimum-label thresholds that are supposed to be the guardrail
  against fitting on too little.

  The current verdict is now marked rather than re-derived: recording one stamps
  the verdict it replaces in the same transaction, and a partial unique index
  keeps exactly one live verdict per assignment identity, so a second one cannot
  be written even by a double-fired submit. Replaced verdicts are kept, with the
  score snapshot they were judged against - a retracted judgment is still an
  honest observation about the model at that score, and it stays available for
  audit - they are simply no longer counted as current. A migration marks the
  history in databases that already hold verdicts; on any deployment it should
  mark nothing, since none has the workflow enabled yet.

- One compound can no longer end up drawn as **two batch-peak traces** because
  two samples were folded into the batch at the same time. A batch peak is a
  frozen m/z anchor: an arriving sample's peak joins the nearest existing anchor
  or mints a new one, and an anchor never moves again. Nothing kept two folds of
  the same batch apart, though, and two that each read the anchor set before
  either had finished both minted an anchor for a species they shared. Because
  anchors are permanent, the split never healed - the compound stayed split
  across two traces, each present in only some of the samples it was actually
  found in, both support fractions wrong, and re-folding only snapped each
  sample to whichever half was nearer. Folding now takes a lock on the batch for
  the span in which it reads and extends the anchors, so overlapping folds queue
  instead of interleaving; folds of different batches still run in parallel, and
  the fold's preparatory work, including the instrument-configuration lookup,
  happens before the lock is taken. All three paths that can overlap are
  covered: assigning a whole batch, publishing an imported run, and computing
  batch peaks for a batch after the fact. A sample that will not fold during
  that last one is now logged with its traceback rather than one line of
  exception text, since the count alone is all the caller ever sees.

- The peak inspector now names the peak it is showing when that peak has no
  formula. An unassigned peak read as the word *Unassigned* over an empty
  evidence grid - the same card for every unassigned peak in the sample, saying
  nothing about which one was selected. It carries the peak's m/z and intensity
  now, whether it came from an assignment run or from a sample with no run yet.

- An unassigned peak can no longer be *confirmed*. Every peak in a run gets a
  ledger row, so peaks nothing explained are real rows that simply carry no
  formula - and the inspector offered its confirm / reject / unsure form on them
  all the same. A verdict recorded there was a judgment about nothing, kept
  among the hand labels but carrying no evidence for anything to learn from. The
  form and the verdict badge now appear only where there is an assignment to
  judge, in the inspector and in the ledger's verdict column alike; the ledger's
  verdict filter no longer sorts a formula-less row under a verdict its own
  column does not show.

- Clearer wording on the grey *not calibrated* badge in the sample browser: it
  now reads "No calibration collection defined for the ionization mode, or no
  matching peaks found."

- The **"Supported by N adducts"** badge now appears on isotopologue rows too.
  When a compound is seen through several adducts, that co-occurrence is
  independent evidence for the formula, and the badge says so - but it was
  showing only on the main isotopologue. Selecting an M+1 or M+2 peak, or
  unfolding the isotopologues in the ledger, dropped the badge entirely, which read
  as *this peak has no corroboration* when what was true is that corroboration
  is not a property of a single isotopologue at all. The engine records it on
  the main isotopologue by design: a child is the same ion measured at
  another isotope, not a second sighting of the compound. The evidence belongs
  to the formula the whole family shares, so the isotopologues now show their
  family's count, and say on their face that it is borrowed - "via M0" in the
  inspector, a parenthesised count in the ledger. The tooltip is careful about
  one thing in particular: the confidence boost from that corroboration is in
  the main isotopologue's P(correct), *not* in the child's, which stays
  calibrated on its own evidence - so a child never claims the probability
  shown next to it already accounts for the other adducts. Rows whose family was
  never corroborated are unchanged, and a family corroborated by a single adduct
  still shows nothing. In the peak inspector the badge now also appears
  immediately, instead of a moment after the peak's full record arrives.

- Help cards no longer run off the edge of the screen. The popover asked
  Floating UI only to offset itself from the element it points at, with nothing
  to say what should happen when the result did not fit, and its body had a
  maximum width but no maximum height - so a long card opened near an edge was
  simply cut off, with no way to reach the rest of it. The two worst were the
  *Assignment Runs* card, by some way the longest of the help snippets and
  pinned below its selector, and the peak inspector's card, which points up out
  of a panel that already starts near the top of the window. A card that does
  not fit now moves: to the other side of what it points at, or, when its target
  is a whole pane and neither side has the room, beside it instead. It slides
  along that edge to stay clear of the frame, and if it still does not fit it is
  capped at the room actually available and scrolls inside itself. Its arrow
  and the invisible bridge that keeps it reachable for the *Learn more* link
  both follow the side the card ended up on rather than the side it asked for,
  so neither is left pointing at nothing after a flip.
- Unfolded isotopologue rows in the assignment ledger no longer scatter when you
  sort by a column. Each isotopologue stays directly under the parent whose formula
  names it, in every column and in both directions, because the ledger now
  orders its own rows: it sorts the parents and re-attaches each family
  underneath. Sorting by intensity was the worst of it - an isotopologue is a few
  percent of its main peak, so every child sank hundreds of rows below its
  parent and arrived as a bare indented arrow with nothing to say what it was an
  isotopologue of. A third click on a sorted header now clears the column and
  returns the ledger to its confidence order, which previously took a reload.

- Clicking the selected row in the assignment ledger deselects it again. The
  table said so all along, but the pane discarded the message, so the peak
  stayed focused with no row highlighted and the spectrum, inspector and
  timeseries stayed on it.

- The assignment ledger no longer offers two *Assign peaks* buttons at once. With
  no runs yet the toolbar collapsed to a lone copy of the button sitting just
  above the identical one in the empty state; the toolbar copy now appears only
  once there is a run to sit beside.
- Calibrating a sample against an **empty calibration collection** now reports
  a warning instead of quietly calibrating against the whole database. An
  ionization mode only had to *name* a collection for m/z fitting to proceed;
  with no compounds in it, the empty compound list was dropped from the isotope
  query as falsy, so the fit ran against every target isotope on the server -
  other collections and other workspaces included - and any of them that landed
  in the refine window could anchor a fit that was then applied to the sample.
  Fitting now stops before the query with "Calibration collection is empty",
  the same way it stops for a sample file with no peaks: nothing is written,
  the dialog shows the warning with *Save* disabled, and an automatic run
  records its usual failure marker. A collection whose compounds have no
  isotope for the mode's mechanisms at the instrument's resolution is reported
  the same way, where it previously returned a 500. The isotope query's
  compound filter now distinguishes "no compound filter" from "a filter no
  compound satisfies", so an empty compound list can no longer widen the query
  for any caller.
- The **Batch peaks** ledger no longer offers an action that cannot work, and
  no longer reports one as finished before it is. *Compute batch peaks* is now
  disabled with the reason in its tooltip when there is no batch in view, when
  the batch has no samples, or when you are not an editor of its workspace -
  the last of which used to be a button that looked ready and answered 403. It
  also stays in its loading state until the background task actually reports
  back, rather than stopping the moment the server acknowledged the request:
  the spinner used to stop while the work was still running, which invited a
  second click. A launch that is refused or fails puts the server's own reason
  in the pane and gives the button back. And a run that folds nothing - every
  sample in the batch still unassigned - is now announced as a warning saying
  so, instead of a green *Computed batch peaks from 0 assigned sample(s)* that
  reads as done. A run whose folds actually failed says that instead, rather
  than sending you off to assign a batch that already is; one that folded some
  and dropped others now says how many it dropped, which the old message hid
  along with the samples missing from the ledger.

- The **Batch peaks** ledger gains the tier strip the sample ledger has: one
  chip per confidence tier with its count, click to filter the table to it.
  The counts were already being computed and shown nowhere. The chips and the
  tier column's own filter menu are the same filter, so the two cannot
  disagree about what the table is showing.

- Sorting the **Batch peaks** table by tier now orders by confidence rather
  than alphabetically. A plain string sort puts *below_assignability* ahead of
  *candidate*, which is the opposite of what the column is for; it now
  reads assigned, candidate, below, unassigned, with equal tiers ordered by
  the fit percentage shown in the chip. The tier order, ranks and chip labels
  are defined once and shared with the sample ledger, so the two ledgers can
  no longer rank the same four tiers differently.
- The match browser's tables **fit their pane again**. Targets, Assignments and
  Batch peaks were all sized from the browser window, by a formula whose
  constants predated the Targets/Assignments switch bar that now sits above
  them - so every table ran roughly a bar's height too long, and the last row
  and the horizontal scrollbar were cut off. Nothing revealed the loss: the
  panel body has no scrollbar of its own, so the overflow was simply clipped.
  The tables now take their height from the pane itself, which also means the
  switch bar, the confidence-tier strip and an assignment-launch error each
  shorten the table by exactly their own height instead of by a guess, and
  resizing the splitter re-fits the table at any position. The Assignments
  ledger in particular had a fixed 60-pixel allowance that had to cover two of
  those and never covered the error banner at all.

- Several dev instances on one hostname no longer sign each other out. Cookies
  are not scoped by port, so every stack served from `localhost` - each
  worktree's `mascope dev run --instance`, and a local demo stack beside them -
  wrote and read one `mascope_auth` cookie, while each signs its sessions with
  its own secret. Logging into one therefore invalidated the session in the
  others: the app reported a successful login and the next request answered
  401. In dev the session cookie and the half-finished-login cookie now carry
  the runtime env in their names (`mascope_auth_wt-my-feature`), so each
  instance keeps its own session. Production is unchanged - the name stays
  exactly `mascope_auth`, so upgrading signs nobody out - and a dev browser
  holding the old cookie just logs in once more. The resolved name is logged at
  startup, and `MASCOPE_COOKIE_SCOPED` forces the suffix on or off for a host
  whose recorded runtime mode does not match how it is actually being used.
  Because a scoped cookie is one per env rather than one per host, and nothing
  removes a dead env's, the dev cookie now expires after a day rather than the
  week a production session keeps.

- The peak inspector's *abu.* column now shows the correct theoretical
  relative abundance for untargeted isotopologues. The column recovers
  the prediction from the stored abundance error, which untargeted assignment
  saved without its sign - so an isotopologue observed *below* its prediction was
  rendered as if it had been observed above it (a peak predicted at 10% of M0
  but observed at 5% displayed as 3.3% instead of 10%). Untargeted assignments
  now store the same signed error as targeted ones (positive = observed above
  prediction), which also puts the theoretical envelope markers in the
  spectrum chart at the right height. Stored assignments are corrected the
  next time peak assignment runs; scores and tiers are unaffected, since
  everything that scores the error already used its magnitude.

- Untargeted peak assignments now record which side of its prediction a peak
  was measured on. Their m/z error was stored as a distance rather than a
  signed error, so the peak inspector showed every untargeted assignment as if
  its peak were heavy, and the spectrum chart - which recovers the theoretical
  m/z from the stored error - drew the theoretical marker mirrored onto the
  wrong side of the measured peak. The untargeted composition and isotope m/z
  errors are now signed the way the targeted stage's already were (positive =
  measured above prediction) and are taken relative to the prediction, which
  makes that recovery exact. Candidate ranking, deduplication and scoring all
  work on the magnitude, so which composition wins a peak, and its score, are
  unchanged. Stored assignments are corrected the next time peak assignment
  runs.

- Two backend test suites can now run at once on one machine without
  sabotaging each other. The ephemeral test databases were named
  `mascope_test_<category>` with nothing identifying the checkout, and each
  suite starts by dropping the database it is about to create - so a second
  run deleted the first one's schema mid-test, and the failures that surfaced
  were unrelated-looking asyncpg errors rather than anything pointing at the
  cause. The names now carry an env segment: a readable label - `MASCOPE_ENV`
  if exported, else the checkout's own directory name - plus a digest of the
  checkout's absolute path, which is what actually isolates, since neither the
  label nor an exported variable identifies a checkout on its own. This matches
  how `mascope dev run --instance` already namespaces databases, filestores and
  ports. `MASCOPE_TEST_ENV` overrides the segment outright for two runs that
  should share one namespace, or two in the same checkout that should not.
  Session teardown drops only the databases that run created. Two upload tests
  planted fixed-name scratch files in the tus spool, which lives under the
  shared `MASCOPE_PATH` rather than the checkout, and so deleted each other's
  fixtures across concurrent runs; they now name those files per run.

- A raw file whose own m/z spacing is coarser than the peak fitter's window no
  longer fails to process. The instrument-function fit derives a minimum peak
  separation in samples from `dmz / median(diff(mz))`; on a coarse spectrum
  that ratio falls below 1, `int()` floors it to 0, and `find_peaks` rejects
  it, so an otherwise perfectly readable file was quarantined. The separation
  is now clamped to at least one sample, and peaks whose window holds too few
  samples to constrain a fit are dismissed the way the other quality filters
  dismiss theirs - if that leaves too few peaks, the file is treated as a blank
  measurement, which is a defined outcome rather than a hard failure.

- Refreshing matches now repairs samples whose peak data was built by an older
  version of Mascope, instead of failing on them every time. A file's peak
  data is stored against the scans of the acquisition, and which scans a file
  yields is decided each time it is read - so a file recorded before Mascope
  began discarding an abnormal first scan holds one scan more than it now
  reads back, and every sample like that failed to recompute. Such a file's
  stored peak totals were measured over the discarded scan too, so the only
  thing that puts it right is re-running peak detection: a refresh that meets
  one now asks for that itself, once per file however many of its samples are
  affected, and those samples rematch on their own when it finishes. The
  refresh says which files it queued, and reports the samples as failed for
  that run rather than pretending otherwise.

- Exporting a sample item's peak data now says what is wrong with those same
  samples instead of failing obscurely. Every column of the export comes from
  the stored peak data except the total ion current, which is read from the
  sample file, so on such a sample the two disagreed and the export stopped
  with "All arrays must be of the same length" without producing a file. It
  now names the outdated peak data and says that re-running peak detection
  rebuilds it. The export is refused rather than filled in, because the stored
  totals every intensity in it is derived from were measured over the
  discarded scan as well.

- A batch refresh that failed is no longer announced as a success. Refreshing
  a batch isolates a failing sample so one bad file cannot stop the rest, and
  the outcome it reported was ignored when the notification was raised - so a
  refresh whose own message read "rematch failed" arrived as a green success.
  Such a run is now shown as a warning or an error, and it names the reasons
  behind the failures instead of only counting them.

- A tab that loses its connection now says so once, instead of once per
  retry. Socket.IO retries a lost connection indefinitely, and each attempt
  filed its own "Trying to reconnect..." notification - roughly one every
  five seconds, which filled the log's 250-entry limit in about twenty
  minutes and pushed out every real notification. The retries are still
  visible in the browser console.

- Batch sorting in the sample browser now sticks. The sort order was saved
  only while it differed from the default, and switching back to the default
  left the previously saved order in place - so the next visit restored the
  order you had just changed away from. It looked as though sorting only
  persisted after typing something into the batch search box, because a
  search term was what kept the saved state from matching the default.
- Duplicate dataset names are now refused by the database, not only by the
  application, so two requests racing each other can no longer both slip a name
  through. **Upgrading:** the migration that adds the constraint renames any
  duplicates a deployment already holds - within a workspace, the oldest keeps
  its name and the others gain a numbered suffix, and every rename is printed
  during the upgrade. Names are compared ignoring case and surrounding spaces,
  so `Winter run`, `winter run` and `Winter run ` count as one name; datasets
  in different workspaces are unaffected, as are the automatically created
  acquisition datasets. The rename cannot be undone by downgrading, which only
  removes the constraint.

- Two datasets in the same workspace can no longer be given the same name.
  Creating, renaming or moving a dataset into a name the workspace already
  uses is refused with a message saying so, rather than producing a list with
  indistinguishable entries. Names are compared ignoring case and surrounding
  spaces. The edit dialog also used to close as though a rename had succeeded
  when the server had refused it; it now stays open so the name can be
  corrected.
- Registering an account no longer adds it to every instrument workspace on
  the deployment. Guests and editors were enrolled in all of them at their
  matching role, so a guest created today could reach every instrument while
  a guest created before those workspaces existed could reach none. Only
  admins and owners are enrolled now, which is the rule creating an
  instrument workspace already followed and the one the authorization
  documentation already described. Guests and editors are invited to the
  instruments they work on, as they were always meant to be. **Existing
  memberships are left alone**, so anyone already enrolled keeps their
  access; the change only affects accounts registered from now on.

- The workspace members dialog now keeps up with memberships it did not make
  itself. It loaded the roster when it opened and then kept showing that, so
  a member added or re-roled elsewhere - by another administrator, or by
  registering an account, which enrols the new account in the system
  workspaces its role qualifies it for - only turned up once the dialog was
  reopened. It now reloads when the member controller announces a change to
  the workspace it is showing, and ignores announcements about any other
  workspace. Registration went around that controller with a direct database
  write, so it announced nothing and validated nothing; it now adds each
  membership the way the members endpoint does, which checks that the
  workspace and the account exist, treats a membership that is already there
  as done rather than failing on the unique index the direct insert would
  have hit, and puts the granted role through the same role-ceiling check.
- Resumable uploads are refused when the disk is nearly full. The per-upload
  size cap bounds one transfer but not several at once, so enough legitimate
  uploads could still fill the disk. A new upload that would leave less than
  `tus_min_free_disk_gb` free (10 GB by default, `0` disables it) is now
  refused before any bytes move, and clients retry it, so a squeeze that
  clears on its own costs only a delay. Upload fragments abandoned by clients
  are also cleared after 24 hours without progress; previously they survived
  until the next restart.
- A sample whose spectrum will not m/z calibrate now reports once, at the
  end, instead of filing up to fourteen identical warnings. Every level of
  the retry reported the same failure separately, which flooded the
  notification log and the sidebar badge without any of the copies saying
  how many attempts had been spent or what had been skipped as a result.
  The single report names the sample, the attempts, the tolerance it gave up
  at, the reason, and that matching and peak assignment were skipped for it.
  A failure that previously produced no toast at all now produces one per
  affected sample, because the pipeline's own notification still reports
  success for a file whose samples all failed to calibrate.

- Calibrating a set of samples now says which ones failed. The warning at the
  end of the run only counted them - "Failed to calibrate 3 sample(s)." - and
  left the names in a payload nothing reads, so it told the user how many
  samples to go looking for but not which. It now names each failed sample
  with its reason, and once there are more than ten it names the first ten and
  reports the rest as a count.

- Rematching a set of batches now says which ones it could not rematch, and
  why. The summary counted them - "2 failed" - discarded each batch's reason
  where it was caught, and left the ids in a payload nothing renders, so a
  user was told how much had gone wrong and nothing about what to go and look
  at. Each failed batch is now named with its reason, batches skipped because
  they were already being processed are named together with the one remedy
  that applies to them, and a long selection is cut off after ten names so one
  notification stays one notification. The names travel with the error raised
  when nothing rematched at all, not only with the partial-success warning.

- A notification that names things one per line now reads as lines in the
  notification log. The log rendered the whole message as a single paragraph,
  so the summaries above - and the one a file re-processing run writes - came
  out as a run-on with nothing separating one entry from the next, the reasons
  carrying no trailing punctuation to stand in for the break. Toasts already
  showed these correctly.
- `mascope env sync` now leaves files the application can actually use.
  Ownership is not carried across the transfer, so files land owned by
  whoever runs the receiving end; when that differs from the uid the stack
  runs as, Mascope could not read or write what had just been synced. The
  sync now detects the mismatch and prints the exact `chown` to fix it, and
  `--chown` attempts it directly where passwordless sudo is available.
  File permissions are also set explicitly rather than following the
  receiving account's umask - note that this applies to a re-sync as well, so
  permissions tightened by hand on an existing target are reset.
- A TOF file whose spectrum holds no detectable peaks is now ingested as a
  blank measurement instead of failing. Deciding whether a measurement is
  blank compares its largest peak against the spread of the others, and a
  spectrum with no peaks left nothing to compare: the comparison raised, so
  the file was reported as a fault in Mascope and never got its peak
  timeseries, while larger files from the same instrument went through
  normally. A spectrum with no peaks is what a blank measurement is, and it
  is now classified as one. The same comparison was written a second time
  where instrument functions are fitted, and failed there on exactly these
  spectra; both readings now come from one shared measurement, and asking
  for a fit on such a file reports too few quality peaks rather than a
  numerical error.
- Processing a single raw file by hand no longer depends on its filename
  carrying a recognized ionization mode token. "Process selected" asked the
  server to resolve the mode from the filename, and a filename with no
  configured token in it - a file named by an instrument nobody has set tokens
  up for, an unusual acquisition, a renamed file - answered with an error
  toast and left the Ionization Mode dropdown empty, with no way to fill it
  and Save still enabled: the sample was created with no mode at all and
  matched against nothing. The dropdown now always lists every mode configured
  for the sample's polarity and preselects the one whose token the filename
  carries, so recognized filenames behave exactly as before and unrecognized
  ones are a choice the user makes rather than a dead end. Save is blocked
  until a mode is on the field, and the field says why it is empty - no
  polarity picked yet, no mode configured for that polarity, or no token in
  the filename.
  Two narrower cases are fixed with it: a file holding both polarities used to
  preselect whichever matching mode came back first, which for half of them
  was the mode of the polarity the user had not chosen, and it now resolves
  against the chosen polarity and re-resolves when that choice changes; and
  two overlapping tokens matching one filename used to refuse the file
  outright, and now leave the choice to the user, saying which case it is
  rather than blaming the filename for carrying no token.
- `mascope test run` now runs the suite it is standing in, and reports whether
  it passed. It ran pytest from `MASCOPE_PATH` - the shared runtime home,
  which usually points at a different checkout - so from a git worktree it
  collected the *other* tree's tests while importing this one's packages, and
  aborted on an import mismatch. It also asked for doctests across the
  libraries' test directories, where the per-library `conftest.py` files
  collide under pytest's default import mode; that had been failing the whole
  library run for as long as it had been there. Doctests are now a separate
  pass naming the modules that carry one, so nothing collides and the pass no
  longer imports modules that need the runtime secrets to load. And a failing
  suite now fails the command - backend, libraries or frontend - which
  previously reported success whatever pytest answered.
- The SDK's `matching.match_compound()` works again. The endpoint behind it
  builds a throwaway target compound to match against and rolls everything
  back afterwards, but the throwaway compound row itself was never written,
  so the flush of its ions violated the foreign key on
  `target_ion.target_compound_id` - every call has returned HTTP 500 for as
  long as the endpoint has existed, in every release ever cut. The app was
  unaffected (it uses the ion and multi-compound variants), which is why the
  break went unnoticed; the SDK's live contract tests now cover this surface,
  so it cannot break silently again.

- A service token validated once is now reused for a few seconds, so a
  resumable upload's chunks no longer re-check it once per chunk. This is the
  remaining half of the bulk-upload stall; the other half - the check holding
  one database connection instead of three - shipped in 1.7.3. Reusing a
  validation means revoking a credential (unpairing a machine, clearing an
  account's tokens) takes effect within those few seconds rather than
  instantly, and a role change that a service connection reads inside that
  window is kept for the life of that connection rather than the few seconds.
  Deliberately not on the release line: 1.7.3 took the connection fix without
  it, because the entry that earns the reuse there defers no revocation and
  does not exist on that line.

- Pressing Escape no longer throws away two-factor recovery codes. The last
  step of setup deliberately offers no close button, because the codes are
  shown once and two-factor is already switched on by the time they appear -
  but Escape closed the dialog anyway and cleared them. It is now ignored
  until the codes have been acknowledged. An account whose two-factor is
  required by server policy could not turn the factor off to enrol again, so
  the only way back was an administrator reset.

- `mascope logs query` now searches the whole retention window. Rotated days
  are kept as zip archives, which the query silently ignored - however wide
  the requested time range, only the days not yet compressed were read, in
  practice the current day. Archives are now unpacked and included, an
  unreadable archive is skipped with a warning instead of failing the query,
  and a half-written log line no longer aborts the read. Time intervals are
  validated too: `--interval 60d` used to be cast to 60 *seconds*, quietly
  collapsing the window - shorthand like `60d` or `12h` now means what it
  says, spelled-out forms like `60 days` keep working, and anything else is
  rejected with a clear error rather than narrowing the query. The same
  validation guards `mascope logs gc --retain`, which now also collects the
  archives - it swept only the uncompressed files, so it reported a retention
  window it was not enforcing over most of the directory.

- `mascope prod db script list` and `run` now work on a server where only the
  operator CLI is installed (`uv tool install mascope-cli`, the documented
  no-source-checkout path). The runner looked for the maintenance scripts in
  the host's own Python, which only a monorepo install has, so on every other
  server the documented recipes - `require_password_change`,
  `prune_peak_assignment_runs` and the rest - crashed with
  `ModuleNotFoundError`, and the nightly assignment-run retention timer, which
  runs the same command, failed on every firing. The scripts are now
  discovered inside the backend container, where they run anyway, so the list
  always matches the deployed release; the host's copy is consulted only when
  the container cannot be asked. A stopped stack is reported as such, before
  any pre-script backup is taken.

- The file converter keeps converting uploads after a processor thread dies.
  The thread's own recovery handler could raise and take the thread down for
  good, and nothing above it noticed: its queue filled with files nobody would
  convert, and the service went on accepting uploads it would never process
  until someone restarted it. Recovery is now best-effort, and the service
  watches its worker threads - a dead one is reported and replaced, and the
  file it was converting is handed back to the queue, since the folder watcher
  only offers a file once. A slot that keeps dying is retired, but it keeps
  saying so rather than going quiet. The watchers are watched too: they feed
  every upload, so losing one is the same silent stall from the other end,
  and it is reported rather than replaced because a fresh watcher would
  re-offer files that are already being converted. (#1350)

- A day's acquisitions no longer split across duplicate batches. Files
  converted in one sweep share a day and an ionization mode, so they belong in
  one daily batch - but each upload is handled independently, and several
  arriving together could each find no batch yet and each create one. The
  day's samples were then divided between the copies, each carrying its own
  calibration and matching, and the batch list showed the same day twice.
  The daily batch is now unique in the database, so whichever upload gets
  there first creates it and the rest join it, however many arrive at once and
  whichever server process handles them. Existing duplicates are merged on
  upgrade: the oldest batch of each day keeps its samples and receives the
  others', and it is marked for re-matching so its results cover the whole day
  again.
- A file acquired just after midnight on New Year no longer lands in the
  previous year's acquisition dataset under a batch named for the new year.
  The dataset was picked by UTC year while the batch was named for the
  instrument's local date, so on an instrument ahead of UTC one local day
  owned batches in two different years. Both now follow the instrument's own
  clock.
- Two ionization modes that share a display name no longer share a daily
  batch. Only a mode's token has to be unique, so identically named positive
  and negative variants produced one batch name for both, and the second
  polarity's samples were filed under the first one's batch - inheriting its
  polarity and its calibration and diagnostic collections. Each polarity now
  gets its own batch.

- A browser pane whose data fails to load now says so and offers **Try again**,
  instead of going blank or spinning. The shared data-store loader records the
  failure rather than swallowing it, and the sample, batch, dataset, peak, match
  and assignment panes render it in place of their list. The rows and the
  selection are kept across the failure, so a transient 500 no longer costs the
  user their place in the sample they were reading; the pane shows the error
  rather than the stale list, so nothing out of date is presented as current.
  Overlapping loads - a dependency change, a socket reload and the retry button
  can all be in flight at once - now settle by which was started last rather
  than which finished first, so a slow failure can no longer raise an error
  banner over data that has already loaded.

- A file the server rejects outright is no longer retried ten times over five
  minutes before being set aside. Anything the server understood and refused -
  most often a name that does not identify an instrument, but also an upload
  over the size cap - now fails on the first attempt, and the agent explains
  the cause and the fix instead of repeating a request that cannot succeed:
  Mascope reads the instrument from the start of the file name up to the first
  underscore, so either the acquisition software names files that way or
  `filename_prefix` in the agent configuration adds it. Rate limits, request
  timeouts and server errors are still retried, since those do clear. The
  agent also now says where it put a file it gave up on, and how to make it
  try again.

- A refused agent credential now says so, instead of telling an unattended
  machine to sign in. When a deployment accepts only paired machines, or a
  device token expired while the agent was offline, the refusal names
  re-pairing as the fix and the agent reports it; previously every such 401
  was rewritten to "Please sign in to the Mascope", which no agent can act
  on and which pointed operators at the wrong thing entirely. Ordinary
  sign-in failures are unchanged.
- Revoking a paired machine now reports that machine the same way the device
  list does. The revoke response named no sponsor at all, so a client
  refreshing its row from that payload blanked the sponsor out.
- The settings pane no longer offers a **File Agent** token to generate by
  hand. The agent takes a paired credential and cannot accept a pasted one,
  so that token had no use; machines are connected under **Paired machines**.
  The TOF and CSV export agents keep theirs, which is still how they are
  issued a credential.

- The File Agent no longer falls back to the legacy single-request upload
  endpoint, and no longer reports a rejected credential as an out-of-date
  server. Every supported server accepts resumable agent uploads, so a
  refusal when an upload is created means the credential was refused - a
  revoked machine, a token that expired while the agent was offline, or a
  deployment that accepts only paired machines - and the agent now says so
  and stops, instead of concluding the server was too old and quietly
  moving that process to the single-request endpoint for the rest of its
  life, where uploads are capped at 100 MB and no longer resume after a
  network drop. Servers keep accepting single-request uploads, so agents
  that have not been re-paired yet continue to work unchanged.

- Restarting the server no longer abandons the files it was processing. A
  container stop gave the worker Docker's default ten seconds before killing
  it outright, which is not enough for automatic processing of a freshly
  uploaded file - and a killed worker writes nothing, so the file was left
  with its sample committed, no matched peaks, and no record anywhere of why.
  The stop now allows ninety seconds, and shutdown spends up to sixty of them
  waiting for the pipelines still running. Anything that overruns is stopped
  deliberately rather than abandoned, so it still names the file it was
  working on; a pipeline merely waiting out a retry delay gives up as soon as
  the shutdown begins instead of holding the whole budget doing nothing.
- Re-processing a batch of sample files no longer risks leaving files with no
  samples at all. Every targeted file's samples were deleted up front, before
  the loop that rebuilds them, so a re-processing run that was interrupted -
  by a restart, or by an unhandled failure - left every file it had not
  reached yet empty, which is worse than the state re-processing is meant to
  repair. Each file is now reset, cleared and rebuilt in one step, so an
  interrupted run leaves the files it never reached untouched.
- Re-triggering processing on a file no longer duplicates its samples. A file
  whose earlier processing was cut short keeps the samples that run had
  already created, and processing it again added a second set rather than
  replacing them - so the file ended up with a duplicate sample per
  ionization mode. Existing automatic samples are now cleared before every
  processing attempt, the first included.
- Interrupted processing no longer floods error monitoring. Each affected file
  reported itself as a separate error, and monitoring groups events by
  message, so a restart during a bulk upload could mint an issue per file. A
  shutdown now reports one error naming how many pipelines it stopped, with
  the individual files listed in the server log.
- A raw file that recorded too few scans to measure no longer fails
  ingestion as an unexpected error. An aborted acquisition, or one that wrote
  a file before its first scan, has nothing to convert, so the file still
  fails and moves to `failed_files` - but the Orbitrap path surfaced the
  reader's scan-selection error and the TOF path an index error off an empty
  array, both reaching error monitoring with a traceback as though Mascope had
  broken. Both now report an empty acquisition, which the converter treats
  like a duplicate upload: the user gets a plain explanation in place of the
  raw `IndexError` or `NoScansFoundError` text, and the failure is logged
  below the level error monitoring subscribes to. Seen across several customer
  deployments since 1.7.0.
- A TOF acquisition that was aborted mid-run now ingests with the length it
  actually has. `TimingData/BufTimes` is pre-allocated, so an aborted run ends
  in unwritten rows; the sample length was measured from the last row alone,
  which is what raised the index error above when that row held nothing. It is
  now measured from every scan recorded before the abort, and each of the h5
  readers trims the unwritten tail the same way, so they agree on which scans
  the file holds.
- A TOF file that recorded no usable time axis is refused instead of being
  ingested with a NaN interval and length. Exactly one scan gives no
  inter-scan spacing to average, and an unwritten slot between two recorded
  scans leaves a hole in the axis; either way the resulting NaN was stored and
  only surfaced later, when serializing the sample to JSON failed.
- A successful `mascope prod update` - unattended or `--version` - now also
  moves the deployment checkout to the release it deployed. The checkout is
  what a boot redeploys, so an unattended update used to leave the server one
  reboot away from silently downgrading to the previous release (and
  `mascope prod doctor` reporting DRIFT) until the next timer window. The
  move never discards local changes: when the checkout cannot be moved, the
  update still succeeds with a warning naming the manual
  `git checkout <tag>` step.
- `mascope dev run --instance` now applies the migrations of the checkout it
  runs from. The Alembic directory was derived from `MASCOPE_PATH`, the shared
  runtime home, which normally points at the main checkout - so an instance
  launched from a git worktree migrated its database to the main checkout's
  head, silently skipping the branch's own revisions. Nothing warned: the
  pending-migration check compared the wrong head, reported "up to date", and
  the stack started without the new schema, failing later at runtime on the
  first use of the missing columns. Any branch adding a migration needed a
  manual `alembic upgrade` plus `--skip-migrations` to be exercised at all,
  which defeated the purpose of per-worktree instances for exactly the changes
  most worth testing live.
- The migration test suite hit the same conflation: it built its Alembic path
  from `MASCOPE_PATH`, so running a worktree's tests tested the *main*
  checkout's migrations against the worktree's models and produced a
  convincing but bogus model-drift failure. It now resolves the path from its
  own location. `mascope prod manifest`, which records "the Alembic head baked
  into the current source tree", was reading it from the same wrong place.
- `MASCOPE_PATH` keeps its documented job throughout - database volumes,
  secrets, `.runtime` - and is no longer treated as a source location by any
  of these paths. It is still the fallback for an operator install, where the
  deploy directory legitimately is both.
- An upload token that expires mid-transfer is answered with a clean 401
  instead of being recorded as an unhandled server fault. The tus upload
  routes are generated by tuspyserver, so they cannot carry the `@api_route`
  decorator that normally turns an `ApiException` into a response; nothing
  converted it, and Starlette re-raises after the catch-all handler replies,
  so error monitoring captured a routine re-authentication as a crash. The
  application now handles `ApiException` directly, which also covers any
  future route Mascope does not own.
- Acquisition-drift warnings are reported at most once a day per instrument.
  Drift is a standing condition until someone retunes the instrument, not an
  event per file, so a busy instrument repeated the same warning on every
  acquisition - one production Orbitrap logged it 172 times in 19 hours,
  burying unrelated errors. The per-file magnitude still follows in an INFO
  log line and in the persisted calibration record. The window is
  per-process, so a backend running several workers can still emit one
  warning per worker per day.
- Running a database maintenance script unattended no longer reports its
  skipped pre-script backup as a warning. `--skip-backup` is a real warning
  for an operator at a terminal, where it prints beside a confirmation
  prompt they can still abort at; under `--yes` there is nobody to react and
  the flag is a settled configuration choice. The nightly assignment-prune
  timer passes both by design, so every server in a fleet was minting an
  error-monitoring event a night that no one could act on.

## [1.7.3] - 2026.09.01

Hotfix cut from `master`, so its two fixes are listed here rather than
under Unreleased. The connection half of the bulk-upload stall shipped with
them; the validation reuse above it did not.

### Fixed

- A bulk upload run no longer stops a worker answering. Every request from
  an agent, the file converter or the SDK is checked against its access
  token, and that check was opening four database connections and holding
  three - so enough uploads at once used up the connections the rest of the
  server needed, and unrelated requests waited on a pool with nothing left
  to give until they timed out. On one production server that meant a worker
  serving nothing for a minute. The check now holds one connection and reads
  the token row once. This makes the exhaustion far less likely rather than
  impossible; a heavy enough run can still reach the limit.

- **An uploaded file is now announced to the file converter before it is
  published**, closing a race that quarantined finished uploads. Both upload
  paths staged the bytes under a name the converter's watcher cannot match,
  renamed them into place, and only then emitted the socket event carrying the
  uploader's identity. The watcher queues a file once its size is stable across
  two ~1 s polls, and that event is not local - it crosses Redis pub/sub to
  whichever worker holds the converter's socket - so under load it could arrive
  after the converter had already picked the file up. The converter then found
  no context for it, raised, and moved it into `filestreams/failed_files`,
  which nothing retries: the watcher globs `filestreams/*.raw` without
  recursing, so a file that lost the race was ingested by nothing and reported
  to no one. The identity is now registered before any of the bytes are
  written, so the context is always in place before the file can be seen -
  ahead of the staging write rather than between it and the rename, because
  awaiting there would mean awaiting while the staged file is the only copy of
  the upload, where a dropped connection takes it with it.

  This fixes the ordering, not the delivery. The event emitter is
  fire-and-forget - it logs a handler's failure and returns, and it reaches
  nobody when no converter is connected - so a converter that drops between the
  availability check and the emit still leaves a published file with no context
  behind it, and `failed_files` still has nothing retrying it. Closing that
  needs the context to outlive the emit, in Redis rather than in the
  converter's process memory, or the converter to ask for a context it does not
  recognise.

- **Two uploads of the same filename no longer corrupt each other.** The
  staging name was a single `<final>.part` per destination, so a client
  restarting an interrupted transfer could have two uploads writing the same
  path: one overwrote the other's staged bytes, the first rename consumed them,
  and the loser's rename failed with `FileNotFoundError` on a path that had
  already been moved away. Staging names now carry a unique per-upload suffix.

## [1.7.2] - 2026.08.19

### Added

- Publishing a GitHub Release now verifies the Zenodo archive: a
  `verify-zenodo` job in the release workflow polls the Zenodo API and fails
  the run if the new version has not appeared under the concept record within
  20 minutes. The GitHub-Zenodo sync fails silently when its credentials
  lapse - v1.6.2 through v1.7.1 went unarchived for up to a week before
  anyone noticed - so a broken sync now turns the release run red, with
  recovery steps documented in the developer guide's release section.

### Fixed

- Acquisition-drift warnings no longer flood error monitoring with an issue
  per ppm value. The warning message embedded the observed drift rounded to
  whole ppm, and monitoring groups events by message - so ongoing drift,
  whose magnitude wanders file-to-file, split one episode into dozens of
  single-event issues that buried real errors (a production deployment's
  TOF instruments minted over fifty issues within a day of updating to
  1.7.0). The message now names the instrument and the threshold but not
  the magnitude, grouping an episode into one issue per instrument; the
  exact per-file magnitude still follows in an INFO log line, in the
  persisted calibration record, and in the sample browser's badge tooltip.
- TOF instruments get their own acquisition-drift threshold, 50 ppm, in
  place of the global 10 ppm. A TOF mass axis legitimately wanders tens of
  ppm between retunings, so the Orbitrap-grade threshold kept every file of
  a normally-behaving TOF warning permanently. A sample flagged under the
  old threshold sheds its drift badge on its next recalibration when its
  recorded magnitude is within its class threshold.

## [1.7.1] - 2026.08.18

### Changed

- The demo dataset is now bundle **v1.2.1**
  ([10.5281/zenodo.21994087](https://doi.org/10.5281/zenodo.21994087)),
  regenerated so its manifest pins the `opentfraw` 1.4.0 raw reader this
  release moves to. The reproducibility test asserts the running reader matches
  the version that produced the goldens, so the bundle has to be recut whenever
  the reader is bumped. Nothing about the measurement changed: the raw files are
  byte-identical to v1.2.0 and so are the goldens, because 1.4.0's additions
  (per-scan DIA/wideband flags, `sample_info` headings, an acquisition-end
  timestamp) touch no decoded spectrum. Verified before the bump: reading all
  161 raw files under 1.3.7 and 1.4.0 gives identical scans, centroid labels,
  profiles and trailer parameters, and a full pipeline rebuild reproduces all
  42,510 golden peaks with zero deviation in m/z, intensity and match score.
  Pinned runs against older bundles keep working - v1.0.0 through v1.2.0 stay
  registered.

### Fixed

- Signing in outside the browser (SDK scripts, automation) now issues the
  file-converter access token exactly like a browser sign-in does. The token
  is resolved server-side for every upload, but it was only minted when the
  sign-in carried a web-app socket id - so an editor account provisioned and
  agent-paired entirely through the API had every File Agent upload refused
  with a misleading "check your API token" error until its first browser
  sign-in.
- `tooling/smoke-test.sh` can now verify a production deployment serving the
  self-signed `mascope cert gen` certificate: set `SMOKE_INSECURE=1` to skip
  TLS verification. Its plain curls previously failed on the certificate
  before reaching any check.
- A demo bundle can no longer be published with goldens that cover only part of
  its raw files. `mascope demo --rebuild` could quietly ingest fewer files than
  the bundle contains and still finish with every sample batch `ready`, and
  `mascope demo snapshot --update` would then capture goldens from that partial
  run - which is how bundle v1.0.0 shipped with 152 of its 161 files. The
  goldens export now compares the demo database against the manifest's raw set
  and refuses to write `expected/` when they disagree, naming the files that
  are missing and distinguishing "never ingested" from "ingested but matched
  nothing". The comparison keys on the compact acquisition stamp, the one
  component shared by the published filename and the filename the converter
  reconstructs from the file's own metadata. The ingestion half of the check
  runs even when a run matched nothing, since the snapshot is captured from
  that same database either way.
- The rebuild uploader no longer races the file-converter's startup. Uploads
  began as soon as the backend answered HTTP, but the upload endpoint hands each
  file's processing context to the converter over a socket, and a converter that
  has not connected yet never receives it - so the first files uploaded failed
  deep in processing with "not registered in file converter service" and were
  quarantined, with nothing surfacing the shortfall. The uploader now holds the
  first upload until a converter has connected (distinguishing a fresh connect
  from a presence record left behind by a killed run or another worktree), and
  then keeps sweeping the converter's quarantine folder for the rest of the run,
  re-uploading its own files and reporting by name any that never made it. An
  upload that fails outright is retried rather than dropped, quarantined copies
  left by an earlier rebuild are cleared before the run starts instead of being
  re-fed as duplicates, and the closing report covers every stage a file can
  fall out at, not just the quarantine folder.
- The reproducibility test now fails on quarantined files as soon as the
  pipeline stops moving, naming them and the usual cause, instead of waiting out
  its stall window to report only that the pipeline stalled.

- The "Learn more" links in help-mode popovers are now reachable. Help cards
  are matched to the pointer purely by geometry, with nothing accounting for
  what covers what, so a popover that overhangs a neighbouring panel - the
  "Raw files" tab card hangs over the sample browser - counted as hovering that
  panel as well. Reaching for the link swapped the popover for the covered
  panel's card partway there, and the click landed on the wrong documentation
  page. A popover now holds its card for as long as the pointer is on it, and
  extends its hover area across the gap to whatever opened it, so the link
  stays where it was aimed at.

- The "new version of Mascope is available" banner no longer reappears on
  every tab refocus after a release. nginx served `index.html` with no cache
  policy, so browsers applied heuristic caching and kept booting the previous
  build's page for hours after a deploy - which the update check then
  (correctly) flagged, over and over. `index.html` is now served with
  `Cache-Control: no-cache` (revalidated with a cheap 304 while unchanged) and
  the hashed `/assets/` bundles with a one-year lifetime, and the banner's
  Reload button now refreshes the browser's cached copy of `index.html` before
  reloading, so it always lands on the new build.
- The penetration-test suite no longer reports a baseline entry as stale when its
  check never ran. An accepted finding that produced no finding was taken to
  mean the control now passes - true of a full run, but not of a single module
  or a `-k` filter, where the check is not collected at all. A narrow run therefore
  advised removing entries that were still doing their job, and removing one
  leaves nothing to catch that finding's return. Entries whose checks a run did
  not collect are now reported as unevaluated, distinct from both accepted and
  stale.
- A stale baseline entry now fails the run on its own. Previously staleness could
  only withhold a pass from a run that had already failed, so a run whose controls
  all passed printed the warning and still exited zero - meaning a scheduled job
  would never have surfaced the one state in which the baseline silently absorbs a
  returning finding.
- Re-running `./tooling/ubuntu.sh install` from a non-login shell (ssh, cron,
  ansible) no longer exits before writing the systemd units. The PATH export
  added to fix the first-install failure landed after the `uv tool
  update-shell` call it was meant to precede, and that call errors when uv's
  bin directory is absent from PATH while the shell profile already names it
  - the state of every re-run over ssh - so under errexit the script died
  with the binaries linked but no boot service or disk-check timer installed.
  This matters because re-running the installer is the documented way to pick
  up corrected units, and the v1.7.0 release notes ask every server to do
  exactly that. The export now comes first, so both the first run and every
  re-run complete.
- The docs no longer load the mermaid diagram library from a CDN. The docs are
  built to be self-contained - fonts self-hosted, KaTeX vendored - but the
  theme's diagram loader fetched mermaid itself from unpkg.com at view time,
  leaking visitor addresses and breaking diagrams in air-gapped deployments.
  mermaid is now vendored into the docs assets like KaTeX.
- Thirteen display equations in the "How it works" documentation pages now
  render as display blocks instead of inline math flanked by literal dollar
  signs; they were indented or glued to the preceding paragraph, which keeps
  Arithmatex from promoting `$$...$$` to a display block. A bare `%` KaTeX
  silently dropped as a TeX comment is now escaped.
- `CITATION.cff` tracks the released version again: it had sat at
  1.0.0 / 2026-06-29 since the first release, so GitHub's "Cite this
  repository" widget and the copy shipped in every archive since cited the
  wrong version. Its `doi` field now carries the concept DOI - always the
  latest archived release; Zenodo mints per-version DOIs only after
  publishing - and the version bump is folded into the standard release-prep
  commit alongside this changelog so it can no longer be skipped.

### Security

- The file-converter's realtime channel no longer hands out user tokens. The
  `/file-converter` Socket.IO namespace authenticated a connection on the
  public `x-service-name` header alone, then broadcast every upload and
  peak-detection payload - each carrying the acting user's access token - to
  the whole namespace, so any client able to reach the backend could
  subscribe and harvest live tokens, then replay them against the REST API as
  those users. Connecting now requires a service token derived per deployment
  from the JWT secret via the same domain separation as the reset and
  verification secrets - no new secret file, the backend and the converter
  already mount the same `jwt_secret_key` - and the token-bearing payloads
  are delivered only to the authenticated converter's own room, whose
  membership survives reconnects and multi-worker backends, instead of being
  broadcast to the namespace. Uploads are refused up front with 503 while no
  converter is connected, rather than accepted and stranded unprocessed in
  the filestore. **If your file converter runs on another host**, provision
  it the same `jwt_secret_key` and rotate the two together - see the hosting
  guide; a converter presenting a stale secret is rejected, and the log
  distinguishes it from an arbitrary unauthenticated client.
- State-changing API requests that declare a foreign origin are now refused
  (HTTP 403). Cross-site protection for writes previously rested entirely on
  the auth cookie's `SameSite=lax` attribute - a browser-side control that
  would vanish silently if the cookie ever needed `SameSite=None`. The backend
  now validates `Origin` (falling back to `Referer` where absent) on POST /
  PUT / PATCH / DELETE against the deployment's own origin, reconstructed per
  request from the proxy headers, so any hostname served through the shipped
  nginx works with no configuration; the Socket.IO handshake now consumes the
  same reconstruction from the shared policy module, one implementation for
  both surfaces. Behind the proxy only the browser-visible origin counts as
  the deployment's own - the internal upstream name is no longer accepted.
  Requests that declare no origin at all - the instrument agents'
  token-authenticated uploads, service calls, `curl` - pass unchanged, and
  the named dev-server origins stay accepted in development. **If you front
  Mascope with your own proxy**, it must preserve the browser's `Host` (or
  send `X-Forwarded-Host`) and, when it terminates TLS, send
  `X-Forwarded-Proto: https` - see the hosting guide - or every browser
  write will be refused. Pentest `CSRF-01` verifies the check.
- The Content-Security-Policy is now **enforced**; it had shipped as
  Report-Only pending a browser QA pass, which found the app itself clean
  (login, dashboard, batch overview, sample spectrum with Plotly, chart PNG
  export, and live Socket.IO produce no violations). The app policy is
  unchanged from the one previously reported. The bundled docs get their own
  policy: the Material theme boots through inline scripts, so `/docs/` allows
  same-origin inline scripts while dropping the app's `unsafe-eval` and blob:
  worker allowances it never needed. A `Permissions-Policy` header now also
  denies camera, microphone and geolocation outright.

## [1.7.0] - 2026.08.17

### Added

- An owner can now require every account to set a new password, from Manage
  users or with `mascope prod db script run require_password_change`. The
  minimum password length was introduced after many accounts already existed
  and nothing ever re-validated them, so a deployment could carry passwords
  weaker than its own policy with no way to find out. The requirement is soft:
  everyone keeps signing in with their existing password and is held at a
  password screen until they replace it. No account is excluded, the acting owner
  included. The requirement closes the API and the realtime channel alike: a
  pending account can still reach its own profile and the password form, and
  still receives its own notifications, but cannot read records over either
  surface. Existing API access tokens (SDK, notebooks, instrument agents) keep
  working, because their strength does not depend on the account's password and
  their holders cannot present a password screen; changing the password revokes
  them, and they must then be regenerated or re-paired. Withdraw the requirement
  with `mascope prod db script run clear_password_change_requirement`; there is
  deliberately no way to do that over the API.
- Passwords issued by an administrator are now temporary. Resetting another
  user's password, and creating an account, both leave that account required to
  choose its own password at next sign-in, so only its holder ever knows the
  password in use. The first owner, who chooses their own password during setup,
  is not asked to change it.
- The password policy now rejects the most commonly used and breached
  passwords. The bundled list is filtered to the lengths the 12-character
  minimum could otherwise accept, so it catches `qwerty123456` and
  `passwordpassword` without adding character-class rules.
- New black-box security suite in `security/pentest/`: 41 checks against a
  running deployment, each carrying its OWASP category, CWE and the SOC 2
  Trust Services Criteria it evidences, producing a severity-ranked report in
  Markdown and JSON. It covers recon, security headers, authentication,
  session and token handling, authorization, injection and traversal, error
  hygiene, uploads, transport, the Socket.IO surface, and rate limiting. It
  is standalone - its own dependencies and virtualenv, no imports from the
  app - so it can be pointed at any deployment. `security/pentest/README.md`
  covers how to run it and what a run does to its target.
- The suite refuses to produce a report it cannot attribute: it resolves the
  build under test before any check runs, from `GET /api/version` or
  `MASCOPE_PENTEST_BUILD`, and aborts otherwise. Every report also records an
  observable fingerprint of the served frontend, so a stale image reported as
  current is visible rather than assumed.
- Tenant isolation and the realtime access checks are automated rather than
  verified by hand: the suite provisions two peer accounts, confirms neither
  can read, modify or subscribe to the other's workspace - over REST and over
  Socket.IO - and deletes them afterwards. Also covered: whether the client
  address can be spoofed past the rate limiter, whether a state-changing
  request is accepted from another origin, and whether the published demo
  credentials open a deployment that is not the demo stack.

- New `GET /api/version` reports the version of the running deployment, so an
  operator or an audit can tie a deployment to an artifact without shell access
  to the host. It reports `MASCOPE_VERSION`, the same value that selects the
  image tag, so it always names the tag that was deployed. Admin-gated as least
  privilege for an operational endpoint; the login screen already shows the
  version, so this is not a confidentiality boundary.
- Sample browser: new m/z calibration status column. Every sample shows a
  color-coded badge - green: calibrated, with the fit quality in the tooltip
  (calibration point count, mean |m/z error| before/after the fit); red:
  automatic calibration failed, with the reason and attempt count, and match
  computation skipped until the sample is recalibrated; orange: calibrated,
  but the file arrived with acquisition-side m/z drift (the instrument likely
  needs retuning); grey: not calibrated (no calibration collection for the
  ionization mode, or a blank file). Clicking a badge opens the calibration
  dialog. (#1765, #1773)
- Calibration outcomes are now persisted on the sample file record: a
  given-up automatic calibration writes an explicit failed marker (error,
  attempts, final tolerance) instead of leaving the record empty, and applied
  fits store a quality block (calibration point count, pre/post-fit mean
  |m/z error| in ppm, calibrant-to-TIC fraction, parameters used) so the
  quality of any applied fit stays inspectable after the fact. Samples whose
  automatic calibration failed skip matching and peak assignment instead of
  silently matching on an uncalibrated m/z axis. (#1765)
- Acquisition drift alerting: when an applied fit's pre-calibration error
  exceeds 10 ppm, a warning is exported to error monitoring (grouped per
  instrument and drift magnitude) and the sample is badged in the browser.
  The software corrects the drift, but a drifting instrument needs operator
  attention; the marker (with the originally observed magnitude) survives
  re-calibration and is cleared only when re-processing restores the
  acquisition axis. (#1773)
- New `GET /api/calibration/default_params` returns a sample's
  instrument-appropriate default calibration parameters; the calibration
  dialog seeds its fields from it. (#1774)

### Fixed

- A production server no longer switches release channel when it restarts. The
  boot service (`mascope.service`) had no `WorkingDirectory`, so systemd ran it
  from `/`, where the CLI cannot read the release tag the deployment has
  checked out - the version resolution fell back to the rolling `latest` build,
  and a reboot silently replaced the pinned release with an unreleased master
  build (which, carrying newer migrations, can migrate the production database
  forward on startup). The units now run from the deployment checkout, the
  deploy version is resolved from `MASCOPE_PATH` rather than the process
  working directory, and a deploy that cannot resolve a version says so instead
  of quietly deploying `latest`. Existing servers need one
  `./tooling/ubuntu.sh install` to pick up the corrected units.
- `mascope prod doctor` reports the deployed version and flags drift between
  the images the containers are running and the release the deployment would
  deploy - the state above was invisible until someone read the version in the
  web UI. Drift makes the report exit non-zero, so a monitor catches it.
- Containerized deployments now receive `MASCOPE_VERSION`, which they never
  did: compose interpolated it into the `image:` tag but never passed it into
  the container environment. Every error reported to GlitchTip therefore
  carried no release, so events could not be grouped or attributed to a
  version, and the runtime had no version to report. Both compose files now
  set it from the same value that selects the image tag, so the reported
  version cannot drift from the image actually running.
- FTMS satellite ("sidelobe") peak flagging now catches real sidelobe
  patterns; previously it flagged nothing on production Orbitrap data. Real
  sidelobe mirror pairs are intensity-asymmetric and failed the old
  similarity gate, and unpaired shoulders were only flagged within 3 ppm of
  the parent. New defaults: mirror-pair similarity 0.25, single-sided window
  8 ppm (about one peak width), symmetric search window 100 ppm, base-peak
  pool widened to the top 20. Flagged sidelobes are excluded from matching,
  so results change where sidelobes were previously matched as weak
  isotopologues - the demo dataset goldens are regenerated as bundle v1.2
  accordingly. (#1772)
- Re-processing a sample file now recalibrates it from scratch. Orbitrap
  calibration rescales the file's stored m/z axes in place and tracks the
  running factor, so a re-processed file silently kept its previous
  calibration; the acquisition axis is now restored (exact inverse of the
  stored factor) and both calibration records cleared before the pipeline
  runs. (#1765)
- The calibration dialog no longer runs Orbitrap refits with TOF-shaped
  parameters (refine window 100 ppm, SNR threshold 10 - an order of magnitude
  looser than the automatic pipeline); it now uses the same instrument
  defaults the pipeline uses, preserving any user-edited values. (#1774)
- A tab left open no longer fills up with notification toasts. Each toast is
  dismissed on its own timer, and a browser throttles those timers in a
  background tab while notifications keep arriving over the socket, so coming
  back to a tab that had been processing a batch could mean a wall of toasts
  at once - enough, in the worst case, to make the view unusable. At most
  five are shown now; anything beyond that collapses into one summary
  carrying the highest severity it covers. Nothing is lost - the full history
  stays in the notification drawer and the sidebar badge still counts every
  warning and error. (#1809)
- The notification log no longer retains operation payloads. It kept the last
  250 notifications in full, including the results attached to them, so a
  session that ran composition searches held on to their entire result sets
  for as long as the tab stayed open: 16.6 MB for a representative search
  history, against 34 KB for the same history now. Log entries keep only what
  the drawer displays. (#1809)
- Notification watchers are released when the pane that registered them
  closes. The cleanup handle a component received registered itself too late
  to remove anything, so every open/close of the peak search pane left behind
  a callback that kept running on every matching notification and held that
  pane's search results with it. Cleanup now follows the component's
  lifetime. (#1809)

### Security

- The Socket.IO handshake now rejects cross-site origins. It ran with
  `cors_allowed_origins="*"`, which makes Engine.IO skip the origin check
  entirely and reflect any `Origin` back with `Allow-Credentials: true`, so a
  hostile page could open a *credentialed* realtime connection and only the
  browser's `SameSite=lax` cookie default stood in the way. Production now
  accepts only the deployment's own origin, reconstructed per request from
  `X-Forwarded-Proto` + `X-Forwarded-Host` so any hostname works without
  configuration; development names the Vite dev-server origins. The file
  converter now suppresses the `Origin` its websocket library synthesises
  from the connect URL, so it stays outside the check as a service client
  rather than depending on that value happening to match. nginx also
  forwards the browser's scheme rather than its own listener's, so a
  deployment behind someone else's TLS terminator reports the origin the
  browser actually used. The REST and realtime policies now come from one
  module so they cannot drift apart.
- The edge rate limits apply on every host, not only the TLS one. The
  per-client `limit_req`/`limit_conn` tier - including the stricter bucket in
  front of `/api/auth/` - lived only in the HTTPS config, so a deployment
  serving this image with `MASCOPE_TLS=off` behind its own TLS terminator
  silently lost the whole edge tier and fell back to the backend's Redis
  limiter, which fails open when Redis is unavailable. Nothing in the limiter
  needs TLS: it keys on `$remote_addr`, so it now lives in the body both
  configs share.
- The real client address now survives the Cloudflare proxy: nginx trusts
  `CF-Connecting-IP` from Cloudflare's published ranges only, so the
  backend's per-IP login rate limits, the new edge limits below, and the
  access log all key on the actual client instead of a shared edge address.
  The backend access log records that address too, instead of the nginx
  container's internal IP, so requests and failed logins can be tied to
  their source. (#1783, #1787)
- The edge bounds what one client can do: per-client request and connection
  limits (answering 429, so throttling is distinguishable from an outage),
  a stricter budget on the authentication endpoints, and a 10-minute cap on
  API requests (uploads get an hour; only Socket.IO keeps its 24-hour
  timeout, which previously applied to every proxied route). The nginx
  version is no longer advertised. (#1783)
- Every resumable-upload (tus) route requires authentication, enforced before
  the request body is handled. Previously the generated metadata routes (HEAD,
  OPTIONS, DELETE) accepted anonymous callers - a leaked upload id let anyone
  read upload metadata (filename, size, progress) or delete an upload in
  flight - and a chunk upload (PATCH) began writing to disk before the auth
  check ran. (#1784)
- A single resumable upload is capped - 5 GB by default, configurable with
  `tus_max_upload_gb` (see docs/maintaining.md). This lowers the effective
  ceiling from the tus library's 120 GiB default (the nginx body limit only
  bounds one chunk), so one runaway transfer cannot fill the disk. An upload
  declaring a larger size is refused up front with 413. The cap is per upload:
  how many files an instrument agent transfers per day is unaffected. Separately,
  nginx now caps a single request body at 100 MB (previously 2.5 GB), so
  whole-file legacy uploads above that go through the chunked tus route. (#1784)
- Resetting another user's password, and the enqueueing/export routes (peak
  recomputation, batch peak aggregation, peak and spreadsheet exports, the
  ion-focus visualization), are POST instead of GET. The auth cookie is SameSite=lax,
  which is sent on cross-site top-level GET navigations - so a crafted link
  could reset a user's password (account lockout, not credential theft) or
  spawn heavy background work with a signed-in admin's ambient credentials.
  Only the bundled frontend calls these routes, so no external client is
  affected. (#1785, #1786)
- The deployment env example no longer carries `MASCOPE_COOKIE_SECURE`. The
  production compose does not read it, and the demo compose already defaults it
  to false for its localhost HTTP, so the line did nothing in the example; the
  production cookie's Secure flag follows the runtime mode and is on in prod
  regardless. Removed so it cannot imply it governs the production cookie. (#1788)
- The HTTP/localhost frontend config now also suppresses the nginx version
  banner (`server_tokens off`), which previously applied only to the production
  config. The two configs share a host-agnostic body, and a build check now
  keeps that body from drifting so a future hardening cannot reach only one of
  them. (#1796)

## [1.6.2] - 2026.08.12

### Added

- SDK: new `examples` optional extra (`pip install "mascope_sdk[examples]"`)
  installs everything the tutorial notebooks import beyond the SDK core:
  plotly (with nbformat for notebook rendering), matplotlib, numpy, scipy,
  and ipykernel. Previously a fresh install following the getting-started
  guide hit missing-import errors in the notebooks (plotly, nbformat,
  matplotlib, ...); the guide and README now install the SDK with this
  extra.
- SDK: new example notebook `10_batch_stages.ipynb` - splits a batch timeline
  into time-range stages (e.g. background / exposure / recovery), averages
  ion- and compound-level intensities across the samples of each stage,
  normalises by each sample's TIC, and compares stages with grouped bar charts
  and a log2 fold-change heatmap against a reference stage. The batch-level
  counterpart of `05_peaks_by_stage.ipynb`.

### Changed

- SDK: name matching now follows a single contract everywhere. A plain string
  passed to name-based lookups (`resolve_id`-backed resolution in
  `datasets`/`batches`/`samples`/workspace selection, `samples.list(batch=...,
batches=...)`, and the `load_peaks` / `load_peak_timeseries` filters) is
  matched as a case-insensitive **literal substring** - regex metacharacters
  carry no special meaning, so names like `"Sample (A)"` match as-is. To match
  by regular expression, pass a compiled `re.Pattern` (case-sensitivity from
  its flags); compiled patterns previously crashed the resolution paths
  ("cannot set case for compiled regex"). **Behavior change**: raw-regex
  strings such as `"2026-01|2026-02"` were previously interpreted as regexes
  by `samples.list` and ID resolution. For now they keep working through a
  fallback that emits a `DeprecationWarning` when a string only matches as a
  regex - switch such calls to `re.compile(...)`; the fallback will be removed
  in a future release.

### Fixed

- Automatic Orbitrap m/z calibration no longer anchors to FTMS sidelobe
  ("satellite") peaks. When a file arrives with an instrument-side
  calibration offset beyond the old 10 ppm refine window, the true calibrant
  fell outside the window while its weak sidelobes (SNR well above the
  threshold) remained inside, and the one-point fit anchored to a sidelobe -
  applying a wrong calibration with no warning (observed as ~12 ppm
  miscalibrations on a customer Orbitrap instrument). A local-dominance guard
  now rejects candidates with a >=10x stronger peak within 100 ppm, and the
  default Orbitrap refine window is widened from 10 to 50 ppm so the true
  centroid is found on the first attempt. (#1762)

## [1.6.1] - 2026.08.11

### Fixed

- Match result tables no longer grow without bound under match-refresh churn.
  Match refresh removes and re-persists whole per-sample match sets, so
  `match_isotope` / `match_ion` / `match_compound` see delete+insert churn far
  above their live size; with PostgreSQL's default autovacuum settings the
  freed space was never reused between refresh cycles and the tables bloated
  (observed ~20x, hundreds of GB of dead space in production). A migration now
  sets per-table autovacuum thresholds (scale factor 0.01, base threshold
  100k) so vacuum keeps up with the churn and steady-state size stays a small
  multiple of the live data. This bounds future growth only - space already
  leaked must be reclaimed once per server with `VACUUM FULL`.

## [1.6.0] - 2026.08.11

### Added

- Public chemistry database integration, phases 0-2 (foundations through suspect-screening sources). A new `mascope_reference` library mirrors free-to-use public databases (PubChem, EPA CompTox, ChEBI, HMDB, LIPID MAPS, COCONUT, NORMAN) into `reference_source` / `reference_compound` tables, normalizing every source formula to the same canonical Hill order the de novo engine uses. Ingest a versioned snapshot with `mascope reference sync <source> <dump> --version <tag>` (see `mascope reference sources` / `status`) - a source-checkout command, because it pulls the chemistry dependencies deliberately kept out of the operator CLI; a wheel-installed deployment runs the same ingest inside the backend container instead (`docker compose exec backend python -m mascope_backend.db.scripts.reference_sync ...`, see `docs/dev/reference_data_authoring.md`). Composition results can be annotated with known reference compounds sharing each formula (name, structure, cross-references, source, license), collapsed one-per-compound on InChIKey - either by passing `known_only: true` for a suspect-screening prior that keeps only formulas backed by a known compound, or by opting into peak-centric assignment. Without one of those the composition search is not annotated at all, so its response keeps exactly the shape existing SDK clients already parse. The peak-assignment table surfaces the matched identity, and `mascope demo` seeds a small illustrative reference set so the annotation is visible without downloading a public-database dump. Custom reference data - e.g. published atmospheric peak lists not yet in the public databases - can be authored as a flat CSV/TSV and loaded with `mascope reference sync custom <file> --name <list>` (see `docs/dev/reference_data_authoring.md`). De novo scoring is untouched. `reference_compound` also carries a nullable `charge` column so permanently charged species (choline, quaternary ammoniums) can later be represented - recorded only: ingest still rejects charge-suffixed formulas and Stage A matches neutral formulas exclusively. Design: `docs/dev/public_database_integration.md`.
- Peak-centric assignment (first iteration): a sample's peaks can now each be assigned a chemical composition, inverting the target-first workflow. A new background engine matches every peak against the known target library (Stage A) and runs an untargeted composition search over the unexplained remainder (Stage B), then persists one row per observed peak with formula, adduct, isotope role, evidence, and a confidence tier (`identified` / `candidate` / `below_assignability` / `unassigned`). Results are stored in the new `peak_assignment_run` / `peak_assignment` tables (single-owner-per-peak enforced per run, full config recorded for reproducibility) and served by `/api/peak-assignments/sample/{id}` endpoints. **Off by default**: set `peak_assignment = true` under `[meta]` in your env toml (or `MASCOPE_PEAK_ASSIGNMENT=1`) to enable it. Until you do, the targeted workflow is unchanged - no assignment runs on sample ingest, the composition search keeps reporting the legacy match score and its previous response shape, and the Sample tab keeps its peak ledger. The flag also gates the API writes: with it off, the `/api/peak-assignments` write routes (assign, verify, recalibrate) return 403, while the read routes stay open so ledgers written while the feature was on remain inspectable after opting out. The frontend bakes the flag in at build time, so changing it on a deployment means rebuilding the frontend image. Assignment can be launched per sample or per batch, both with a configurable run (untargeted stage on/off, m/z precision, formula range, peak and alternative caps); a **batch** run defaults to the database stage only, since its cost scales with the number of samples, and skips blank and uncalibrated samples. Each run writes one row per observed peak, so re-running assignment accumulates rows: `mascope prod db script run prune_peak_assignment_runs` reclaims superseded runs (see `docs/maintaining.md`). Design and phased plan in `docs/dev/peak_assignment_paradigm.md`.
- Peak assignment Stage A now also matches against the reference mirror
  (curated and public chemistry databases loaded via `mascope_reference`),
  not just the curated target library. Reference formulas are bounded to
  atmospheric compositions (elements in C/H/N/O/S, C <= 40, monoisotopic mass
  <= 700 Da) and expanded through the existing ion / isotopologue path, so a
  peak can be assigned a known composition even when no curated target covers
  it. When a curated target wins a peak the reference identities ride alongside
  it in `provenance.reference_identities`; when only the reference set matches,
  the assignment carries the reference identities and null target linkage. One
  formula can carry many identities (isomers), preserved as a one-to-many list.
- `mascope_reference.iter_known_compositions` - a bulk provider that yields the
  active, deduplicated known compositions (formula -> identities) for Stage A,
  with license, element, carbon, mass, and per-formula identity-count bounds.
- An example curated reference database,
  `libraries/reference/examples/atmospheric_organics.csv` (79 atmospheric
  organics with 17 shared-formula isomer sets), for exercising the reference
  path end to end and as a template for hand-authored lists. Referenced from the
  reference-data authoring guide.

### Changed

- Rebranded from Karsa to Ultra Trace: Mascope is now maintained and developed
  by Ultra Trace Systems Oy.
  The app carries the new Ultra Trace logo, favicon, and color theme (Safety
  Orange primary on charcoal / off-white surfaces, per the UTS brand
  guidelines). GitHub URLs moved to the `ultra-trace-systems` organization,
  Docker images to `ghcr.io/ultra-trace-systems/mascope/...` (the old
  `ghcr.io/karsa-oy` namespace no longer serves images, so older checkouts
  should update their compose files), and contact emails to `@ultratrace.eu`.
  The user docs carry the same branding (charcoal / Safety Orange Material
  theme, UT logo and favicon), and both the app and the docs now use the
  brand typeface IBM Plex Sans (replacing Inter), self-hosted as before so
  nothing is fetched from third-party CDNs.
- Focusing a peak in the sample spectrum now zooms to an instrument-aware
  window: +/- 0.05 m/z on high-resolution instruments (Orbitrap), keeping the
  previous +/- 0.3 m/z on TOF. Applies regardless of the peak assignment flag.

### Fixed

- LaTeX math in the user docs now actually renders (previously the raw
  `$...$` / `$$...$$` source showed on the peak-detection, calibration,
  matching, and instrument-function pages). Math is rendered by KaTeX,
  vendored into the docs assets so the docs remain self-contained and
  air-gapped - no CDN requests.
- Removing a frontend data store's socket listener no longer detaches every
  other store listening on the same event name; each store now unsubscribes
  only its own handler. Cross-store reload events (e.g. shared batch reloads)
  survive pane teardown.
- Computed isotope match records serialize their signal-to-noise column as
  null instead of NaN when the sample file carries no SNR data, keeping the
  composition-search match response valid JSON.

## [1.5.0] - 2026.08.02

### Added

- The File Agent now uploads with the resumable TUS protocol - the same
  endpoint the web app uses - removing the 100 MB upload size limit.
  Files travel in 50 MB chunks (staying under reverse-proxy body
  limits), and an interrupted transfer resumes from the last
  server-confirmed byte instead of restarting. The backend's TUS routes
  now accept agent access tokens for this. Already-deployed agents are
  unaffected: the legacy single-request endpoint (capped at 100 MB)
  stays in place, so older File Agent and TOF Agent installations keep
  uploading as before - upgrading the agent is what lifts the size
  limit. (A new agent pointed at a not-yet-updated server likewise
  falls back to the legacy endpoint automatically.)

- File Agent uploads adapt to unreliable upload paths: a chunk that
  repeatedly dies mid-transfer is halved (50 -> 25 -> ... -> 5 MB)
  before resuming. Verified against a real Cloudflare tunnel, where a
  tuspyserver 4.1.3 server aborts PATCH bodies over ~25 MB (see the
  upgrade below) - the halving lets a new agent keep uploading through
  Cloudflare even against a not-yet-upgraded server, and guards
  against genuine proxy body caps in general. An abandoned upload now
  also deletes its partial data from the server instead of leaving it
  there until the next restart.

- `tuspyserver` upgraded 4.1.3 -> 4.2.0: fixes uploads behind
  Cloudflare, where 4.1.3 aborted PATCH request bodies over ~25 MB
  (A/B-verified through a real Cloudflare tunnel: 30-40 MB chunks fail
  on 4.1.3 and pass on 4.2.0), and picks up the upstream fix for the
  upload-breaking `file_dep` regression (issue #1159) plus
  offset/resume handling improvements. Newer versions stay blocked:
  4.2.1 ships a path traversal fixed only later, and 4.2.2+ cannot
  import on Windows (unconditional `fcntl`), which would break native
  dev runs. Web-app uploads now use 20 MiB chunks instead of the 5 MiB
  that worked around the 4.1.3 bug, cutting per-request overhead 4x on
  multi-GB files.

- The File Agent can now watch subfolders of the watched folder: answer
  yes to the new "Also watch subfolders?" question in the guided setup, or
  set `recursive = true` in its `config.toml`. The agent's own
  `failed_uploads` folder is always excluded, so failed files are never
  re-uploaded in a loop. The installer's finish page now also explains
  that the watched folder is chosen in the guided setup on first start,
  and the user docs cover disabling or removing the agent.

- `mascope fleet` (source checkouts only): `fleet list` shows the production
  servers from the fleet's Ansible inventory, and `fleet logs <host> ...`
  runs `mascope logs query --prod` on that server over SSH (tailnet),
  passing all query flags through — one command for agents and scripts to
  pull filtered production logs, with the inventory as the single source of
  truth for addresses and credentials.
- `mascope logs query` is now agent/script-friendly: `--json` prints the raw
  NDJSON records (no ANSI colors, no summary line), and `--service`/`-s`
  narrows the query to one service's log files (e.g. `-s backend`).
- Opt-in backend performance tracing: with the GlitchTip DSN set,
  `MASCOPE_SENTRY_TRACES_RATE` (0-1, default 0) samples that fraction of
  requests as transactions, surfacing per-endpoint latency in GlitchTip's
  Performance tab. Invalid values log a warning and keep tracing off.
- The user documentation is now built into every deployment and served at
  `/docs/` on the app's own origin, and the in-app help cards link to the
  relevant page. The docs gained first-steps orientation, concepts and
  data-hierarchy pages, guides for file import and matching, and a Python
  SDK getting-started guide.
- The batch overview chart has a draw style setting (Markers / Lines /
  Both) in its chart settings menu; line modes keep each series' assigned
  color instead of falling back to the default colorway.

### Changed

- The "Download File Agent installer" button in the sidebar's Settings tab
  is now always visible to editors, like the "Pair an agent" button,
  instead of appearing only while "File Agent" is the selected token type.
- `mascope logs query --max N` now returns the N _most recent_ matching
  lines (still printed oldest-first) instead of the N oldest, matching the
  "show me the last N errors" intent.
- The interactive API docs and OpenAPI schema (`/docs`, `/redoc`,
  `/openapi.json`) are served in dev mode only (#1675). They were never
  proxied to end users and only offered recon value on a directly
  reachable backend.
- `seed_demo` refuses to run unless `MASCOPE_ALLOW_DEMO_SEED` is set to a
  truthy value, so the public demo credentials (a well-known
  owner+superuser with fixed API tokens) can no longer be seeded into a
  real deployment by accident (#1675). The demo compose stack and
  `mascope demo` set the flag automatically.

### Fixed

- The file converter no longer floods the logs (and GlitchTip, when error
  reporting is on) with `ConnectionError` events while the backend is still
  starting up. It now waits for the backend quietly - retrying with backoff
  and logging each attempt at INFO - and starts its watcher and worker
  threads only after the socket is connected, which also removes the
  startup `BadNamespaceError` emit failures. A single WARNING fires if the
  backend stays unreachable for over two minutes, so a genuinely down
  backend still surfaces as one monitored event.
- Two `mascope` commands starting at the same moment no longer crash with
  `json.JSONDecodeError: Expecting value`. Every invocation rewrites
  `.runtime/state.json` during startup (the entrypoint clears the env
  override), and the write truncated the file in place, so a concurrent
  reader could parse an empty or half-written file - a backup cron and a
  monitoring cron firing the same second was enough. Runtime state is now
  written to a temp file and moved into place atomically, so a reader sees
  either the old file or the new one; an unreadable file is retried once and
  then falls back to defaults with a warning instead of raising. The
  auto-update state file is written atomically for the same reason: a
  partial read there is reported as "nothing pending", which would silently
  hide a pending migration.
- `mascope logs query --grep` no longer crashes on patterns containing
  quotes; user-provided filter values are bound as query parameters instead
  of being interpolated into the SQL.
- The pretty log printout now decodes JSON escape sequences in messages
  (previously quotes inside messages rendered as `\"`).
- Concurrent auto-processing can no longer create duplicate ACQUISITION
  year-datasets - a race that, once hit, made every subsequent file of
  that instrument/year fail with `MultipleResultsFound`. The natural key
  is now enforced with a partial unique index; the migration first merges
  existing duplicates by repointing their sample batches to the oldest
  dataset, and the get-or-create recovers from the constraint violation
  instead of racing.
- A transient infrastructure error (backend 502/503/504, database pool
  timeout) no longer permanently drops a file from auto-processing. Such
  failures are retried with growing delays, and the partial results of
  the failed attempt are cleaned up before each retry so a rerun cannot
  duplicate sample items.
- Switching batches no longer leaves the batch overview chart empty when
  the new batch shares the focused target collection with the previous
  one.

### Security

- Temp-file downloads (`GET /api/temp/{name}`) are scoped to the
  requesting user's own directory (#1675). Previously any authenticated
  user could fetch any temp file - spreadsheet exports, peak CSVs,
  download bundles - by guessing its name, which is derived from sample
  and batch names; crafted filenames could also traverse outside the temp
  directory. In-flight TUS uploads now live in their own `temp/tus/`
  subdirectory, separate from the per-user download directories.
- Socket.IO room subscriptions are authorized against the same workspace
  read ACL as the REST API (#1675). Previously any authenticated user
  could subscribe to an arbitrary room id and receive record-data
  broadcasts for workspaces they are not a member of. `user-<id>`
  channels are private to their user, global target collections stay
  readable to any authenticated user, and unknown rooms are denied.
- Login attempts are rate-limited per account in addition to per client
  IP, blunting distributed password guessing against a single account
  from rotating addresses (#1675). Only failed attempts count - a
  successful login clears the account's counter - so bogus attempts
  cannot lock the real user out; the Redis keys and log lines carry a
  SHA-256 digest of the identifier, never the submitted string.
- Password-reset and email-verification token secrets are derived per
  deployment from the JWT secret instead of hardcoded constants, and the
  raw reset/verification tokens are no longer written to the server log
  (#1675).
- `@api_route` now refuses at import time to register a non-public route
  whose `user` parameter does not bind an auth dependency (either
  `user=Depends(...)` or `Annotated[User, Depends(...)]`), closing a
  footgun where such a route was silently unauthenticated (#1675).
- The frontend ships a Content-Security-Policy in Report-Only mode
  covering the SPA's actual needs (#1675). It blocks nothing yet: after
  a browser QA pass (exercise a Plotly spectrum view and a live
  Socket.IO connection with the console open), enforce it by renaming
  the header in `server/frontend/nginx.conf` and `nginx.http.conf`.

## [1.4.6] - 2026.07.27

### Fixed

- Socket payloads no longer kill the frontend socket with a "parse error"
  disconnect. Two defects produced the identical symptom: a NaN/Infinity
  float anywhere in an emitted payload was serialized as a bare literal
  (invalid JSON the browser's parser rejects), e.g. a NaN isotope height
  in an ion-focus visualization trace; and a large ion-focus payload could
  exceed the client decoder's 200-attachment cap ("too many attachments"),
  since target ions store all isotopes above 0.001% abundance and each
  isotope contributes up to four binary arrays. The socket server now
  renders non-finite floats as null in every emitted payload (mirroring
  the REST-side sanitation), and the client decoder no longer caps binary
  attachments from Mascope's own backend.
- A socket payload that fails to decode client-side no longer reloads the
  whole app. The automatic reload-on-reconnect could not recover the lost
  packet and used to loop: reload -> auto-fired request -> same bad
  payload -> parse error -> reload. After a parse-error disconnect the
  client now just reconnects and re-subscribes its rooms; network-level
  reconnects keep the reload as the stale-data safety net.

## [1.4.5] - 2026.07.27

### Added

- Fleet release rollouts as a playbook: `tooling/fleet/update.yml` deploys a
  release across the fleet one server at a time (fail-fast, verified with
  `mascope prod doctor`, and reinstalls the CLI so it cannot drift behind the
  checkout). `docs/maintaining.md` gains the matching canary-first rollout
  runbook with a per-server verification checklist.

- Fleet Ansible now supports per-host sudo passwords via Ansible Vault
  (`tooling/fleet/group_vars/fleet/`): the encrypted vault (gitignored, kept
  out of this public repo) holds each server's password, unlocked with a single
  `--ask-vault-pass` prompt so whole-fleet runs no longer need per-host `-K`.

- Stack-health push monitoring: `tooling/monitoring/doctor-push.sh` reports
  `mascope prod doctor` results to an Uptime Kuma push monitor per server
  (dead-man's switch), carrying disk usage in each heartbeat; runbook section
  in `tooling/monitoring/README.md`. The systemd README now also documents the
  disk-space monitor units (`mascope-disk-check.service`/`.timer`), which its
  unit table previously omitted.

- Fleet configuration as code under `tooling/fleet/` (Ansible): roles for the
  sshd hardening drop-in, the ufw ruleset (tailnet-only SSH, Cloudflare-only
  443, canonical container-NAT block), the load-bearing Docker
  `iptables: false` setting, and unattended security upgrades - with a
  check-first drift workflow (`ansible-playbook site.yml --check --diff`).
  The inventory is deliberately an example file: real addresses stay out of
  this public repository.

### Fixed

- Acquisition ingest bursts no longer exhaust the backend's database
  connection pool. Auto-processing pipelines (batch creation, calibration,
  matching for each converted file) and the follow-up rematch tasks they
  spawn now run at most three at a time per worker; an unbounded burst - a
  whole folder of raw files converted back to back - stacked enough
  concurrent sessions that everything waiting longer than `pool_timeout`
  died with "QueuePool limit reached, connection timed out": the converter's
  API calls failed with 400 (raw files quarantined in `failed_files`),
  service-token validations failed, and pipelines died between creating the
  sample file and its sample items. `pool_timeout` is also raised 30s -> 120s
  so residual congestion queues instead of failing. Together with the upload
  race below, this caused the nightly reproducibility workflow's
  nondeterministic "144..155/161 files processed" failures.
- The file converter no longer quarantines a raw file because the backend
  was momentarily too busy to answer. Connection-pool starvation now answers
  503 Service Unavailable (previously a misleading 400 "Database operation
  failed"), and the converter's backend API calls retry transport errors and
  5xx responses with backoff (15/30/60s) before giving up. Client-side
  request timeouts were also raised above the server's pool patience so a
  slow-but-successful call is no longer killed from the client side.
- Uploaded sample files can no longer be silently lost to a race with the
  file converter. The upload endpoints wrote bytes directly under the final
  filename inside the watched filestreams folder, so a write that stalled
  for a couple of seconds (I/O contention) looked size-stable to the
  converter's watcher and was ingested truncated - the upload still returned
  success, the sample just never appeared. Uploads now land under a
  non-watched temp name and are published with an atomic rename. This was
  the cause of the nightly reproducibility workflow's nondeterministic
  "pipeline did not settle: 147..155/161 files processed" failures.
- The file converter's watcher now queues stream files already present when
  it starts (e.g. left behind by a converter restart) instead of silently
  ignoring them forever.
- The reproducibility test now fails fast when the pipeline stalls (10 min
  with no counter movement instead of idling out the full 45-min timeout)
  and reports which stage lost files: streams never picked up, streams
  quarantined in failed_files, or files converted without sample items. The
  workflow now uploads full stack logs and container restart/OOM states as
  an artifact on failure, instead of dumping the last 300 log lines.
- GlitchTip events now carry a friendly per-server identity: `server_name` is
  the runtime env name (e.g. `site1`) instead of the opaque Docker container
  id the SDK falls back to under containers.

## [1.4.4] - 2026.07.26

### Added

- Agent device pairing: instrument agents can now be connected without
  copy-pasting an access token. The File Agent's guided setup offers
  pairing as the default - the agent shows a short code (e.g. `BCD-234`),
  an editor approves it in the web app under API Access Tokens > "Pair an
  agent", and the agent picks up its token automatically. Each pairing
  creates its own token without revoking existing ones, so pairing a new
  instrument PC never disconnects another (the manual Regenerate button
  still replaces all of the user's tokens for the service). Backend:
  `/api/auth/pairing/start|poll|approve` - start/poll are unauthenticated
  and rate-limited per client IP, codes live in Redis with a 10-minute
  TTL, and only the authenticated editor-role approval mints a token,
  which is handed to the agent exactly once. Access tokens gain an
  optional description stamped with the paired machine's hostname
  (migration `f2d8b5c3a9e1`).

### Fixed

- The File Agent setup wizard no longer reports a working connection when
  the configured address is a web server that is not the Mascope API. Any
  single-page-app server (such as the Vite frontend dev server in
  development setups, which cannot receive uploads) answers a GET with the
  app page and HTTP 200; verification now requires a JSON API response and
  explains which address to use instead. Uploads rejected with 404/422 also
  fail fast with a pointed error instead of burning ten 30-second retries
  on a response that cannot change.
- Error reporting no longer floods GlitchTip with routine events. Expected
  client errors (failed logins, expired sessions, validation errors) and
  routine conditions (locked-file retries during acquisition, per-sample
  failures in batch loops, transient retries, deprecation notices) now log
  at INFO or below, per-item loops aggregate into a single summary warning,
  and each incident is reported exactly once - previously one failed login
  produced two events and an unhandled server error up to three. Failures
  caught in except blocks now carry their traceback (logger.exception), so
  GlitchTip groups them as real exceptions instead of one issue per
  interpolated file name. The CLI no longer reports at all: its warnings
  and errors are user-facing terminal output, and hosts that export
  MASCOPE_SENTRY_DSN in the shell no longer get a per-invocation
  "sentry-sdk not installed" nag. The level policy (WARNING+ is exported
  to error monitoring, so levels express operator relevance) is documented
  in the developer guide under "Choosing a level" and in
  mascope_runtime.logging.
- Failures that previously died silently are now visible: stdlib logging
  records (zarr, the Thermo reader) are bridged into loguru and reach the
  log files and the monitoring sink; the file converter's rematch call
  checks the HTTP status, so a failed rematch after a peak recompute is
  reported instead of ignored; socket event-handler bugs are logged with
  their traceback instead of being swallowed as auth errors; background
  rematch tasks are kept referenced and observed (previously they could be
  garbage-collected mid-run or die as unretrieved exceptions); and corrupt
  CLI state files (auto-update state, instance registry) log a warning
  instead of being silently treated as empty. Also fixes tofwerk's
  open_h5_file relabeling exceptions raised inside the caller's with-body
  as "Failed to open the file".

## [1.4.3] - 2026.07.25

### Fixed

- GlitchTip error reporting is now actually deployable: backend images ship
  `sentry-sdk` (the runtime's `[sentry]` extra), and `docker compose` passes
  `MASCOPE_SENTRY_DSN` from the host into the backend and file-converter
  containers. Previously the DSN never reached the container and the SDK was
  missing from the image, so enabling reporting per the runbook had no effect.
  Reporting remains off unless the DSN is set.

### Added

- Self-hosted monitoring stack under `tooling/monitoring/` (GlitchTip error
  tracking + Uptime Kuma uptime/TLS-expiry monitoring), deployable to an
  internal monitoring box with a copy-paste runbook: compose files, DOCKER-USER
  firewall rules restricting the published ports to LAN + tailnet (plain ufw
  cannot filter Docker-published ports), a restic backup script for the new
  volumes, and Uptime Kuma monitor guidance including inverted port-22/443
  tripwires on the fleet's public IPs.
- Optional error reporting from the backend to a self-hosted GlitchTip/Sentry
  instance. A loguru sink forwards `WARNING`/`ERROR` records (with tracebacks
  and request context) as events. It is **off by default** and gated entirely on
  `MASCOPE_SENTRY_DSN`: unset means no SDK import and no behavior change; set it
  on the backend service (with the `mascope_runtime[sentry]` extra installed) to
  turn reporting on. Events carry the runtime mode as `environment` and
  `MASCOPE_VERSION` as `release`. See `docs/maintaining.md` -> Monitoring.
- File Agent Windows installer (Inno Setup): per-user install with no admin
  rights, Start Menu entry, an optional run-at-login startup task so the
  agent survives reboots, and an uninstaller that leaves the configuration
  in `%AppData%` untouched. Built and attached to every GitHub release by
  CI as `Mascope-File-Agent-Setup.exe` (fixed name, so
  `releases/latest/download/...` always serves the newest version) plus a
  versioned copy; the exe is stamped with the release version and reports
  it at startup. A "Download File Agent installer" button in the web app's
  user settings links to the latest release. File Agent unit tests now run
  in CI on every PR.

- File Agent guided setup: on first start (or with `--setup`) the bundled
  agent asks for the server address, access token and watched folder in the
  console, verifies the token against the server right away, and starts
  watching - no more editing TOML files in `.runtime` or `state.json` by
  hand. A user-facing installation guide was added to
  `docs/user/instruments/index.md`.

### Changed

- File Agent settings now live in a single flat file,
  `%AppData%\Mascope\FileAgent\config.toml`; the nested runtime config is
  regenerated from it on every start. Logs moved to
  `%AppData%\Mascope\FileAgent\logs`. Existing installs are migrated
  automatically, and config-schema changes no longer require deleting the
  configuration on upgrade (missing keys fall back to defaults). A host
  configured with an explicit `http://` scheme is now respected for
  plain-HTTP servers.
- Batch match aggregation is roughly twice as fast on large batches (a full
  re-create of a 2268-sample stress batch drops from ~9 to ~5 minutes, with
  bit-identical results). The match create funnels now write each level as a
  single bulk `INSERT .. ON CONFLICT DO UPDATE .. WHERE row IS DISTINCT FROM
excluded` statement instead of a per-row ORM read-then-diff loop; the ion
  and compound aggregations group on id columns instead of up to 15 label
  strings; and the aggregation chunk size adapts to the batch's target-chain
  shape instead of a fixed sample count. Per-chunk aggregate/create timings
  are logged at debug level so production refreshes show where aggregation
  time goes.

## [1.4.2] - 2026.07.25

### Fixed

- A target collection without a description no longer silently loses all of
  its match aggregates. The aggregation pipeline groups on label columns, and
  pandas drops groups whose key is missing - so a NULL
  `target_collection_description` (legal in the API, and since the v1.4.0
  PATCH-semantics change the stored value for a collection created without a
  description) erased every row of that collection from all aggregate levels
  with no error. Nullable label columns are now normalized before
  aggregation; the labels are display-only, so the change is lossless.

## [1.4.1] - 2026.07.25

### Fixed

- Backend/file-converter images are now built with dependencies constrained to
  `uv.lock` instead of re-resolving from PyPI at build time. Unconstrained
  resolution let transitive pins drift within their specifiers - the opentfraw
  raw reader floated from the locked 1.2.0 to 1.3.x in freshly built images,
  which made the nightly golden-dataset reproducibility workflow fail its
  reader-version pin on every run since it was introduced.
- Batch match aggregation no longer exhausts process memory on large batches.
  The full-batch aggregation built one reconstructed isotope frame for the
  whole batch (samples x isotopes x collection memberships, with a dozen
  string columns); on a 2306-sample production batch this OOM-killed the
  backend worker mid-refresh, severing its database connections and leaving
  the batch stuck in "processing". Batch aggregation now runs in bounded
  sample chunks (200 samples per pass) - every aggregate level is per-sample,
  so chunking bounds peak memory without changing any persisted value - and
  the frame assembly runs in a worker thread so a large aggregation can no
  longer starve health checks and other requests on the same worker.
- The aggregation-completeness signal is now crash-safe: the scope's
  sample-level aggregates are cleared when an aggregation starts and restored
  chunk by chunk, so any death mid-aggregation - an exception, but also an
  OOM kill or restart that no error handler ever sees - leaves the next
  refresh re-aggregating instead of skipping over stale aggregates that sit
  next to freshly stored match isotopes.

### Changed

- Updated several frontend dependencies minor versions
- Updated several backend dependencies minor versions

## [1.4.0] - 2026.07.24

### Added

- Target compounds can be pasted from a spreadsheet as a single formula
  column; the name column is no longer required. The paste infers the layout
  from the column count (1 = formula, 2 = name + formula, 3 = name + formula +
  CAS), tolerates a header cell on formula-only pastes, and rejects columns
  that do not contain valid formulas with a clear message. The target
  collection dialog also gains help-mode popovers (paste layouts, add-compounds
  panel, collection types); previously help mode showed nothing there.
- PostgreSQL `max_connections` is now configurable via `[backend.database]` in
  the `.mascope.toml` layers and passed to the postgres container like the
  other tuning flags (`MASCOPE_DB_MAX_CONNECTIONS`). Default stays 100;
  production sets 200. `mascope prod db status` / `mascope dev db status` now
  display the server cap next to the pool settings.

### Fixed

- Creating or updating a large target collection no longer shows a spurious
  "Request timed out" error while the backend is still working: the frontend
  gives target collection create/update/delete a 5-minute request timeout
  (the global default is 20 s, but generating ion and isotope patterns for
  hundreds of pasted compounds legitimately takes longer). The backend also
  fetches ionization mechanisms once per request instead of once per created
  compound.
- Collection-batch associations now respect workspace scoping from both
  directions: a workspace-scoped collection can no longer be assigned batches
  from another workspace (409), and a batch can no longer be assigned another
  workspace's collection - previously only scope _changes_ were validated, so
  the invariant could be silently violated at assignment time. Changing a
  collection's batch associations now also requires editor access to the
  workspaces of the batches being added or removed (associations the request
  preserves are exempt, keeping cross-workspace global collections manageable
  by admins).
- Workspace editors can now use "Edit batches" on a global target collection
  to bulk-assign it to their own workspaces' batches: a batches-only update
  no longer requires the admin rights reserved for mutating the collection
  itself (name, type, scope, compounds), only editor access in the workspaces
  of the batches being added or removed. The Manage batches dialog
  accordingly sends a batches-only payload, and the collection update API
  gained true PATCH semantics: omitted fields are left unchanged, whereas
  previously an omitted collection type was read as the default TARGETS and
  an omitted description as empty, wrongly flagging changes (triggering
  needless full-batch rematches) and validating batch types against the wrong
  collection type.
- Production backend pool exhaustion during acquisition ingest
  (`QueuePool limit of size 3 overflow 2 reached, connection timed out`): a
  burst of converted files stacks several concurrent calibrate/match pipelines
  on a single uvicorn worker, exhausting its 5-connection pool and failing
  unrelated requests (including auth) on that worker for 30 s at a time.
  `max_overflow` is raised 2 → 7 in prod (per-worker ceiling 5 → 10;
  12-worker peak 120, under the new `max_connections = 200`). The developer
  guide's connection-pool section now documents the two sizing constraints
  (global budget and per-worker burst ceiling).
- "Refresh matches" is incremental again. Since v1.3.0 stopped storing
  non-matching (score-0) `match_isotope` rows, every refresh re-fetched and
  re-scored every previously non-matching isotope of every sample - adding a
  few targets to a large batch redid the whole batch's matching work. Matching
  now persists one zero-score **sentinel** row per fully non-matching ion (the
  main isotope), and the unmatched-isotope fetch skips every isotope of an ion
  that has any stored row, so a refresh computes only ions never evaluated for
  the sample (or invalidated since). The sentinel adds back roughly one row per
  non-matching ion - a small fraction of the rows the optimization removed.
  The `remove_unmatched_match_isotopes` maintenance script now converts legacy
  score-0 rows into sentinel form instead of deleting them all, so cleaned
  databases keep their evaluated markers.
- Concurrent match writes no longer deadlock. All match create/delete funnels
  serialize per sample batch on transaction-scoped Postgres advisory locks and
  process rows in stable natural-key order, eliminating the
  `DeadlockDetectedError` seen when a batch refresh overlapped another refresh
  or the upload pipeline's per-sample aggregation. The match tables also gain
  unique constraints on their natural keys (a migration dedupes any existing
  duplicates first, keeping the newest row per key), so a race now fails loudly
  instead of silently duplicating rows.
- Editing a target ion's match parameters now also deletes the ion's stored
  match isotopes (previously only its match ions), so the recompute after the
  edit actually applies the new parameters instead of skipping the stored
  isotopes.
- Changing a target compound's formula (or deleting a compound) now flags the
  affected batches for rematch. Previously the edit cascade-deleted the
  compound's match rows across all batches but left the batches marked "ready",
  where a plain refresh is refused.
- User-facing error messages no longer contain duplicated wording. Nested
  controller layers each prepended their own "Failed to ..." context
  ("Failed to Update Workspace. Failed to Update Workspace. ..."), and the
  global HTTP exception handler repeated the error detail twice while leaking
  internal request wording ("HTTPException on POST /path | detail=...") to the
  client. The most specific message now wins; full context still reaches the
  server logs.
- The File Agent reports the specific upload failure cause (rejected token,
  timeout, connection refused, server error message) instead of a generic
  "File upload failed", and no longer retries on a rejected access token - it
  fails fast with a hint to fix the configured `access_token`. Its 401 log
  line previously printed "None Please check your API token.".
- File converter error notifications no longer surface bare exception reprs
  (a malformed h5 file showed as "Failed to process X: 'Configuration File'")
  or relabel known causes as "Unexpected error"; cryptic messages are prefixed
  with the exception type instead.
- The SDK surfaces the backend's human-readable error message; previously
  every API error rendered as the opaque `{'error_id': '...'}` dict.
- Frontend error toasts always carry a message (some failure paths showed a
  blank toast or the literal text "undefined").
- CLI: `mascope demo` prints a clean one-line error instead of a Python
  traceback for ordinary fetch/restore failures; `mascope env sync`/`create`
  no longer double their error wording; database script discovery logs
  skipped (broken) script modules at debug level instead of hiding them
  silently.

### Changed

- The batch refresh skips the full-batch higher-level aggregation when provably
  nothing changed (nothing computed or removed, stored aggregates complete), so
  a no-op refresh is near-instant. Partial (orphan-only) match removal now
  deletes sample-level aggregates only for the affected samples instead of the
  whole batch.
- Genericized error messages ("Unexpected error.", "Database operation
  failed.") now include a short reference to the server-side log entry, e.g.
  "(ref: 3f9a1b2c)", so users can quote it to support for correlation.

## [v1.3.2] - 2026.07.12

### Fixed

- Give nightly system-test jobs a postgres-password secret

### Added

- `mascope prod doctor` - a read-only, network-free command that reports the
  deployment's status at a glance: container health, free disk on the state and
  docker filesystems, the recorded pending update, local backup freshness, and
  the docker image footprint. Exits 0 when healthy and 1 when a container is
  down or a filesystem is below the free-space floor, so it doubles as a
  monitoring probe; `--json` emits the same data for scripting.
- Disk-space monitor (`tooling/disk-check.sh`) with a systemd timer
  (`mascope-disk-check.timer`, installed **and enabled** by `tooling/ubuntu.sh`,
  runs every 15 minutes). It measures free space on the `.runtime` and docker
  filesystems and, when either drops below a floor (`MIN_FREE_GB` default 10, or
  `MIN_FREE_PCT` default 10), pings a healthchecks.io-style `HEALTHCHECK_URL` so
  an operator is alerted before a full disk wedges Postgres and takes the stack
  down. Read-only - it never deletes anything. Configure in
  `/etc/mascope/disk-check.env` (template `tooling/disk-check.env.example`); see
  the "Disk space" section of the maintainer runbook.

### Changed

- `mascope prod update` (and unattended `--auto`) now refuse to pull new images
  when free space on the docker image store is below `MASCOPE_UPDATE_MIN_FREE_GB`
  (default 5 GiB), so a pull cannot fill the disk mid-flight. Under `--auto` the
  shortfall is recorded to the update `status.log` and returns the error exit
  code.
- After a successful update the tooling prunes unused images
  (`docker image prune -af`), reclaiming the superseded release's images that
  were previously left behind on every update - a slow disk leak that unattended
  updates would otherwise accumulate. The running stack's images are kept; a
  rollback re-pulls the previous release as before.
- `db_init` now prunes old pre-migration dumps, keeping the most recent
  `MASCOPE_PREMIGRATION_KEEP` (default 5). Each migration update writes a full
  pre-migration dump into the backups directory; previously these were pruned
  only by the optional backup cron, so a server with auto-updates but no cron
  slowly filled its disk with old dumps. Only `*_pre-migration.dump` files are
  touched - cron/manual dumps are left alone.
- Rotated application log files are now compressed (loguru `compression="zip"`),
  roughly a 10x reduction on the two weeks of retained logs.

## [v1.3.1] - 2026.07.11

### Fixed

- Add write permission to Build release images workflow job
- Fix match visualization for unmatched isotopes

## [v1.3.0] - 2026.07.10

### Changed

- `match_isotope` no longer stores non-matching isotopes, cutting the largest
  table in the database by the majority of its rows (on one production instance
  it was 209 GB / 93% of the database, ~80%+ of it placeholder rows). Matching
  scores every candidate isotopologue against the sample peaks, but only those
  that score above zero are a real match; the rest - no peak within the match
  window, or a peak whose m/z error (>= 100 ppm) or abundance error (>= 100%) is
  so large it can never become a match at any read-time tolerance - are now
  dropped on write and **reconstructed on read** from their target isotope. The
  Match-tab isotope table still lists every expected isotope, and all
  higher-level aggregates (`match_ion` / `match_compound` / `match_collection` /
  `match_sample`) are unchanged because a non-matching isotope contributes zero
  to every aggregate. Read-time tolerance loosening is preserved in full: the
  persist threshold coincides exactly with the UI slider ceilings (m/z tolerance
  100 ppm, isotope ratio tolerance 1.0), so every record reachable as a nonzero
  match is still stored. Going forward, matching also writes far fewer rows,
  bounding the growth rate rather than only reclaiming once.
- The Match-tab isotope table shows a match tag only for actual matches
  (possible/probable). Isotopes that are not a match under the current
  tolerances - never detected, or scored zero - now show no tag instead of a
  misleading 0%.

### Added

- `remove_unmatched_match_isotopes` maintenance script (`mascope prod db script
run remove_unmatched_match_isotopes`) reclaims the historical non-matching
  rows from existing databases. It deletes `match_isotope` rows with
  `match_score = 0` in bounded batches (configurable `BATCH_SIZE`, `DRY_RUN=1`
  to preview) so a multi-hundred-million-row table can be cleaned without one
  giant transaction; the delete is lossless for aggregates. Run `VACUUM FULL
match_isotope` (or pg_repack) afterwards to return the freed space to the OS.

### Fixed

- `mascope prod db script run` no longer fails with exit 127 on images built
  from source. It resolved the in-container Python from a single hardcoded path
  (`/root/.local/share/uv/tools/...`) that only matched older published images;
  current images install the tool under `/opt/uv/tools`. The runner now probes
  the known tool locations (and falls back to a `python` on `PATH` that can
  import `mascope_backend`), so it works regardless of how the image was built.

## [2026.07.08]

### Added

- Read-path performance benchmark suite (`server/backend/tests/system/benchmark/`, opt-in with `MASCOPE_BENCH_TEST=1`): clones the demo dataset up to thousands of samples and collection ions, then exercises the hot batch-overview and sample-browser endpoints, asserting a per-request latency budget (default 20 s, the frontend timeout) and a response-size budget. A nightly workflow (`.github/workflows/benchmark.yaml`) runs it against a freshly built demo stack and publishes the timings, so a latency or payload-shape regression at scale surfaces before a user hits it.
- Unattended, self-classifying updates for pinned deployments (`mascope-cli`
  2026.7.8). `mascope prod update --check` classifies a pending update as
  up-to-date, a _fast_ update (new images, no database migration, near-zero
  downtime) or a _migration_ update (a schema migration will run and cause
  downtime) by reading the Alembic head the target release carries and comparing
  it to the live database, so a maintenance window is only scheduled when one is
  actually needed. Releases now publish a small `mascope-manifest.json` (a GitHub
  Release asset) recording that head, which `--check --manifest` reads without
  inspecting the image. `mascope prod update --auto` (driven by the systemd
  `mascope-update.timer` in `tooling/systemd/`) applies fast updates inside a
  configurable maintenance window (`MASCOPE_UPDATE_WINDOW`) with a post-apply
  health check, and applies a migration update once its grace period elapses
  (`MASCOPE_UPDATE_GRACE_DAYS`, default 7) or an operator runs `mascope prod
update --confirm`; `mascope prod update --snooze N` postpones it. A failed
  health check alerts and stops without rolling back automatically. Release
  discovery uses the public GitHub API over plain HTTPS, so no token is needed.
  `tooling/ubuntu.sh` installs the systemd units (the update timer left disabled
  until you opt in), and `docs/maintaining.md` is the operator runbook covering
  provisioning, updates, backups, and troubleshooting.
- The web UI now survives a full page reload. The active selection chain
  (workspace -> dataset -> batch -> sample -> collection -> ion) is persisted to
  browser storage and restored on load, so a reload - whether from an
  auto-update restarting the backend, a transient network failure, or pressing
  F5 - lands you back where you were instead of near the top of the navigation.
- You can now share a link to a specific view. A "Copy link to this view" action
  in the toolbar copies a URL that reopens Mascope at your current selection
  (workspace -> dataset -> batch -> sample, plus the focused peak or match ion);
  opening the link restores that view for the recipient, provided they can access
  the same data. The address bar stays clean during normal use - sharing is
  explicit - and if part of a shared view can't be opened (for example no access
  to a workspace), the app opens as much as it can and says what it could not.
  When a newer build has been deployed, a dismissible banner offers to reload.

### Changed

- SDK (`mascope-sdk` 2026.7.7): the `load_peaks` / `load_peak_timeseries`
  `batches` and `samples` filters now treat a string as a case-insensitive
  **literal substring** instead of a regex, so values with metacharacters (e.g.
  `"Sample (A)"`) match literally. Pass `exact=True` to match a whole name, or a
  compiled `re.Pattern` (e.g. `re.compile("2025|2026", re.IGNORECASE)`) to filter
  by regex. Callers relying on regex/alternation in a plain string must switch to
  a compiled pattern. The dead `**kwargs` on `MascopeClient.load_peaks` /
  `load_peak_timeseries` was removed, so an unknown keyword such as `batch=...`
  (singular) now raises `TypeError` instead of being silently ignored.

### Fixed

- SDK (`mascope-sdk` 2026.7.7): `POST` requests now send their body as
  `application/json`. Previously the body was serialized with
  `data=json.dumps(...)` and no `Content-Type` header, so the backend received it
  as opaque bytes and rejected every SDK `POST` carrying a body with a 422
  validation error (surfaced by `load_peak_timeseries` on
  `POST /api/samples/{id}/peaks/timeseries`).

## [v1.2.0] - 2026.07.07

### Changed

- The batch overview chart loads its per-sample datapoints through a new columnar endpoint (`POST /api/match/records/ion/series`) that sends each ion's metadata once with parallel per-sample value arrays, scoped by batch ID instead of an explicit list of every sample ID. On a 5,000-sample batch this cuts a full large-collection chart load from minutes of ~25 MB chunk responses to seconds, and the chart no longer rebuilds every Plotly trace from deep clones when toggling the average/sum scale.
- The spectrum, match-spectra and match-timeseries charts no longer deep-clone every Plotly trace when the intensity scale is toggled; they build shallow copies that share the unchanged data arrays. Noticeable on long acquisitions (thousands of scans per trace).
- API responses now carry a `Server-Timing` header and request logs include `duration_ms`, so slow endpoints are visible in browser devtools and server logs without extra tooling.

### Added

- The Mascope CLI is now a standalone PyPI package: `pip install mascope-cli`
  on a machine with Docker, then `mascope init` (creates a runtime home with
  editable config, compose files and generated secrets), `mascope cert gen`
  and `mascope prod up` bring up a deployment — no source checkout needed.
  Importing the CLI is side-effect free, `mascope --help` works before any
  environment exists, and commands without a configured home fail with a
  pointer to `mascope init` instead of a traceback. The standalone install
  ships the operator surface (`init`, `prod`, `env`, `demo`, `logs`, `cert`);
  developer commands (`dev`, `test`, `agent`, `backend`) remain available in
  the monorepo checkout, which is unchanged. The shared runtime library is
  published alongside as `mascope-runtime`. A hermetic CLI test suite and a
  packaging smoke test (wheel installed into an isolated environment) run in
  CI on every PR. Without a `MASCOPE_VERSION` pin, a pip-installed CLI
  deploys the `latest` release images.
- `mascope prod update`: update a deployment in one step — pulls the target
  release images (`--version vX.Y.Z`, or `latest` without a pin), restarts
  the stack with them, and shows container status. Database migrations run
  automatically on startup, preceded by a pre-migration dump; a failed pull
  aborts before the running stack is touched.

- Frontend unit test layer (Vitest): fast, backend-free tests covering formatters, chemistry helpers, batch import validation and API utilities. Run with `npm run test:unit` or `mascope test run frontend`.
- Hermetic end-to-end test suite (Playwright) that runs against the demo stack with API-seeded state, covering login, the app shell, and dataset / batch / target collection management. Both frontend suites now run in CI on every PR, with traces and reports uploaded on failure.
- SDK contract tests: `MascopeClient` is exercised end-to-end against the demo
  stack (workspace resolution, dataset/batch/sample listings, matched peak
  retrieval), doubling as a breaking-change detector for the public REST API.
  They run in CI inside the demo-stack e2e job and locally with
  `MASCOPE_SDK_CONTRACT=1 uv run pytest libraries/sdk/tests/`.
- Upload-to-browse e2e test: a real demo raw file is uploaded through the web
  UI (Uppy/tus), the file-converter runs the real conversion -> peak detection
  -> matching pipeline, and the result must appear in the Raw files browser.
  Unit tests for the converter's building blocks: the peak-detection
  concurrency guard, the upload-context registry whose filename normalization
  decides whether an uploaded file is "registered", and the filestream watcher
  that must queue a file only once it has stopped growing.
- Golden-dataset reproducibility test: the demo bundle's raw files are ingested
  through the real upload -> convert -> match pipeline and the produced peaks
  must reproduce the bundle's golden outputs within the manifest tolerances
  (sub-0.1 ppm m/z). The demo stack gained a rebuild mode
  (`MASCOPE_DEMO_REBUILD=1`) that restores only the reference seed so ingestion
  starts from scratch; CI runs the test nightly and on manual dispatch
  (`.github/workflows/reproducibility.yaml`).
- The `libraries/` test suites (chem, file, match, molmass, signal, thermo, tools)
  now run in CI on every PR; previously they only ran when invoked locally.
- Frontend unit tests for the notification hub (process tracking, badges,
  watcher dispatch, log retention) and the spreadsheet-paste table parser.
- Unit tests for the core matching pipeline: the isotope-to-peak assignment
  rules (closest-in-window, per-ion peak uniqueness, abundance priority, m/z
  ordering) and the match statistics (abundance/mz error and score formulas)
  in `mascope_match`, plus the ion -> compound -> collection/sample aggregation
  rules in the backend match controllers.
- Releases are gated on a smoke test (`tooling/smoke-test.sh`): the demo stack is booted from the freshly built images and must serve the frontend, authenticate the demo login and answer seeded API reads before any image is pushed or tagged `latest`. The script also works against any running deployment.

### Changed

- Documented the test layers in the developer guide and added a repository `CLAUDE.md` runbook for coding agents.
- The matching pipeline is substantially faster: match isotopes are bulk-inserted, aggregation runs once per batch instead of per sample, the row-wise pandas hot paths are vectorized, and candidate peaks are found with binary-search windows instead of dense difference matrices. Behaviour is preserved; the profiled bottleneck (database round-trips and row-wise pandas, ~90% of match time) is what was cut.
- Chemical-formula handling (formula parsing, ion arithmetic, isotope prediction, and the labelled `^N` custom element) is consolidated into `mascope_tools.composition`, and the vendored `mascope_molmass` fork is retired (net -7.2k lines).

### Removed

- The unmaintained instrument-bound Playwright suite. Its batch, dataset and target collection scenarios now live in the hermetic e2e suite; the truly instrument-dependent specs (sample processing, Orbitrap acquisition) were dropped and remain available in git history.
- The vendored `mascope_molmass` fork; its only unique capability (the labelled `^N` custom element) now lives in `mascope_tools.composition`.

### Fixed

- `mascope prod` compose commands (`build`, `up`, ...) now exit with docker
  compose's exit code instead of always reporting success. CI builds release
  images via `mascope prod build` and trusts its exit status, so a swallowed
  build failure previously let jobs continue against stale images.
- Web UI file uploads work again on deployments served from a non-standard
  port (e.g. the demo stack on `:8080`). nginx forwarded `X-Forwarded-Host`
  without the port, the tus upload endpoint built its upload URL from it, and
  every upload chunk was then sent to port 80 and refused. Found by the new
  upload e2e test.
- Frontend linting works again: migrated to the ESLint 9 flat config format (the legacy config had been silently ignored). The revived linter surfaced dormant chart bugs that are now fixed: the batch overview chart's log-scale zoom reset never fired, and two match spectra comparisons were always false.
- The dashboard no longer renders a duplicate `id="app"` element inside the Vue mount point.
- The axios error handlers no longer throw a `TypeError` (masking the real error) when a request fails before a response exists, e.g. a request-setup or network failure; the request/response `config` and body are now guarded before destructuring.

### Security

- API error responses no longer include Python tracebacks, internal filesystem paths, or raw messages of unexpected exceptions (including `AttributeError` and `RuntimeError`, which previously echoed their raw message). Clients receive the user-facing message plus an opaque `error_id`; the full traceback is logged server-side under the same `error_id` for correlation. The same applies to error payloads emitted over Socket.IO notifications.
- Request validation errors no longer echo the raw request body (which can contain credentials) back to the client, and the offending input values are now kept out of the server logs as well (the validation error is logged without its traceback, whose final line rendered the raw input).
- After a batch rematch, an open sample's peak list now refreshes its match/formula annotations. The batch aggregation path emitted only a batch-level event and skipped the per-sample `peak_reload`, so peak annotations went stale until a manual reload.
- The batch overview chart no longer leaks a socket listener on every mount: the match-event handlers are now removed on unmount (they were registered as inline callbacks that `socket.off` could not match by identity).
- Invalid target-compound formulas are now handled safely. Since the replacement parser silently skips characters it does not recognise, a formula that is garbage, a leftover numeric mass, or an unknown custom element previously produced bogus adduct-only ions or an unhandled 500 during isotope prediction; such compounds are now skipped with a warning. The batch match endpoint rejects bare numeric masses like single-compound creation does, and the valid formula `NaN` (sodium nitride) is no longer misclassified as a numeric mass.

## 2026.07.07

### Fixed

- The batch overview no longer times out when loading a large target collection on a large batch (#1584). The batch-level match ion aggregation ranked every match row of every sample in the batch before keeping the best row per ion; it now probes the best in-batch match per requested ion via a new `match_ion (target_ion_id, match_score)` index, so its cost scales with the collection instead of the batch's match volume. Measured on a 5,103-sample batch with a 3,000-ion collection: 13-21 s -> 0.3-1.3 s. Requires a database migration (`alembic upgrade head`).

### Changed

- nginx now serves JSON, JavaScript and CSS responses gzip-compressed (#1585). The batch overview's chart data chunks shrink from ~25 MB to ~1.6 MB on the wire for a 5,000-sample batch; uploads and raw-file downloads are unaffected.

## [v1.1.1] - 2026.07.03

### Fixed

- Runtime now parses release semver tag correctly, enabling to checkout, pull and run a specific release (e.g. `git checkout v1.1.1`, `mascope prod docker pull`, `mascope prod up`)

## [v1.1.0] - 2026.07.03

### Security

- Authentication endpoints (login, first-owner registration, credential change) are now rate-limited per client IP, backed by Redis so limits hold across all workers. This blunts password brute-forcing and credential stuffing.
- New and changed passwords must be at least 12 characters and may not contain the account's email or username. The web UI validates the same policy inline so users get immediate feedback.
- The web session lifetime (auth cookie / JWT) is reduced from 360 days to 7 days, bounding how long a stolen token stays valid.
- The server now warns at startup if the JWT signing secret is shorter than the 32-byte minimum recommended for HS256.
- The backend API is no longer published to a host port. nginx reaches it over the internal Docker network, so the plaintext HTTP API is no longer exposed on a host interface where it could bypass the frontend's TLS termination.
- nginx now sends `Strict-Transport-Security` (HTTPS only), `X-Content-Type-Options`, `X-Frame-Options`, and `Referrer-Policy`, and no longer sends a wildcard `Access-Control-Allow-Origin` (the frontend and API share an origin).
- The authentication cookie's `SameSite` policy is set explicitly (`lax`) rather than relying on the library default.

### Fixed

- The file-converter service now connects to the backend over the websocket transport only. With a multi-worker backend it previously failed to establish its Socket.IO session (the polling handshake was load-balanced across workers), resulting in intermittent errors.
- Version tags now use a stable 7-character commit hash, so the image tag a deploy derives matches the one CI published. A full clone previously abbreviated the hash to a longer length than CI's shallow clone, so `mascope prod docker pull` failed with `manifest unknown`.
- Production `docker pull`/`up` now deploy `latest` (or a pinned release / semver tag at HEAD) independent of the checked-out branch, instead of a branch-derived tag that is never published. Local `prod build`/`up --build` still tag and display the current branch's version.

## 2026.07.02

### Added

- Version-pinned releases: a deployment can pin `MASCOPE_VERSION` to a release, and the web UI reports the running version.
- Citation metadata (`CITATION.cff`) and a software DOI for archived releases.
- Community health documents: contributing guide, code of conduct, and security policy.
- SDK example notebooks `06-08`, SDK version `2026.7.2`.

### Changed

- Rewrote the hosting documentation into a step-by-step production deploy and update guide.
- Removed the redundant release compose stack; local trials now use the demo stack.
- Updated backend dependencies, including a `python-socketio` security update.

### Fixed

- Corrected the demo quickstart download URL after the `develop` branch was retired.
- Fixed default values in the instrument parameter test.
- Fixed the Ubuntu installation script `tooling/ubuntu.sh` to work on Ubuntu >= 26.
- Run tests on PR to `master`, make workflow permissions read-only explicitly.

## [v1.0.0] - 2026.06.29

- First public release

[Unreleased]: https://github.com/ultra-trace-systems/mascope/compare/v1.3.2...master
[v1.0.0]: https://github.com/ultra-trace-systems/mascope/releases/tag/v1.0.0
[v1.1.0]: https://github.com/ultra-trace-systems/mascope/releases/tag/v1.1.0
[v1.1.1]: https://github.com/ultra-trace-systems/mascope/releases/tag/v1.1.1
[v1.2.0]: https://github.com/ultra-trace-systems/mascope/releases/tag/v1.2.0
[v1.3.0]: https://github.com/ultra-trace-systems/mascope/releases/tag/v1.3.0
[v1.3.1]: https://github.com/ultra-trace-systems/mascope/releases/tag/v1.3.1
[v1.3.2]: https://github.com/ultra-trace-systems/mascope/releases/tag/v1.3.2
