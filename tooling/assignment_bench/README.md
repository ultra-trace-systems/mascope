# The assignment bench

One persistent Mascope instance, env `bench`, that holds fixed sample sets,
so that both assignment engines can be run on the same data on demand. The
design is `docs/dev/assignment_bench.md` (milestone 6 of the assignment
quality plan). This folder has `bench init`, the instance built from a
sets manifest; `bench reference`, the reference engine at a pinned release
published into it; `bench run`, a ref's in-app engine on the sets beside
that reference, with the plan's card and its diff against develop; and
`bench run --post`, the card posted on a pull request. A nightly user unit
makes develop's baseline card. `bench review` turns the engines'
disagreements into verdicts for the confidence curve (step 4.3 of the
plan).

## Commands

Run them from a checkout, with the dev stack up (`mascope dev up`):

```sh
uv run python tooling/assignment_bench/bench.py init tooling/assignment_bench/manifests/demo.json
uv run python tooling/assignment_bench/bench.py reference --pin v0.9.0
uv run python tooling/assignment_bench/bench.py run origin/develop --baseline
uv run python tooling/assignment_bench/bench.py run <your branch> --baseline
uv run python tooling/assignment_bench/bench.py run <your branch> --post <pr>
uv run python tooling/assignment_bench/bench.py run <your branch> --post <pr> --fresh
uv run python tooling/assignment_bench/bench.py run <your branch> --post <pr> --check
uv run python tooling/assignment_bench/bench.py run <your branch> --batch --sets Db
uv run python tooling/assignment_bench/bench.py run <your branch> --sets truth
uv run python tooling/assignment_bench/bench.py run <your branch> --post <pr> --config '{"stage_b_confidence": true}'
uv run python tooling/assignment_bench/bench.py post <your branch> --pr <pr>
uv run python tooling/assignment_bench/bench.py review
uv run python tooling/assignment_bench/bench.py review --record <sheet> --recalibrate
uv run python tooling/assignment_bench/bench.py status
uv run python tooling/assignment_bench/bench.py inspect
uv run python tooling/assignment_bench/bench.py mass-scatter
uv run python tooling/assignment_bench/bench.py hydrates
uv run python tooling/assignment_bench/bench.py base-peak
```

- **`init <manifest> [--ref REF]`** builds the instance, or brings it up to
  the manifest. In order:
  1. It binds env `bench` to a free instance slot in the runtime home's
     registry (`mascope instance list` shows it).
  2. It checks `REF` (default `develop`) out into the bench's own worktree.
     It starts that worktree's backend and file converter on the slot, as
     `mascope dev run --instance` does.
  3. It seeds each set's ionization mode, the mode's calibration and
     diagnostic collections, and the set's own collections through the API.
     It creates the swap-adduct arm's `[M+Cl]-` mechanism row (negative
     polarity) when the instance holds none ("The swap-adduct arm's
     chloride row", below). It loads the reference lists with
     `mascope reference seed`.
  4. It uploads every file the instance does not hold yet, through the
     resumable upload route, as the File Agent does. Each file goes with its
     SHA-256, which is how a sample file is found again. An upload is tried
     again only on a 503, which the server answers until a file converter
     connects, or a dropped connection. A refused token, name or hash is
     reported at once.
  5. It waits for the pipeline, then checks every sample. A sample must
     have resolved its set's mode and have peaks, and its file must have
     finished processing.

  It writes each sample's id under its set's name in `state.json`, with the
  commit of the build that ingested it, and stops the backend. The database
  and the filestore stay. `init` names every sample that failed a check and
  exits 1. A peak count the API would not give is named as such, not as a
  sample without peaks. A fresh instance has no
  ionization modes of its own, so a set whose mode did not load shows up
  here as samples that resolved none.
- **A second `init` over the same manifest does nothing** and starts
  nothing. A manifest that grew gets only its new files. A later `init`
  uploads again a file that never reached the instance, and checks again
  one that came in with a problem. A manifest that changed only how its
  sets are read (a label, profile, class or window) is recorded in the
  state with nothing started. One that dropped a set or a file, or changed
  the mode of a set already ingested, is refused: the instance cannot
  forget what it holds.
- **`init --rebuild`** drops the env's database and filestore, then builds
  again.
- **The swap-adduct arm's chloride row.** The arm (`--decoys`, step 5 of a
  run) searches each channel of a sample's mode through one wrong adduct,
  taken in the order of `DECOY_ADDUCTS` in the backend's
  `peak_assignments/decoy.py`: `[M+Cl]-`, `[M+I]-`, `[M+Br]-` on a negative
  source. It skips any the instance has no mechanism row for, and no shipped
  mode has chloride. Without the row a nitrate set's two channels were
  searched through iodide and bromide. Those differ by 47.9861 Da, 1.4 mDa
  from O3, so two ions one oxidation step apart read as one wrong neutral
  seen in two channels (mascope#3865). So the bench creates the `[M+Cl]-`
  row through `/api/ionization_mechanisms`, after the seeds, and records its
  id under `seeded.mechanisms` in `state.json`. A row the instance holds
  already, in either spelling, is recorded and not made again. `init` makes
  it once: on a new bench at its first `init`, and on a bench built before
  it at its next `init`. Every `run` asks the server for it when it
  connects, whatever `state.json` records, and makes it when it is gone. A
  run's restore point is taken before it connects, so the cleanup's restore
  drops a row the run made; the next run makes it again. A run whose row
  the server refuses stops with exit 2. Only this row: a positive row would move the positive sets.
  With it, a nitrate set searches `[M+NO3]-` through `[M+Cl]-` and `[M-H]-`
  through `[M+I]-`, and the bromide set searches `[M+Br]-` through
  `[M+Cl]-` and `[M-H]-` through `[M+I]-`.
- **`init` touches only the bench's own env.** Before it drops or binds
  anything, it checks the env: either the registry binds it to the bench's
  worktree, or nothing of it exists yet (no binding, no database, no env
  folder). Any other env belongs to another instance, and `init` refuses
  it.
- **`reference --pin vX.Y.Z`** puts the reference engine, peaky, at a
  release tag beside the in-app runs; its section below has the detail.
  **`reference --pin vX.Y.Z --settings FILE`** runs it as its owner does,
  one `peaky batch` per batch of a set with the file's switches, and
  publishes its levels.
- **`run <ref>`** runs a ref's in-app engine on the sets and writes the
  card; **`baseline`** shows develop's rolling baseline card. Their section
  below has the detail. A head whose engine inputs a complete card was
  already made of gets that card in seconds, with no run; **`run <ref>
  --fresh`** runs regardless, and **`run <ref> --check`** only says whether
  the head has such a card ("A card without a run", below). **`run <ref>
  --batch`** adds the batch arm: each set's batch assigned by a pass of the
  batch stages, and the samples carded again as the batch left them, beside
  the control ("The batch arm", below). **`run <ref> --config <json>`**
  (or `--config-file <path>`) asks every in-app run with that run config
  instead of the engine's defaults ("A run config", below). **`run <ref>
  --sets truth`** reads every truth set, which the default card leaves out
  ("Truth sets", below). **`run <ref> --post <pr>`** also posts the card on
  a pull request; "Asking for a card on a PR" below. **`post <ref> --pr
  <pr>`** posts a card a run already made, running nothing; the same
  section.
- **`review`** writes the engines' top tier disagreements to a sheet for
  a person to fill with verdicts; **`review --record`** posts them. Its
  section below has the detail.
- **`status`** prints the env and slot, the build the last `init` started,
  every set with its sample counts, the builds that ingested it and the
  distinct formulas of its authors' list where it has one, the
  reference pin with peaky's version string and the `mascope-tools` it
  scored with, develop's baseline card, and the last five cards with their
  ref, commit, verdict, engine digest, and whether each was run or reused
  from another card (`reused <card>`), and `with a run config` for one
  made with `--config`. It needs no runtime home.
- **`inspect`** looks inside the bench without changing it: the runs by
  status, the newest card's runs, the tables' sizes, the schema's revision,
  the env's settings and its filestore. It reads the database in read-only
  sessions, takes no lock, and prints sets by letter and no other name;
  "Looking inside the bench" below.
- **`mass-scatter [--card PATH]`** reads the committed rows of a card's
  in-app runs, develop's rolling baseline when no card is named, and prints
  how far their mass errors sit from their run's centre in units of the width
  they were scored at; "The mass scatter of a card's rows" below. It reads as
  `inspect` does.
- **`hydrates [--card PATH]`** counts the same card's unexplained peaks one and
  two waters from a committed ion, against the count by chance; "Unexplained
  peaks a water away" below. It reads as `inspect` does.
- **`base-peak [--card PATH] [--more FILE]`** reads the same card's peak lists
  for what the limits set against the brightest peak let through where a scan
  starts above the reagent ion; "Limits set against the base peak" below. It
  reads as `inspect` does.
- `--checkout DIR` names a `corpus checkout` for a manifest that names
  corpus objects. `--keep-running` leaves the backend up. `--wait` queues
  behind the bench commands that hold the lock or wait for it ("One run at
  a time", below). `--home` and `--env` put the bench elsewhere, for a
  second bench on one box.

`init` takes the runtime home it finds (`MASCOPE_PATH`) and that home's
slot registry, so the same command builds a bench on any dev stack. The
demo manifest needs nothing but the demo bundle, which `init` fetches when
it is not cached. That makes it the set a CI run can build too.

## The reference at a pin

`bench reference --pin vX.Y.Z` reads the reference at a tagged release,
never at a branch or a pre-release (decision 29 of the assignment quality
plan). One pre-release is accepted by name, `v0.11.0b1`, the state peaky was
handed over at (`NAMED_PRERELEASES` in `reference.py`). In order:

1. It clones peaky into the bench's home the first time (`--peaky-url`
   names another source) and fetches its tags.
2. It exports the tag's tree and installs it with
   `uv tool install --python 3.12` into a tool environment of the bench's
   own (`reference/tools`, with `UV_TOOL_DIR` and `UV_TOOL_BIN_DIR` pointed
   there). The install is locked: the tag's own `uv.lock` is exported
   (`uv export --frozen --no-dev --no-hashes --no-emit-workspace`) and
   passed as `--constraints`, so every dependency, `mascope-tools` and
   `mascope-sdk` included, is the version the release was cut and tested
   with, not the newest in peaky's ranges. A tag whose tree has no
   `uv.lock` is refused; nothing falls back to resolving afresh.
   `reference/installed.json` records that the install was locked and the
   lock's sha256. A pin installed before, locked, is reused. One recorded
   without that mark (made before installs were locked) is installed
   again. `--reinstall` installs the pin again from the same lock, which
   reproduces the same environment.
3. It asks that peaky for its version string, the `mascope-tools` version
   it scores with, and which of the sets' profiles it knows.
4. When it has samples to run, it checks out the ref `init` built from
   (develop by default) at its head, since a `bench run` leaves no build
   behind, and brings the database to that head, refusing a ref older than
   the database as `run` does. It starts that backend with peak assignment
   switched on, which the import route needs, and writes `bench.env` afresh.
5. For every sample of every set it runs `peaky assign` with the set's
   profile, and with `--ppm` and `--search-ppm` from the set's window when
   the manifest names one. It then runs `peaky publish` with that version
   string. The run lands under the engine badge `peaky`. Peaky's batch
   command picks its own samples, so each sample runs alone. A per-sample
   publish carries every role and peaky's own tier on each row.
6. It stops the backend.

peaky runs with only the bench's URL and token: the caller's own
`MASCOPE_*` variables are dropped, and `HOME` is the bench's, so a sourced
testbed env cannot send it elsewhere. `--jobs N` runs N samples at once
(default 2), and `--set NAME` limits a call to the sets named.

**What is cached.** A published sample is kept by pin, set, sample and
`mascope-tools` version, and by the profile and window it ran with. A
second call at the same pin publishes nothing and starts nothing. A set
whose profile or window the manifest changed (`init` records both) runs
again. A new pin, another `mascope-tools`, or another lock (an install
made before installs were locked has none) starts a new reference block
and publishes every set again, also when it goes back to an earlier pin.
`status` shows the pin's `mascope-tools` and the first 12 characters of
its lock's digest, or `not locked`. The call then lists the sets whose reference
changed since the previous pin, sample by sample: the peak, role,
formula, adduct and tier of each ledger row, compared as a digest. A set
with no sample published at both pins is listed as not compared. That
list is the first reading of a peaky release's boundary review (step
5.1). A sample that failed is named, kept with its error, and run again
by the next call. A publish that broke off resumes: its import id is
derived from the block, the set, the sample, the profile, the window and
the ledger.

**What is reported.** A set whose profile the pinned peaky does not know
is named as not run, in the output and by `status`. So is a sample `init`
left with a problem. Either makes the call exit 1, as a failed sample does.

## The reference as its owner runs it (`--settings`)

`bench reference --pin vX.Y.Z --settings FILE` runs peaky the way its owner
ran the hand-over's final run (MAS-1630): `peaky batch`, once for each
batch a set's samples sit in, with the switches a settings file names. Peaky states a level only in a batch's
merge step, so this is the mode whose rows carry one; on a TOF it states
none without the batch's fitted axis. The per-sample mode above stays as it
is, a regression guard on formula, role and tier.

The settings file is JSON, and it stays in the bench's private manifest
folder, never in the repository: a run's switches can name a site.

```json
{
  "schema": "mascope-bench-reference-settings/1",
  "name": "final-run",
  "universe": {"version": "2026.11.1", "sha256": "<lock.json's sha256>"},
  "args": ["--list-roles", "off", "--level-options", "rule=universe,...", "--episodes"],
  "classes": {"orbitrap": ["--iso-merge"], "tof": ["--iso-absence-reagent-line", "on"]},
  "sets": {"Nc": ["--context", "clean-chamber", "--lists", "<list id>"]},
  "env": {"PEAKY_HC0_VK": "1"},
  "about": "where these switches come from"
}
```

- **`args`** are every set's switches, **`classes`** add the instrument
  class's, **`sets`** a set's own, in that order: a later switch wins, as
  on peaky's command line. The switches the bench sets itself (`--batch`,
  `--dataset`, `--reagent`, `--universe`, `--out-dir`, `--jobs`,
  `--progress`, `--no-progress`, `--no-report`) are refused.
- **A reference list unlocked by a name does not reach the bench.** Peaky
  turns on a chemistry's list when one of its keywords is in the batch's
  or the dataset's name (`reflists.resolve_context_tags`), and the bench
  passes ids, which unlock nothing. A set whose owner's run unlocked a list
  that way names it in its `sets` entry (`--lists <id>`). The run's
  `reflists_context` (in its `batch_summary.json`) says how each list came
  on: the owner's by a keyword, the bench's `explicit (--lists)`. Only
  that text differs; the list feeds the selection prior, the rescue and
  the levels the same either way.
- **`env`** sets `PEAKY_*` variables. The caller's own `PEAKY_*`
  variables are dropped, so the run reads the file's switches and no
  others. Anything but a `PEAKY_*` name is refused. Any other key, such as
  `about`, is a note nothing reads.
- **`universe`** is the name universe the levels read: its version, or the
  version and its `lock.json`'s sha256. It must be installed in the
  reference's peaky home (`reference/home/.local/share/peaky/universe/`,
  or `PEAKY_UNIVERSE_DIR` from `env`), with `peaky universe install <dir>`
  and that `HOME`. One not installed is refused rather than run without: a
  run without it evaluates no 3c. So is one whose lock is not the pinned
  digest.

For each set the call:

1. Takes the batches the set's samples sit in. The server makes the
   batches when `init` uploads, and may split a set by day, so a set can
   sit in several: each is run, as the owner runs each batch. Every one of
   them must hold the set's samples alone, since `peaky batch` reads every
   sample of the batch it is given; a set with a batch that holds another
   sample, or with a sample in no batch, is named as not run. So is a set
   with a sample `init` left with a problem.
2. Runs `peaky batch --batch <id> --dataset <its dataset> --reagent
   <profile> --universe <version> --jobs N --no-progress --no-report` with
   the file's switches, for each of those batches, into
   `reference/runs/<pin>/batch/<set>/<batch id>/`. Sets run one at a time,
   and a set's batches one after another; `--jobs` is peaky's own, its
   samples side by side. The set's window (`--ppm`) is the per-sample
   mode's: the batch takes none.
3. Projects the merged rows onto the samples the batch assigned
   (`project` in `reference.py`). Peaky writes a ledger per sample it
   assigned and one merged ledger, whose rows carry the batch's formula,
   tier and level and name the samples they were merged from. The merge
   can vote another reading of a peak than a sample's own, so each merged
   row lands, in every sample it names, on that sample's M0 row of the
   same reading; else of the same ion; else on its nearest M0 row within
   the run's merge tolerance (`tol_ppm` of its summary). The row takes the
   merged row's columns but the peak's own m/z and intensity. When the
   merged reading is not the sample's own, the row drops what the sample
   said of its own reading: its scores, confidence, method, commentary and
   the rest of what peaky resets with a reading. Its m/z error
   (`ppm_error`, published as the run's mass error) is computed again for
   the merged ion, with peaky's own mass of that ion as another ledger of
   the run writes it, and left blank when none does. Its target match
   stays only when the target is that ion. Its isotopologue rows follow,
   as peaky keeps them in its own ledger: renamed for the merged reading
   when the ion is unchanged, and written as unexplained when it is not,
   since their fit was scored for the old ion. A row keeps its own
   runner-up readings (`alternatives`, the list publish reads); the merged
   row's column of that name is the vote's text, which publish cannot
   read. An M0 row no merged row lands on is a reading the batch did not
   keep: it is written as unexplained, with its isotopologue rows, and
   drops its reading and target the same way. The counts are kept per batch under `projection` in the state:
   merged rows, placings, placings with no peak, M0 rows dropped.
4. Publishes each projected ledger with `peaky publish`, the batch's run
   record as the run's config. A sample the batch did not assign gets no
   run: it is kept as `left_out`, and a card leaves it out as
   `no_reference` with that reason.

**What is cached.** The batch mode's block is keyed by the pin, the
`mascope-tools` version and the lock, as the per-sample one is, and by the
settings file's sha256 and the universe's version and lock digest: another
file or another universe is another reference, and every set is published
again. A set runs again alone when its switches, its profile or its
samples changed. Switching between the two modes starts a new block too,
and the card always reads the block published last. Each mode compares
with the last block of its own mode (`history` in the state), so a batch
block between two per-sample ones does not break the per-sample guard's
comparison. The batch digest of a sample adds the level to the per-sample
one's columns.

**What the card says.** A card read against a batch block names it on its
first line: the settings file's first 12 characters of sha256, and the
universe's version and lock. The file's name stays in the private state.
`status` prints the same, with the file's name, and the samples no batch
assigned.

## A ref's run and its card

`bench run <ref>` judges a ref the way the plan judges a step: its in-app
engine on every bench set, the pinned reference beside it, the plan's card,
and with `--baseline` the diff against develop's last card. It runs on this
box in the caller's own session, one run at a time. In order:

1. **The build.** It checks `<ref>` out into the bench's worktree,
   `origin/<ref>` first, then a local ref or a commit. It runs
   `uv sync --frozen`, so the ref's own lock is used as it is.
2. **The database.** It reads the bench database's alembic revision and
   the ref's own migrations. A ref that does not know the database's
   revision is refused, with the revision named: a later build migrated the
   database, and alembic cannot go back on a ref that lacks it. Otherwise it
   migrates the database to the ref's head with `mascope dev migrate
   upgrade`, which keeps a dump from before. For a ref whose head is not on
   develop, it first takes a dump of its own, the restore point, and fails
   the run if it cannot ("After a branch with a migration of its own").
3. **The backend.** It starts the ref's backend and file converter on the
   bench slot, with peak assignment on, and signs in. The backend has
   `--workers N` uvicorn workers (default 8), where the dev defaults have
   one: an engine run is CPU-bound in its worker. The bench writes the count into the env's own config layer,
   `dev.mascope.toml` in the env's folder, which every ref reads over its
   dev defaults, and removes that file again for one worker. A file there
   that the bench did not write is left as it is.
4. **The reference.** A sample whose newest completed `peaky` run is not
   the one `bench reference` published at the pin is not read. Nor is one
   with no reference run at the pin, or one `init` left with a problem. The
   card would read such a sample against another reference, or by the
   intrinsic metrics alone.
5. **The engine.** It runs the in-app engine on every other sample, as an
   assign request with no config: the engine's own defaults, as the gate's
   runs had; with `--config`, that run config ("A run config", below).
   `--jobs N` samples run at once (default 8). With `--decoys` each
   sample's decoy arms follow its run, made against it as their control
   (step 5.2): 9 ppm either way and the swapped adducts on an Orbitrap set,
   0.35 Da and the swapped adducts on a TOF set. An arm the server refuses,
   a shift inside the sample's window for one, is counted as refused, not as
   a failure. It waits for every run. With `--batch` the set's batch arm
   follows ("The batch arm", below).
6. **The time budget.** Each set has `--budget-min` minutes (default 120, and
   720 for a truth set) for its runs. A set that runs out is left off the card whole, so a diff
   never compares half a set. The runs it left behind are released when the
   backend next starts. A Ctrl-C, or a job that breaks on any sample, the
   first or one behind a run still going, stops the runs in flight from
   being waited on at their next poll: no arm is asked for after it, the
   samples still queued launch no run, and the cleanup follows within
   one poll (10 s), or within a request's 2-minute timeout should the
   server hang.
   - **A server that fails a request.** An assign request the server does
     not answer, or answers 5xx, is sent again: 6 tries in all, 10 s apart,
     about a minute. What refuses a request here, Postgres out of
     connections or a backend restarting, passes in seconds. Then the sample
     is left out as `failed` at once. A 4xx is not sent again: the sample is
     refused, `ineligible` for the server's `sample_ineligible`, else
     `failed`. A poll of the sample's runs that gets no answer or a 5xx is a
     missed poll; 6 in a row fail the sample. A 409, another run of the
     sample in flight, is asked again within the run limit.
   - **The run limit.** A run that has not ended `--run-limit-min` minutes
     after its 202 is left out as `stalled`, with the status it was left at,
     and the set goes on without it. The server can leave a run `running`
     for ever: when Postgres refuses a connection the run needs, the call
     that would mark it failed can be refused too (#3607), and only a
     restart of the backend ends it. The default is 20 minutes, and 60 with
     `--decoys`: twice the slowest completed run in the bench's logs on
     2026-11-24, rounded up to 10 minutes. Over 725 sets of every card the
     bench had made, the slowest control run took 9.9 minutes; with the
     decoy arms the logs time a sample's control and its three decoy runs
     together, and the slowest of those took 29.0 minutes, which bounds one
     run of it. A busy sample, a 409, waits for at most the same limit.
     A run that stalled stays in flight on the server, which answers 409
     to every later run of its sample. So once one run of a sample stalls,
     the bench launches nothing more on it: its later decoy arms and its
     run for the batch pass are left `stalled` at once, as `not launched:
     an earlier run of the sample did not end`, and the set keeps its
     budget.
   - **The pass limit.** With `--batch`, a pass of the batch stages that
     has not ended `--pass-limit-min` minutes after the launch that returned
     its run id leaves the set's batch arm off as `stalled`, "the pass of
     its batch did not end", with the status it was left at and its age in
     `run.log`; the control stands. The server can leave a batch run
     `running` for ever, as it can a sample's run: when the database refuses
     the write that would close it (MAS-1278). Waits on a busy batch before
     that launch do not count. The default is 60 minutes: twice the slowest
     completed pass in the bench's cards on 2026-12-08, rounded up to 10
     minutes. Over 89 completed passes of the 15 `--batch` runs the bench
     had made, the slowest took 27.1 minutes. A truth set's one pass has a
     default of its own, 600 minutes ("Truth sets", "What it costs"). The
     set's budget still ends
     the wait when it comes first, as `over_budget`. A stalled pass stays in
     flight on the server, so the run launches nothing more on the set's
     batches; the cleanup stops the backend and puts the database back from
     the restore point, which the batch run's row and its writes predate.
   - **The causes.** A sample left out as `failed` or `stalled` is counted
     in `run.json` by its cause (`sets.<set>.causes`), in words that name no
     sample, run or host: the server's status and message for a request it
     refused (`the assign request answered 500: Database operation
     failed.`), or the status a stalled run was left at. The server's
     message on an unhandled error opens with the request's method and
     path, which name the sample, and ends with a reference new on every
     error: the bench drops both, and writes any other path the message
     holds as `<path>` and the request's sample or batch id as `<id>`.
     Otherwise the scrub would refuse `run.json`, and no two samples would
     share a cause. The console and the PR comment's left-out list say the
     same. The run log names each sample with the whole answer.
7. **The checks.** A sample is read only where its newest completed in-app
   run is the one this run made (with `--batch`, one of the runs the batch
   arm made after it, with the control still listed) and its newest
   reference run is still the pin's. A sample whose run failed or that the server would not assign is
   left out and counted.
8. **The card.** `compare_runs.py --card --gate`, with `--decoy` when the
   arms ran, reads the sets and writes one card per set and one pooled
   (`tooling/assignment_compare/README.md`). It is the comparison tool of
   the checkout `bench.py` runs from, not the ref's. A branch that changed
   the metrics would otherwise judge itself by them. It reads each
   committed row's rule records off its sample's ledger; only a ref from
   before those columns makes it read each row's provenance with a request
   of its own (#3134), which takes far longer ("What it costs", below). The
   reference's level, which the pinned reference states only in each row's
   provenance, is read through that route once per row and kept in the
   home's `reference-levels/`, so only the first card after a new reference
   reads it. Only a read that answered with a level is kept: a row that
   answered with none is asked again by every card
   (`tooling/assignment_compare/README.md`, "The reference's level"). It has no budget, since its time grows with the rows it reads; it writes a
   line per sample, and one that writes nothing for 30 minutes is taken for
   hung and stopped. A set whose manifest names an authors' list (`truth`,
   "The manifest") is read against it too: its column gains the list's
   readings for both engines, which no target gates.
9. **The scrub.** The comparison is given a deny list: every name and id
   the instance holds (its workspaces, datasets, batches, samples, files,
   modes and collections, and its instruments by name, by the names its
   files, datasets and modes gave them, and by serial number), every
   sample's file name and id, the reference's and this run's run ids, and
   the hosts. The ids and the samples' file names are denied whole,
   whatever they are made of. The instance's names go to the comparison as
   names (`--deny-names`), so a name that is a number alone, such as an
   acquisition dataset the app named by its year, denies nothing: denied
   whole, it would refuse every card with a reading of that value. The
   bench then scrubs every file the comparison wrote again with the same
   list, read the same way. A card either refuses is reported, by file, and
   never written.
10. **The cleanup.** It stops the ref's backend, puts the database back
    from the restore point if step 2 took one, and removes the ref's
    worktree, also when a step fails and when the run is stopped ("A run
    that is stopped", below). The instance stays: its env, slot, database
    and filestore.

It exits 0 when the card passes its gate with no sample left out, 1 when
the gate fails or something was left out or a decoy run failed or stalled, and 2 when
no card was written: refused by the scrub, nothing could be read, or a step
could not go on. A run that was stopped exits 128 and the signal: 143 for
SIGTERM, 129 for SIGHUP, which is also what a run whose starter went away
exits, 130 for Ctrl-C.

**The gate against develop.** A card diffed against a card of develop
(`--baseline`, `--post`) is judged against it too: its gate line splits the
misses into the ref's **new** ones, **develop's**, which both cards miss, and
the ones it **fixed** (`tooling/assignment_compare/README.md`, "The gate
against a baseline"). It passes with no new miss, whatever develop misses,
and says how many misses are develop's:

```text
GATE stage3: PASS for this ref - 0 new, 5 develop's (Db G6_assigned 8 (<= 5); ...), 0 fixed
```

A miss both share counts as new when the ref makes it worse by more than the
metric's noise. The noise is measured: two cards of develop at one commit
(2026-11-18, all six sets), and two pairs of cards of a branch at one commit,
read alike on every gated metric of every set. The engine and the card are
deterministic over a fixed database, so the noise is **0 for every metric**
(`noise` in `thresholds.json`), and any move further from a target is the
ref's. Raise it per metric if two cards of one commit ever differ.

A card of develop's head keeps the absolute line, judged on the card alone,
though it is diffed against the last baseline: its misses are develop's own,
so the nightly card still says `FAIL` while develop misses the stage gate.
So does any card with no baseline to read.

**Develop's rolling baseline.** `bench run origin/develop --baseline`
diffs the card against develop's last baseline card, then becomes the
baseline itself. That happens only when the ref is develop's head, the run
read every set on the default card and no truth set, and nothing was left
out. `bench run <branch>
--baseline` diffs against it and leaves it alone. A run of some sets diffs
those sets' columns alone: the baseline's pooled column pools other sets, so
the card names its own as not on the baseline. Without a baseline yet, the
run says so and makes no diff. `bench baseline` prints the baseline, and
`bench baseline <card>` makes an earlier card of develop the baseline. The
card is named by its folder under `cards/`, and its commit must be on
develop. It is held to the rule a run is held to, but for being develop's
head: a gate verdict, every set of the default card the bench holds now on
the card, and nothing left out. The baseline records the sets the card read.

**One run at a time.** A run waits for the bench's lock while another bench
command holds it; `--no-wait` refuses instead. `init`, `reference`,
`review --record` and `baseline <card>` take the same lock, and refuse
unless given `--wait`. The commands that wait take the lock in the order
they asked for it: each takes a numbered ticket in `queue/` of the bench's
home, and only the lowest ticket asks for the lock, so a command that came
later never takes it ahead of one that waits. A command coming to a lock
that is free but has a queue joins the queue too. A waiter says where it
stands, and again each time that changes:

```
waiting for the bench's lock, number 2 in the queue; ahead: run topic-a, pid 4711, since 2026-11-20T11:31:02+02:00 (holds it); run topic-b, pid 4790, waiting since 2026-11-20T11:40:17+02:00
```

A ticket whose command is gone (killed, or its pid given to another
process since) is dropped by the next waiter that looks. The lock file,
`bench.lock`, names the command that holds it while it is held.

**A run that is stopped.** SIGTERM, SIGHUP and Ctrl-C end a run through its
cleanup, not at once: it stops the ref's backend, puts the database back
from the restore point, removes the worktree and frees the lock, as at a
normal end. A run whose starter goes away, a closed tmux window or a
session the budget watchdog ended, notices within five seconds that its
parent process changed, and ends the same way. A signal that comes during
the cleanup waits for it to finish, so a second one cannot leave the
database half restored. The run then writes `run.json` with the verdict
`stopped`, the reason and how far its sets got, records it in the state's
card list, and, with `--post`, adds its failure under the PR's bench
comment ("Asking for a card on a PR"). A console that closed with the
starter does not fail the cleanup: what can no longer be printed is
dropped, and `run.log` keeps every line. A signal that comes once the card
is written lets the run record it first; `bench.py post` then posts it.
The samples a stopped run had already run are not read again by the next
run: every run of a ref off develop puts the database back from its
restore point, which drops them (#3358).

**A backend left on the port.** A run killed outright (SIGKILL, or an
older bench that ended at once on SIGTERM) leaves its backend running and
the bench's port held. The next command that starts a backend, and every
run at its very start, before it checks a build out or touches the
database, looks at who listens on the port. A listener in the process group
of the backend pid the bench recorded (`backend.pid`), running in the
bench's worktree, is that earlier backend: it is stopped with SIGTERM,
waited for up to a minute, then killed, and the run goes on. Any other
listener is refused with exit 2, naming its pid: it is another instance's
on the bench's slot, which the bench does not stop.

**What it costs.** On the agent box, with eight workers and eight samples
at once, the engine took 8 minutes on Db and 9 on Du, the card 4 minutes
over both, and a run about 21 minutes from start to end, at a load average
of about 7 to 8 during the engine (MAS-934). Four workers and four samples
at once took 14 minutes on each set and a run 32 minutes, at a load
average of about 3.5. One worker took 26 and 31 minutes for the runs. A
ref from before the ledger's rule-record columns makes the card read each
row's detail, which took 67 minutes. The reference's level is read the
same way, one request per M0 row: 117,611 reads over the six shared sets,
which took the comparison from 4 to 18 minutes up to 70 to 80 (#4132).
Those levels are kept now, so the first card after a reference is
published pays that once, and every card after it reads none of them. The decoy arms run three more engine
runs per Orbitrap sample. A card reused from an earlier run of the same
engine inputs takes seconds and holds nothing up ("A card without a run").

**What a run writes**, in `cards/<ref>/<timestamp>/` of the bench's home
(`origin/develop` is `origin-develop`):

| file | what | leaves the box |
|---|---|---|
| `card.md`, `card.json`, `card_<set>.md`, `card_<set>.json` | the card (`tooling/assignment_compare/README.md`, "What the card writes") | yes, scrubbed |
| `diff.md`, `diff.json` | with `--baseline`: the readings that moved since develop's baseline, and which card that was; with the decoy arms, each arm's rows per set and tier, was, now and the change, as counts (`decoy_tiers`) | yes, scrubbed |
| `run.json` | the run: the ref and its commit, develop's head, the migration, the engine digest and its parts (`engine`), the pin, per set the samples read and left out by reason, the causes of those failed or stalled (`causes`, only on a set that has any), the minutes it took and each decoy arm's outcomes, the verdict, the baseline, whether it became the baseline, and for a reused card the card it reuses (`reused`). With `--config`: `config`, the run config asked for. With `--batch`: `batch`, the dump's and the restore's seconds under `migration`, and per set its arm (`sets.<set>.batch`, "The batch arm") | yes, scrubbed |
| `run.log` | every step, and each sample by id with what became of its runs and why | no: it names samples |
| `work/` | the comparison's input: the sets with their sample ids and file names (`sets.json`), the ids to deny (`deny.txt`) and the instance's names (`deny-names.txt`) | no |

The console says what each step did by set and count, then prints the card,
the gate line and the diff line. It names no sample: those are in
`run.log`. Paste the card or the diff, never `run.log`.

**After a branch with a migration of its own.** Benching such a branch
moves the bench database to the branch's revision, which develop does not
know: develop would be refused by the rule above until that migration
lands, and for good when a rebase gives it a new revision (#3171). So a run
of a ref whose head is not on develop dumps the database before it
migrates, and puts it back from that dump once the ref's backend has
stopped. The database is then where it was before the run, at develop's
revision. The ref's own runs go with it, which no later card reads. A
ref on develop, or one whose database needs no migration, takes no dump.

The restore point is recorded in `restore.json` in the bench's home until
the database is back at the revisions it was dumped at; the dump itself is
in the dev backups of the runtime home (`.runtime/database/backups/dev/`),
named `<database>_<timestamp>_bench-restore-point.dump`, and goes with the
record. A run stopped before its restore, by a kill or a failed restore,
leaves the record. The next bench command that migrates (`run`, `reference`,
`review --record`) puts it back before anything else, and refuses to go on
while it cannot. A record whose dump is gone is refused before the
database is touched. To get out of a restore that keeps failing, run `init
--rebuild`, which drops the database and discards the restore point with
its dump, or delete `restore.json` once the ref's migration is on develop.
Only the database goes back: anything the ref's runs
wrote to the filestore stays there, with no row pointing at it.

## The batch arm (`--batch`)

A run judges the in-app engine one sample at a time, so nothing a batch
decides reaches its card: the isotope-line owners (the strips and the
stamps), the known species and the water ladder, the series, and what the
batch's untargeted search adds. `bench run <ref> --batch` reads them. For
each set, after its control runs and their decoy arms (step 5 above):

1. **A run for the pass.** Each sample's engine runs once more. The pass
   folds these runs, not the controls: the strip and the known species
   rewrite the stored rows of the runs the pass folded, and the control
   must stay as a run without the arm makes it.
2. **The pass.** One pass of the batch stages on the set's batch
   (`POST /api/batch-peaks/batch/{id}/assign`, `fold: always`), every
   sample folded first. The run waits for it, then reads the batch's
   assignment status: the pass must end `completed` with every stage
   current. A set whose samples sit in several batches gets a pass on each,
   in turn.
3. **The runs after it.** Each sample's engine runs again, and reads the
   batch's decisions as declared inputs (MAS-985).
4. **The card** reads the control and the runs after the pass by name,
   side by side: every reading of the set in both, and the rows that moved
   between them, counted by the batch decision each row cites
   (`tooling/assignment_compare/README.md`, "The batch arm"). The gate line
   judges the control, as without the arm, until the plan owner says
   otherwise. A diff against develop's baseline reads the control too.

**The batch peaks' level.** Under the arm's table the card prints, per
set, what the pass's `level` stage (MAS-940) wrote on the batch peaks:
those given a level, their split by level, the lifts by the fact that made
them (a halogen lock, a stamped line, the label twin), the refutations by a
stamped halogen line, and the members moved (MAS-1307). The run reads them
off the stage's counts in each pass's summary, added up over the set's
batches, and hands them to the card as the set's `batch_arm.level`. A pass
with no `level` stage, a ref from before MAS-940, prints nothing.

**What the arm does not cover**, which the card says under its table: the
decoy arms stay on the control (a decoy of a run that read batch decisions
is another question); and, beyond the level's counts, the readings that
live on the batch peak alone (co-variation, the batch checks, blends, the
ratio grade) are on no sample's row, so on no card (MAS-909 is the issue
for the holds among them).

**An arm left off a set.** The control stands, and the card names the set
with why it has no arm. The run exits 1, as for anything left out. It is
left off when:

- a sample's run for the pass, or after it, did not complete;
- a sample is in no batch, or the set's batch holds another chosen set's
  samples: a pass there would write decisions that set's control reads;
- the pass is refused, fails, is cancelled, leaves the batch's runs,
  ends with a stage stale, or has not ended within the pass limit
  (`stalled`, "The pass limit" above);
- the set's budget runs out: the arm's time counts toward the set's
  `--budget-min`. The pass then runs on until the backend stops, and the
  database is put back all the same. A set that ran out on its control is
  left off the card whole, as without the arm, and runs no pass.

**The database starts clean of batch decisions.** A pass writes decisions
that a later run's control would read. So a run with `--batch` takes its
restore point before anything runs, whatever the ref, and puts the
database back in its cleanup ("After a branch with a migration of its
own", below). A control run never reads a batch decision an earlier run
left. `run.json` keeps the dump's and the restore's seconds
(`migration.dump_s`, `migration.restore_s`).

**What `run.json` keeps of it**, per set under `sets.<set>.batch`:
`on_card`, and where it is not, `off` and `why`; `minutes`, the arm's time
after the control; `runs`, the outcomes of the samples' runs for the pass
(`folded`) and after it (`after`); and `passes`, one per batch: its batch
run (`run_id`), its `status` and `minutes`, its `stages` with each stage's
status, minutes and `outcomes` (below), the batch's `state` and
`stale_stages` when it ended and whether that was `current`, and what its
fold made of the batch's samples: how many it covered (`samples`),
`folded`, `failed` and could not read (`not_read`: a fold that raised, or a
blank, an unverified calibration or a sample without peaks).

A stage's `outcomes` hold one entry per outcome of the stage, in order:
its `data`'s numbers alone (MAS-1307). A value is kept when it is a number,
or a mapping whose leaves are numbers (as the level stage's `levels` is),
under keys of lower-case letters, digits and underscores. A string, a list,
a flag, a key of another shape and the outcome's message are left out: a
stage's message and its strings can name the batch or a sample, and
`run.json` holds no name.

**A card with the arm serves a request without it**, as one with the decoy
arms does, and never the reverse. A card whose arm is off on a set serves no
request with the arm, whatever the reason ("A card without a run").

## Truth sets

A truth set carries the truth table of a run its scorer was pinned against:
the hand-over's lab Orbitrap, field TOF, chamber TOF and MS2 sets (MAS-1632).
It is the files that run assigned, never the whole batch it read. Three keys
of the manifest make a set one ("The manifest", below), and the bench reads
it apart from every other set.

- **Off the default card.** A run without `--sets` reads the other sets
  alone, and the rolling baseline never holds a truth set. `--sets` names
  some of them by letter, or all of them with the word `truth`. A PR whose
  brief's `**Bench.**` line names them reads them; develop reads them every
  week ("Develop's weekly truth card", below).
- **A batch of its own.** The server files an upload in a daily batch of its
  instrument and mode, so a set spread over days sits in many, beside other
  sets' files of those days. `init` gives each truth set an analysis batch in
  a dataset of its own, in its instrument's workspace, and imports the set's
  samples into it. The set then reads those samples, and its state record
  keeps the acquisition samples they came from. A set with a file not ready
  gets its batch at a later `init`.
- **The reference is peaky's batch.** `bench reference --settings` runs
  peaky over the set's own batch with the hand-over's settings, as for any
  set. The per-sample mode runs no truth set: its log names them.
- **The in-app engine, read off the batch ledger** (decision MAS-1737). Each
  sample's engine runs once, as a control without the decoy arms, whatever
  `--decoys` asks. One pass of the batch stages then folds those runs, on the
  set's own batch, within the set's budget and the pass limit. The run reads
  the batch's ledger, one row per batch peak whose consensus reads a formula
  of an analyte: its m/z, its consensus reading and tier, and its
  `batch_level`. It also reads every sample's peaks, for the ceiling. No run
  follows the pass, and no per-sample card is made of the set: the truth set
  is not in the comparison's input. The database is put back after the run,
  as after `--batch`, whatever the ref. A pass that completes but leaves
  the batch behind, a stage stale by a consensus recompute of its own say,
  has still written the ledger a user reads after it: the column reads that
  ledger and says where the pass left the batch, each stale stage with the
  server's mark. The run log keeps the status's reasons in full. (The batch
  arm stays off on such a pass: its runs after the pass would read decisions
  the status calls stale.)
- **Three columns, each by the set's own scorer.** The in-app engine's
  ledger, the live reference's merged ledger, and the merged ledger of the
  archived run the scorer was pinned against, which checks the scorer and is
  fixed at the pin of that run (`v0.11.0b1`). Each is written as a merged
  ledger in peaky's columns and handed to the set's wrapper, a script in the
  private folder beside the set's pinned scorer, run with the Python of the
  reference's tool environment (`python -I -B`). Its contract, what it is
  given and what it answers, is in `truth.py`. Before each call the bench
  checks the wrapper and every pinned file by its hash, as `init` recorded
  them; a file that moved leaves the set not scored, with why.
- **What the section says.** Per set: the truth lines with a peak on the
  bench at all, within the scorer's match window (the ceiling for both
  engines); precision and recall at level 4 or above, each engine on its own
  scale; the units above their truth, `-` for the in-app engine until its
  levels are on peaky's scale (MAS-1634); precision and recall at the top
  tier, labelled as not equivalent, since Mascope's batch tier needs a
  weighted majority of the files and the reference's merged tier is the best
  any file gave; and the files each column assigned. Under the table, how
  many batch peaks read a formula, and how many readings sit on two or more
  batch peaks (MAS-1732): each such batch peak is a row of its own, as each
  is a peak. The section is appended to `card.md`, and written whole as
  `truth.md` and `truth.json`, each scrubbed as the card is. It names each
  set by its letter and each scorer by the name its wrapper gives; the
  scorer's code stays in `run.log`, and so do a failed scorer's last line
  and the names of pinned files that moved, since a private scorer can print
  a path. The section's own wording counts as the card's words, so a set's
  private label that shares one does not refuse the card. The scorer's name
  is the wrapper's: a word of a label in it refuses the card, as any denied
  name does, so a wrapper gives its scorer a name free of the labels' words.
- **No gate.** The truth sets are readings. A card of truth sets alone has
  the verdict `written`; beside other sets, the card's gate judges those
  sets alone. A truth set with no in-app reading (a pass that failed, a
  ledger that could not be read) is a problem the run exits 1 on, as for a
  batch arm left off.

**Develop's weekly truth card.** `tooling/systemd/bench-truth.service` and
`bench-truth.timer` are user units beside the nightly's. Every Saturday at
05:00 the service moves the nightly's checkout to develop's head and runs
`bench run origin/develop --sets truth --fresh` from it: every truth set, as
a control, never the baseline. It reads the nightly's environment file. The
install steps are in `docs/dev/assignment_bench.md`, "Operations".

**What it costs.** Not measured in full yet: the first run on the hand-over's
sets is MAS-1632's, and its time goes here. A pass judges the set's files one
after another on one core (mascope#3507), so it grows with the files: about
14 seconds a file on a light set, 45 on a heavy one. The set budget (120
minutes) and the pass limit (60) were measured on smaller sets, and a truth
set of 80 files was still in its pass at 60 minutes; the largest holds 230.
So a truth set has defaults of its own, 720 and 600 minutes, until the first
run says what they should be. `--budget-min` and `--pass-limit-min` set them
for every set of a run. `run.json` keeps each pass's minutes stage by stage.

## A run config (`--config`)

A step that ships behind a run option that is off by default, such as step
4.15's `stage_b_confidence`, changes nothing a run at the defaults reads: the
card of its branch is develop's. `bench run <ref> --config '<json>'` (or
`--config-file <path>`, the same object in a file) asks every in-app run of
the card with that run config instead, so the card measures the option. The
diff against develop's baseline, which is a run at the defaults, then reads
as the option's effect.

- **The config is a JSON object of the engine's run options**, by the field
  names of `PeakAssignmentConfig` (`server/backend/.../peak_assignments/config.py`).
  Anything else is refused before anything runs, as is a `decoy` key: the
  decoy arms are `--decoys`'. An empty object is no config.
- **Every run of the card is asked with it**: the control, the run the batch
  pass folds and the run after it (`--batch`), and each decoy arm, with its
  own `decoy` block beside the config, since a decoy must share its
  control's settings. The pass of the batch stages runs at the batch's own
  settings, as without `--config`.
- **Each run must take it.** The server records a run's config on its row
  from the start, and drops an option it does not know without a word. So
  at a run's first poll the bench reads its recorded config, and a run that
  lacks an option asked for, or holds another value, is let go at once as
  failed: a typo, or an option the ref's engine does not have, would
  otherwise card the defaults under the config's name. Such a sample is
  left out with its cause in `run.json` ("its run did not take the run
  config: ...").
- **The card says it.** The run log's second line is `run config: <json>`,
  `run.json` and the card's record in `state.json` hold it as `config`, and
  the comment on a PR says it under the line that names the commit. A run
  without `--config` writes none of it, as before.
- **A config's card stands only for the same config.** A reuse ("A card
  without a run") serves a request the newest card of the same digest, sets,
  arms and config; a run at the defaults is never served a config's card,
  nor the reverse.
- **It is never the baseline.** The baseline is the engine's defaults. A
  run of develop's head with `--config` and `--baseline` is diffed against
  the baseline and gated against it as a branch is, and does not replace
  it; `bench.py baseline <card>` refuses a config's card; and a config's
  card of develop is no stand-in for a baseline older than a PR's merge
  base.

## A card without a run

Most heads a card is asked for measure nothing new: a rebase onto a develop
that moved only in the frontend, a docs commit, a step that changes only the
app's pages. So `bench run <ref>` first works out the head's **engine
digest**, from git alone, and looks for a card already made of it.

The digest hashes everything a card can depend on, in three parts:

- **The tree:** every path of the head's tree, by its blob, except those that
  cannot move a card: `server/frontend/`, `docs/`, `changelog.d/`,
  `.github/`, `agents/`, every `*.md` file, every path under a `tests`
  folder, and `tooling/` but for `tooling/assignment_bench/` and
  `tooling/assignment_compare/`. Everything else counts, so a new folder
  counts until someone lists it (`IGNORED` in `run.py`). The migrations are
  in the tree, so a new migration head is a new digest.
- **The tool:** the bench and the comparison of the checkout `bench.py` runs
  from, as they are on disk, and the two libraries the comparison imports
  from its environment: `mascope_tools` (G10 is read off its reagent
  library) and `mascope_sdk`, which reads the runs. They read the sets and
  make the card, whatever the ref holds (step 8 above), so a card made by
  another copy of them is not this checkout's card.
- **The bench:** what the bench holds that a card reads. That is the
  manifest it was built from, each set's samples and how they are read, and
  the reference at its pin, run by run. A new manifest, `init --rebuild`, a
  new pin or a republished sample are each a new digest.

A card stands for the head when it is the newest card a run made of the same
digest, of the same sets, with the decoy arms and the batch arm where the
request asks for them, with the same run config (none for none, "A run
config"), written whole, and with nothing left out that another run might
read. A card with either arm serves a request without it, not the
reverse; for a request with the batch arm, a card whose arm is off on a set
does not count. A
sample left out because `init` left it with a problem, it has no reference at
the pin, or the server called it ineligible counts the same on every run. One
that failed, stalled past the run limit, was not the newest run, met a
moved reference or ran over its set's budget does not, nor does a decoy run
that failed, was cancelled, was lost or stalled.

When there is such a card, the run:

1. takes no lock, starts no backend, migrates nothing and checks nothing
   out, so it ends in seconds while another run holds the bench. Of the
   database it reads only the instance's names, which the scrub denies;
2. writes `cards/<ref>/<timestamp>/` for the head with the source's card in
   it, and a `run.json` whose `reused` names the source's folder, ref and
   commit and when it was made;
3. reads the card as a run of the head would. With `--baseline` or
   `--post` it takes the baseline a run would take, by the same rules,
   including a card of develop standing in for a stale rolling baseline.
   When that baseline is not the source's, or the source is develop's head
   gated on its own while this head is read against a baseline, it diffs
   the card afresh and judges its gate again: against the baseline, or on
   its own where there is none. Otherwise it copies the source's files as
   they are;
4. records it in the state's card list, prints the card, and exits as a
   run with that card would: as the source's run did, unless the gate
   read again says otherwise;
5. with `--post`, posts the card as a run's is posted, with one line above
   its table:

   ```
   *Engine inputs unchanged since `1a2b3c4d5`; this is that run's card.*
   ```

A card of develop counts, so a branch that changed only the frontend gets
develop's card in seconds. A reused card is never a source itself, nor the
rolling baseline: `bench baseline <card>` refuses one, and names the card it
reuses.

A run asks before it waits for the lock, and again once it has it, in case
the run ahead of it in the queue made the card. **`--fresh`** runs
regardless. A run of develop's head with `--baseline` or `--post` always
runs, since it is the run that makes the baseline: the nightly baseline runs
with `--baseline --fresh`. Whatever stops the reuse before it writes the
card, such as an unknown set, a database that does not answer or a baseline
of another card format, leaves the ref to a run, which meets the error as
any run does: in the queue for the lock, and on the PR with `--post`.

### Asking without a run: `--check`

`bench run <ref> --check`, with the request's other options (`--sets`,
`--decoys`, `--batch`, `--baseline`, `--post <pr>`), makes the same lookup
and stops before it writes. It prints the head's commit, its engine digest
and the digest's three parts, then the card a run would be served: its
folder, the ref and commit it was made of, when, and its verdict as the run
would read it. It writes no card folder, records nothing, posts nothing,
takes no lock and queues behind nothing; with `--post` it reads the PR
only, for the baseline. It exits:

- **0** when such a card exists, whatever its gate says;
- **1** when the head would run: no card of its digest for the request,
  develop's head with `--baseline` or `--post`, or a card the scrub now
  refuses or that cannot be read against the baseline;
- **2** when it cannot tell, such as an unknown set, a ref it cannot
  resolve or a database that does not answer. A run would meet the same.

`--check` with `--fresh` is refused. A card still in the queue is not
complete, so a head waiting behind a run of the same digest exits 1 until
that run has written its card.

## Asking for a card on a PR

An agent or a person asks for a card by running the bench on the branch,
from a checkout on the box the bench lives on (the agent box), once the
PR's CI is green:

```sh
uv run python tooling/assignment_bench/bench.py run <branch> --post <pr>
```

There is no trigger to set: the command runs in the caller's own session,
and posts as the caller's own `gh` identity (on the agent box, the builder
App for an implementer and the reviewer App for a reviewer). One run at a
time: a second caller waits its turn in the bench's queue and says where it
stands (`--no-wait` refuses instead; "One run at a time" above). A run takes about 20 minutes over the demo
sets, more with private sets beside them; `--sets` shortens it to the sets
named, `--decoys` adds the arms. A head whose engine inputs a complete card
was made of gets that card in seconds, posted with a line that says so ("A
card without a run"): a rebase onto a develop that moved only outside the
engine, or a docs commit, needs no new run. `--fresh` runs regardless.
`--check` asks first without queueing: exit 0 names the card, and the same
command without `--check` posts it in seconds.

**`--decoys` on a PR only when the brief asks.** A brief's `**Bench.**`
line asks for the arms only where the step changes the scorer, the tiering
rules, the level's rules, the mass gate, the rival or corroboration tests, or
what a decoy arm reads. A step that changes the level's rules always asks: the
arms' rows at level 4 or above carry a target (decision 44 in
`docs/dev/assignment_levels.md`), and a card without the arms cannot miss it.
The arms are three more engine runs per sample: a card with them
takes about 90 minutes of the one bench, one without about 32. Develop's
nightly baseline always runs them, so a card with the arms diffs its decoy
rows against develop's. A card without them compares the control readings
alone, and its baseline line says the baseline's decoy rows were not run on
this ref. The missing arms are no move, no miss and nothing left out: the
card keeps the verdict and the exit it would have had.

In order:

1. **The PR.** It reads the PR with `gh pr view` before it takes the lock. A
   PR whose branch lives in a fork is refused, and nothing runs.
2. **The diff.** `--post` diffs the card against develop's rolling baseline,
   as `--baseline` does, and its gate reads the branch's misses against
   the baseline's ("The gate against develop"). A baseline older than the
   PR's merge base with develop, the common case after a merge to develop,
   gives way to the newest card of develop behind the PR's head: a card of
   a commit on develop that is an ancestor of the head, with a gate verdict,
   every set of the run and nothing left out. Of two such cards, the one
   whose commit is behind the other's is passed over, and of two of one
   commit the later one is read. On a linear develop that card is often
   the rolling baseline itself. Either way it is at or behind the merge
   base, so what develop merged after it can still show as new or fixed:
   the run log says so, and the comment's baseline line names the card's
   ref and commit. The rolling baseline stays as it was. With no such card
   nothing is diffed: the comment then says so, with the baseline's commit
   and the merge base. So does a comment with no baseline yet.

   **When the baseline is not at the PR's merge base**, the comment adds one
   sentence under its "Since develop's baseline" line, and `diff.json`
   records it under `baseline.merge_base` (`sha`, `side`: `at`, `behind`,
   `ahead` or `apart`, `commits`):
   - *N develop commits were merged between this baseline and this PR's
     merge base*: the baseline is behind it. A reading develop changed in
     those commits shows here as this PR's: a regression as a new miss,
     a fix as fixed.
   - *This baseline is N develop commits ahead of this PR's merge base*:
     the PR is only behind develop. A miss develop fixed in those commits
     is still in the PR, and reads here as new.
   - *This PR's merge base could not be found*, or the two *are on
     separate lines of develop*: what develop merged may count either way.

   The gate's verdict and its split into new, develop's and fixed are the
   same either way. Only a card whose merge base is the baseline's own
   commit reads `at`: rebase the branch onto the commit the comment names
   for the baseline (`git rebase <baseline sha>`) and run the card again.
   Rebasing onto a later commit puts the merge base ahead of the rolling
   baseline, and the card is diffed against an older one (`behind`);
   waiting for the nightly alone gives a baseline past the merge base
   (`ahead`). For a `behind` baseline, wait for the nightly baseline
   first, then rebase onto its commit. A card of a run without `--post`
   records no merge base, nor does a `diff.json` from before this sentence.
3. **The run**, as below.
4. **The comment.** It posts one comment on the PR, which starts with the
   marker `<!-- mascope-bench-card -->`. A re-run on the same PR, at a new
   head or by another caller, edits that comment rather than adding one. A
   comment the caller may not edit is passed over, and a new one is made.

What the comment holds:

| the run | the comment |
|---|---|
| wrote its card | the ref and its commit, and whether that is the PR's head; the reference's pin; the samples read per set; the gate line; the headline table (the samples read and every gated reading, a set per column, `MISS` where a set missed); the baseline line and the headline readings that moved; with the decoy arms, the decoy rows per tier whose count changed since the baseline, as counts (or a line saying none did); what was left out; the whole card and each set's card in collapsed sections |
| its card was refused by the scrub | the file that held a denied name and the kind of name (an id, a raw file's name, a host, a name the instance holds), never the name |
| stopped on an error, or made no card | what stopped it and the tail of the error, or of the comparison's output |

**The PR's head is read when the comment is written.** The run reads the
PR before it waits for the bench, to refuse a fork before anything waits,
and reads it again just before it writes the comment. A head pushed while
the run waited or ran is the one the comment compares with, so a card says
"the PR's head" only of the head the PR has when it is posted. When that
second read fails, a written card is not posted (the error says how to
post it with `bench.py post`), and a refusal or a failure, which nothing
could post later, is posted against the head read first.

**A failure does not erase a card.** A run that ends with no card (it
stopped on an error or a signal, its comparison wrote none, nothing could
be read, or the scrub refused its card) leaves the PR's bench comment as it
is and adds one line under it: the commit it ran, when, what stopped it,
and the error's last line, scrubbed. Only a PR with no bench comment yet,
or none the caller may edit, gets the whole failure as its comment, as in
the table. So the card of an earlier head stays readable, and the line
says that a later head failed:

```
**Bench run failed on `1a2b3c4d5`** (2026-11-20T14:02+02:00): The run was stopped: SIGTERM.
```

**Everything posted is scrubbed again** with the run's whole deny list
before it leaves the box. A comment the scrub refuses is replaced by the
refusal. An error's text the scrub refuses is left out, with the kind of
name it held; the error stays on the caller's console. The comment never
names a sample, a file or a host: those stay in `run.log`.

The run exits as it would without `--post`. A comment `gh` could not post
exits 2 and names `gh`'s error; the card is written all the same, and the
error says how to post it. A `gh` call that does not answer within two
minutes is such an error.

**Posting a card a run made.** A run that outlived its caller's GitHub
identity, an agent's session that ended mid-run, writes its card and fails
at the post. The card need not be run again:

```sh
uv run python tooling/assignment_bench/bench.py post <branch> --pr <pr>
```

It posts the newest card of `<branch>` that was written whole, named as the
run named the ref, under the caller's identity and scrubbed again with the
instance's names and the samples' names and ids, as a run's post is. It
refuses when that card is of another commit than the branch's head now:
the PR has moved on, and the card is no reading of it. It runs nothing,
starts no backend and takes no lock, so it works while another run holds
the bench.

## Develop's nightly baseline

`tooling/systemd/bench-baseline.service` and `bench-baseline.timer` are user
units for the box the bench lives on, never a deployment's. Every night at
01:30 the service moves a checkout of its own to develop's head and runs
`bench run origin/develop --baseline --decoys --fresh` from it, so develop's
card is made by develop's own comparison tool, made every night, and holds
the decoy arms a PR card may diff against. With the arms it takes about an
hour and a half. A whole card becomes the rolling baseline.
A card that failed its gate still exits 1, which the unit counts as
success; a run that made no card fails the unit. The install steps are in
`docs/dev/assignment_bench.md`, "Operations".

## Verdicts from the engines' disagreements

The confidence curve, P(correct), is refit from verdicts, and a verdict
teaches it most where the two engines disagree. `review` finds those rows
and `review --record` posts what a person made of them
(`review.py`).

1. **`review [--sets A,D] [--top N]`** reads the bench database and touches
   nothing else; it starts no backend and takes no lock. For each set, it
   takes the reference's published rows whose own tier and this server's
   tier differ: the ledger's `tier_disagrees`. On each such peak it takes the
   in-app run's row. That is the sample's latest completed run that is not a
   decoy, and the row is a monoisotopic formula with an evidence. A row whose
   reading already has a live verdict is left out.
2. It keeps one row per formula and mechanism, from the sample where it is
   brightest, then the brightest `N` (default 25). A set repeats one
   acquisition's ions, and one verdict per reading teaches the curve more
   than one reading judged many times.
3. It writes them to `reviews/<timestamp>.csv` in the bench's home. Each row
   holds the set, sample, peak, m/z and intensity, the run's reagent profile,
   the in-app row's id, formula, mechanism and tier, and the reference's
   formula, mechanism, own tier and this server's tier. It never shows the
   evidence or P(correct): the verdict is about the data, not the number.
4. A person opens each peak in the app and fills `verdict` (`confirmed`,
   `rejected`, `unsure`), `evidence_level` (`reference_standard`, `msms`,
   `orthogonal`, `pattern`, `visual`), and a `note` if they like. A
   confirmation on MS/MS or an orthogonal technique says what it showed in
   `evidence_detail` (`library`, `fragments` or `loss`; `separation`,
   `data_and_list`, `class`, `context_list` or `homologue`), a pattern may
   (`split_pinned` or `split_open`), and a reference standard may name its
   `independent_line` (`msms`, `separation`, `instrument`), which makes it
   level 1. A confirmation on a reference standard, MS/MS or an orthogonal
   technique names its structure in `claimed_inchikey` (and `claimed_name`),
   but for a class claim (`loss`, `class`), which names its class in
   `claimed_name` alone, as the verify route asks. Rows left without a
   verdict are skipped.
5. **`review --record <sheet> [--recalibrate] [--wait]`** checks every
   filled row against the verify route's rules first. One problem, and
   nothing is posted. Otherwise it checks out and migrates the build the
   bench was ingested with, starts the backend, and posts each verdict on
   its in-app row as the bench's account. With `--recalibrate` it then
   refits the curve of each instrument class the confirmed and rejected
   verdicts hold, once per class, since the app keeps one curve per class.
   The refit reads every verdict of the class on the bench, not only this
   sheet's. Where they all share a reagent profile, the curve is that
   profile's and its adduct weights are refit too. Where they span
   profiles, as the two demo sets would, the curve is pooled across them
   and keeps the weights it had; the output says which. To fit one
   profile alone, call the route with `profile=` yourself. It prints each
   refit's answer with its calibration error before and after. The backend is stopped
   after, whatever happened. A refused verdict makes the command exit 1.

The verdicts are attributed to the bench's account; say who judged in the
note. A refit changes the P(correct) of the bench's later runs, not their
tiers.

## The manifest

```json
{
  "schema": "mascope-bench-manifest/1",
  "name": "demo",
  "sets": {
    "Db": {
      "label": "demo bundle, bromide CIMS, negative",
      "instrument_class": "orbitrap",
      "mode": "Bromide m/z 82-750",
      "profile": "BR",
      "reference_window_ppm": null,
      "seed": {"bundle": "1.5.0"},
      "collections": [],
      "reference_lists": "default",
      "files": [{"bundle": "1.5.0", "name": "Orbion_neg_Br_NoRI_20250811142350.raw"}]
    }
  }
}
```

- **A set** is named as the gate card names one
  (`tooling/assignment_compare`): an upper-case letter, then at most one
  digit or lower-case letter, then at most a sign (`D`, `C2`, `Db`, `I+`).
- **`files`** names each file in one of three forms:
  - `{"bundle": V, "name": N}` is sample file `N` of the published demo
    bundle `V`, from the CLI's bundle cache (`mascope demo fetch`).
  - `{"sha256": H}` is fleet regression corpus object `H`. It is read from
    a `corpus checkout`, whose `manifest.json` gives the file's name.
  - `{"path": P, "sha256": H}` is a file in the manifest's own folder, at
    `P` relative to it, with forward slashes and never outside it. It is
    uploaded under its base name. `init` hashes it and refuses it when it
    is not `H`, since nothing else vouches for a file in a folder.
- **`mode`** is the ionization mode every sample of the set must resolve
  to. **`seed`** says where the mode is loaded from: `{"bundle": V}` is the
  bundle's own `seed/` dump, `{"corpus": "seed.json"}` is the checkout's
  seed, and `{"file": "seed.json"}` is a seed of the same shape in the
  manifest's folder. **`collections`** names further target collections to
  load from the same seed.
- **`reference_lists`** is `"default"` (every shipped list that loads by
  default) or a list of list ids (`mascope reference seed --list`).
- **`profile`** is the assignment profile the set is read under (`BR`,
  `UR`, ...). **`instrument_class`** is `orbitrap` or `tof`.
- **`reference_window_ppm`** is `null` for the reference engine's own
  defaults. Otherwise it is `{"trust": ppm, "search": ppm}`, as the TOF sets
  ran at 8 and 25 ppm.
- **`truth`**, which a set may leave out, is the authors' list of a set
  drawn from a published or shared study: `{"file": P, "sha256": H}`, a
  JSON list of the neutral formulas its authors assigned
  (`["C10H15NO8", "C10H16O3", ...]`), at `P` in the manifest's folder.
  `init` checks its hash as it does a folder file's, so a list that changes
  is a manifest that changes. It reads each entry by the card's own rule
  (`truth_key` in `compare_runs.py`, by element counts) and refuses a list
  that is empty or holds anything that rule refuses, a formula of zero
  counts included, naming the entry's place and never its text. It keeps
  the list's distinct formulas in `state.json`, and `run` hands them to the
  card, which reads both engines against them
  (`tooling/assignment_compare/README.md`, "An authors' list"). The list is
  never seeded into the instance: the in-app engine reads a batch's own
  target collections as known targets, so a list attached there would hand
  it the answers.

- **`named_only`**, **`own_batch`** and **`scorer`** make a set a truth set
  ("Truth sets", above), and go together: a set with a scorer is refused
  without both flags. `named_only: true` keeps a set off the default card;
  `own_batch: true` gives its samples a batch of their own. `scorer` is
  `{"code": C, "wrapper": {"path": P, "sha256": H}, "files": [...],
  "archived": {"path": P, "sha256": H}}`: the set's code in its scorer, the
  wrapper script, the scorer's own files and truth tables, and the archived
  run's merged ledger, whose folder holds that run's summary, each a file in
  the manifest's folder checked by its hash. `init` refuses a pin that does
  not hash as the manifest says, and keeps each file's absolute path and hash
  in the state, since its copy of the manifest does not resolve paths. Like
  an authors' list, nothing of a scorer is seeded into the instance.

`manifests/demo.json` is the public manifest. It holds the demo bundle's
MS1 acquisitions at the CLI's default bundle version, one set per
chemistry: `Db` for bromide (80 files) and `Du` for uronium (81 files). The
bundle's four MS2 acquisitions are left out, since the bench reads MS1
assignment. When the default bundle version moves, the manifest moves with
it; the CLI suite's `test_assignment_bench.py` fails until it does.

**A manifest that names corpus objects is private.** The corpus is
customer-derived, so such a manifest lives beside the bench, never in the
repository.

**So is a manifest that names files in its folder.** The folder holds data
that is not the fleet's, such as published or shared research datasets,
which the corpus store does not take: every corpus replay reads the whole
store, and such a set's ionization mode would also route the fleet's files.
The folder holds the files, their seed and the manifest, on the box the
bench lives on. Build from the manifest in that folder: the copy `init`
keeps in the bench's home is a record of what was built, and its paths do
not resolve there.

## Looking inside the bench (`inspect`)

`bench.py inspect` is the one way to see what the bench's database and env
folder hold: a fixed set of reads, for debugging a run or checking what a
card was made of. It takes no SQL, no table name and no path. A worker has
no other way in: the agent box refuses `psql` on the bench's database, a
read of its env folder, and a script run under its env.

What it prints, one line each:

| lines | what |
|---|---|
| `env`, `set`, `reference` | the env, slot and API port; each set by letter with its class, files ready and samples; the reference pin and its version string |
| `settings` | the env's own config layer: the backend workers the bench wrote, or that a layer the bench did not write is there and how many keys it sets (no value); or none |
| `filestore`, `converter` | the env's filestore, its size and files; the converter's queue, files waiting and quarantined |
| `lock` | free, or the command that holds the bench's lock, since when and whether its process still runs; the commands waiting |
| `schema` | the database's alembic revisions, and whether this checkout knows them: at its head, behind it (a run migrates forward), or a revision it does not know (a later build migrated the database) |
| `runs`, `batch` | every assignment run by engine, arm (control, or the decoy arm) and status; the batch runs by status |
| `card` | the newest card that ran (a reused card ran nothing, and is named as such): its ref, commit, verdict and the times it ran from and to; its in-app runs made in that window per set and arm by status; and its failed runs by the shape of their error. A card whose run put the database back after it (a `--batch` card, or a ref that migrates) says its runs are gone, and reads none |
| `going` | while a run holds the lock, its in-app runs since it took it, per set and arm by status, and its failed ones by shape |
| `storage` | each assignment table (`peak_assignment_run`, `peak_assignment`, `sample_measurement_model`, `assignment_calibration`, `assignment_verification`, `batch_peak_run`, `batch_peak_stage`, `batch_peak`, `batch_peak_run_anchor`) the database holds: its rows, its stored size (TOAST included), its indexes' size, and each JSON column's stored bytes and bytes a row |
| `ledger` | the ledger rows the newest card's in-app runs wrote, per arm, with their `provenance` and `alternatives` stored bytes and bytes a row, counted exactly |

Some lines are counts and some are estimates:

- **The table rows and JSON sizes are the planner's statistics.** They come
  from `reltuples` and `pg_stats` as the last `ANALYZE` left them, so a
  table with none says so. A count over the bench's ledger, tens of millions
  of rows, takes minutes.
- **The sizes on disk and the card's ledger lines are exact.** The ledger
  lines are read through the ledger's index on its run.
- **An error's shape stands in for its class.** A run keeps its error as its
  message alone, so the shape is the message's first line, with what is
  quoted, a path, an id and a number each replaced by a mark. Runs that
  failed the same way on different samples then share one line.

**Names are scrubbed as a card's are.** Every line goes through the card's
scrub (`compare_runs.scrub`), with the deny list a card is scrubbed with:
the instance's names and ids, every sample's file name and id, the
reference's run ids and the hosts. Every in-app and batch run's id is added
to that list. A line the scrub refuses is not printed. In its place a line
says which kind of name it held, never the name, and the command exits 1.
The command's own words are not names: the words of its text, of the
tables and JSON columns it names, of the cards' refs, and the engines the
bench runs (`mascope`, `peaky`). A workspace named after the app, or a
calibration file, holds no line back. An engine read off a row is scrubbed
like any other value.
It exits 0 when every line printed, and 2 when the database could not be
read; nothing is printed then but why.

**It changes nothing:**

- Every database session is read-only (`default_transaction_read_only`,
  through libpq's `PGOPTIONS`), so the server refuses a write whatever the
  query.
- It writes nothing in the bench's home and signs in nowhere.
- It reads this checkout's migrations without writing bytecode.
- It takes neither the bench's lock nor the state's, so it prints while a
  run holds the bench. It reads the lock's file as the holder wrote it.

**What it does not show.** No row of a run, ledger or sample, so nothing to
check a card's numbers against row by row (a private bench is the way to
that). No instrument names either, so it cannot check by hand that a card's
scrub held against the names the instance stores. That check stays the
bench's own: every card and every comment is scrubbed again against them
before it is written or posted ("The scrub", above).

## The mass scatter of a card's rows (`mass-scatter`)

`bench.py mass-scatter` measures whether the widths the engine scores at are
the scatter its rows show. It prints Markdown tables, per set and pooled per
instrument class:

| table | what |
|---|---|
| Runs | the width each run fitted and scored at, the runs that took their class's width instead, and those whose width was fitted on under 20 anchors or on exactly the minimum; the same for the model the search ranked at |
| Spread | the mass errors less the run's centre, in widths: the median, the robust and the plain spread. Over all committed rows, the isotope lines, the monoisotopic rows, and the confirmed ones |
| Cost of the bands | the confirmed rows so far out that one line's mass term falls under the 0.75 or the 0.45 band, and how many would with the 0.5 ppm tolerance taken off that width. A refit held at its floor keeps the floor |
| Scatter by S/N | the errors' spread in ppm per bin, beside the score's S/N law and the mass gate's |

- **A monoisotopic row is read at two widths:** its run's, and the one its fit
  used, which adds the line's own S/N. An isotope line is read at the run's
  alone, since a row records the S/N of its ion's monoisotopic peak only.
- **Confirmed** means that the reference commits the same formula through the
  same adduct on the same peak, or that the set's authors' list holds the
  formula. Both engines use the mass to choose, so it is not proof.
- **The `check` lines** compare the distances it works out with the ones the
  runs stored (`provenance.mass_z`).
- **A card whose runs are gone is refused:** one that reused another card, one
  whose run put the database back after it, or one read beside another
  reference than the bench holds now (its pin, version, mode, settings or
  universe differ). While a run puts the database back, no
  card can be read; ask again when it has ended.

## Unexplained peaks a water away (`hydrates`)

`bench.py hydrates` asks whether the peaks the engine cannot explain are
hydrates of ions it can. Each ion read as assigned or candidate is moved by a
mass step, and the run's unexplained peaks inside its search window of there
are counted. It takes about 25 seconds.

- **Unexplained is read two ways:** peaks with no formula, and those with the
  monoisotopic rows below assignability, whose formula the engine refused.
- **Steps:** one and two waters up, where a hydrate sits, and down, the mirror;
  CH2 and O both ways, which no cluster makes. Formulas in one sample differ by
  whole groups, so most steps find far more than chance. A hydrate shows as
  water up standing out from the others.
- **Chance** is the median over 34 steps 8 to 40 mDa to either side. The mean
  would take in the ones that meet another chemistry.
- **Ions** counts each ion once however many samples repeat it.
- **Two windows:** the search window, and two scoring widths.

`bromide_hf.py FILESTORE` is apart from the bench: it reads the peak lists and
averaged spectra of a filestore's bromide files, such as the public demo
bundle's, for Br-(HF), CF3O- and the two lines of Br-(H2O).

## Limits set against the base peak (`base-peak`)

`bench.py base-peak` asks what gets through when a scan starts above its reagent
ion. The engine opens a secondary channel, claims a source ion and grows a solvent
ladder at a share of the brightest peak, which is then no longer the reagent's. It
takes about 15 seconds, and prints Markdown tables:

| table | what |
|---|---|
| Where the scans start | per set, the files that start above the reagent ion, and their brightest peak |
| Cut, three tables | every file that holds the reagent ion, cut above each anchor and read again with the engine's own functions: the channels, the claims and the mass correction that differ |
| Channels on a probe | how tall each probe is beside the base peak and the file's faint peaks, and what the run made of its peak |
| A limit off the noise | the files that would open each channel if its probe were asked for 10 times the file's faint peaks, beside those that open it now |
| Files that start above, three tables | the limit a full scan would have set, estimated from the sets of the same reagent that hold the ion, and the probes, rows and claims under it |
| Opened unseen | the channels whose probes the scan could not show, and the rows committed through them |

- **The cut is read twice:** at its own base peak and at the whole scan's. What
  goes away at the whole scan's passed on the lower limit alone. A channel the cut
  opens that way may still be there: its probe's height over the file's faint peaks
  is printed beside it.
- **`--more FILE`** adds sets from another env of the same dev stack, for reagents
  and windows the bench lacks: `{"env": NAME, "sets": {"A": [SAMPLE, ...]}}`, each
  sample by its newest completed in-app run. The file holds sample ids, so keep it
  out of the checkout.
- **The `check` lines** compare the channel verdicts and the claims it works out
  with the ones the runs stored. On a card of this engine they agree exactly; on
  runs of an older one the claims can differ.

## The bench's home

`$MASCOPE_PATH/.runtime/bench`, or `--home` or `MASCOPE_BENCH_HOME`:

| path | what |
|---|---|
| `manifest.json` | the manifest the last `init` built from |
| `state.json` | env, slot, the last build `init` started, what was seeded, every sample by set with its build, the reference pin, the cards, develop's baseline card |
| `creds.json` | the bench account, made on the instance's first start |
| `bench.env` | `MASCOPE_URL` and an SDK token (`MASCOPE_ACCESS_TOKEN`) for the instance |
| `worktree/` | the git worktree the backend runs from; a run removes it when it is done, and the next command checks its build out again |
| `logs/` | one backend log per start |
| `bench.lock` | held by the bench command that runs; it names the command, its pid and since when |
| `queue/` | one ticket per command waiting for the lock, numbered in the order they asked; `queue.lock` guards it |
| `state.lock` | held around each write of `state.json`. A reuse records its card without the bench's lock, so every command reads the state again under this one and writes only its own keys: `init` the build, the seeds and the sets, `reference` the pin's record, a run the cards and the baseline |
| `backend.pid` | the pid of the backend a command started, while it runs; how an earlier run's backend is told from a stranger on the port |
| `cards/<ref>/<timestamp>/` | one run's card, diff, summary, run log and inputs |
| `reference-levels/<run id>.json` | the reference's levels read through the detail route, by assignment id, one file per reference run; each card adds the rows it read with a level, never one whose read failed or answered with no level ("The card", above). A run's rows do not change, so the file holds for as long as the run does |
| `reviews/<timestamp>.csv` | a review sheet: the engines' top disagreements, and the verdicts given on them |
| `reference/peaky/` | the clone of peaky the pins are installed from |
| `reference/src/<pin>/`, `reference/tools/`, `reference/bin/` | the exported tag and its tool environment |
| `reference/installed.json` | the pin and commit installed |
| `reference/runs/<pin>/<set>/<sample>/` | each sample's ledger, manifest and peaky log |
| `reference/runs/<pin>/batch/<set>/` | a set's batch runs, one folder per batch (`<batch id>/`) with its run and peaky log, and `published/`, the ledger published per sample |

The runtime home is private to the box. The sample ids and a private
manifest's names stay there, never in a checkout.
