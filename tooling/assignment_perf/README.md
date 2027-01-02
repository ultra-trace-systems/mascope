# Assignment timing

Times peak assignment's two uses on a copy of the demo dataset, so the
numbers can be measured again after a change (MAS-1179). The findings and
the tables are in `docs/dev/assignment_performance.md`.

- **Fold-in.** A batch of N samples is assigned and consistent. One more
  sample arrives the way ingest folds it (`auto_assign_sample_peaks`), and
  a pass of the batch stages brings the batch back to consistent. The time
  is the arrival's fold plus the pass.
- **Whole batch.** **Assign batch** from nothing: one pass that folds every
  sample first, then runs every stage.

`perf.py` runs both in its own process with the backend's code, against an
env's database and filestore. `profile_report.py` reads a py-spy profile of
such a run down to the functions. `storage.py` reads the database a run
leaves: what the ledger's tables hold and what a step wrote to them
("What is on disk" below). `repeats.py` runs a pass with the functions that
predict an ion's lines counted: how many of their calls ask what the pass
already answered ("What a pass does twice" below). None is the bench
(`tooling/assignment_bench/`): the bench reads what the engine decides, this
reads how long it takes and what it keeps.

## What a run records

Per step (the arrival's fold, the pass), per batch stage, per judging of a
sample and per pipeline stage inside a judging or a fold:

- wall time, and CPU time beside it: CPU over wall is the number of cores
  busy, so 1.00 means one core worked and the others stood idle;
- the time spent executing SQL and the number of statements, and the reads
  that repeat a read already made in the same span, same statement and
  same parameters ("repeated reads");
- the peak resident memory of the process while the span ran.

The per-sample spans are a judging, a fold of one sample, and the batch
search's search of one sample (`sample_search`, MAS-1191), so a pass's
share of per-sample work reads off one run. The pipeline table names the
span each pipeline stage ran in (its `in` column). Since the
`sample_search` span, the batch search's pipeline stages are filed under
it rather than under `stage`: a table from a build before it and one from
after split those rows differently, so compare such builds on the step and
stage tables. A backend without the search function runs without the span.

The timers wrap the backend's functions from outside (`perf.instrument`);
nothing in the backend changes. A pass's own record of each stage's start
and end is kept beside them (`pass.stage_spans` in the JSON).

A fold-in or an arrival also records where the sample's peaks landed (on a
batch peak that already had a consensus formula, on one without, or on a new
one) and how many members the batch held before changed a decision: the
consensus formula, a tier, an isotope line, or a record: the series, a batch
check, a stamped line, a known-species claim, a water-ladder rung or a merged
line, with the verdicts nested in them. Measured numbers in those records
(an r, a ppm, a share, the files holding a species) are not decisions and are
not compared, nor are the co-variation and the flat-series flag, which are
readings. While a pass runs, the script keeps its copy of the ledger's
decisions on disk (`<out>.digests/`), so the pass's peak memory is the
backend's.

**A run that did not do what it timed is refused.** Ingest skips a fold it
may not run and swallows one that fails, so an arrival that landed no peak
in the batch, or a pass that did not end `success` (`partial`, `cancelled`,
`skipped`), still writes its JSON and tables, marked "Not a measurement",
and the command exits non-zero. The step table names each step's outcome:
`pass (success)`, `arrival fold (1669 peaks landed)`. A renamed backend
function the timers wrap stops the run before it starts.

## Recipe

From a checkout with `uv sync --all-groups` done and the dev stack up. Each
measurement needs an env of its own: a copy of the demo env, migrated to the
checkout's schema. Nothing else may write in it while a run goes.

```sh
export PYTHONUTF8=1
uv run mascope env create perfbase
uv run mascope dev db clone perfbase --source demo --yes
cp -r "$MASCOPE_PATH/.runtime/env/demo/filestore" "$MASCOPE_PATH/.runtime/env/perfbase/"
MASCOPE_ENV=perfbase uv run mascope dev migrate upgrade
# then one env per run, cloned from perfbase the same way (db clone + filestore copy)
```

The batch is the demo's largest, its uronium batch (81 samples). `limit`
keeps its first N samples in acquisition order and moves the rest into a
holding batch of the same dataset; an arrival moves the earliest held sample
back in.

```sh
B=<the uronium batch's id>
export MASCOPE_ENV=perf80
uv run python tooling/assignment_perf/perf.py limit $B 80
uv run python tooling/assignment_perf/perf.py whole $B whole80.json    # Assign batch, from nothing
uv run python tooling/assignment_perf/perf.py foldin $B foldin80.json  # the 81st sample arrives
uv run python tooling/assignment_perf/perf.py table foldin80.json --start whole80.json
```

Arrivals one after another, for how much one arrival changes and what
deferring the batch stages costs (`--every 1` a pass after each arrival,
`--every 5` after every fifth and the last, `--every 0` none, the fold
alone):

```sh
uv run python tooling/assignment_perf/perf.py limit $B 4
uv run python tooling/assignment_perf/perf.py whole $B start.json
uv run python tooling/assignment_perf/perf.py arrivals $B every1.json --count 16 --every 1
# in a second env made the same way:
uv run python tooling/assignment_perf/perf.py arrivals $B every5.json --count 16 --every 5
uv run python tooling/assignment_perf/perf.py converge every1.json every5.json
```

What would cross a process boundary for each judging, if the samples of a
stage were handed to a pool of worker processes (MAS-1191). `crossing` lands
one held sample and runs a pass, as `foldin` does, on a copy that `whole`
left consistent. For each judging of that pass it pickles what goes in (the
context `batch_rejudge.rejudge_sample` hands the stages, and the sample's
kept-measurement entry) and what comes back (the result rows and the kept
entry), and records the bytes and the seconds to pickle and read back. It
is a run of its own, never a timed one: the pickling slows the pass it runs
in, so its step and stage times are not a fold-in's.

```sh
uv run python tooling/assignment_perf/perf.py limit $B 20
uv run python tooling/assignment_perf/perf.py whole $B whole20.json
uv run python tooling/assignment_perf/perf.py crossing $B crossing20.json
```

It prints the median and largest of each part over the pass's judgings; a
part that would not pickle shows its error in place of the bytes.

Two envs' ledgers as they stand, without a run in either (for copies kept
from earlier runs):

```sh
MASCOPE_ENV=perfa uv run python tooling/assignment_perf/perf.py digest $B a.json
MASCOPE_ENV=perfb uv run python tooling/assignment_perf/perf.py digest $B b.json
uv run python tooling/assignment_perf/perf.py diff a.json b.json
```

A profile, with py-spy (not a dependency of the repository; `uv tool install
py-spy`). Run the venv's Python directly, so py-spy traces the process that
does the work:

```sh
py-spy record --rate 20 --nonblocking --threads --idle --format raw \
  --output foldin80.prof -- .venv/bin/python tooling/assignment_perf/perf.py foldin $B foldin80.json
uv run python tooling/assignment_perf/profile_report.py foldin80.prof
```

Run the report from the checkout of the build that was profiled: it finds
Mascope's source files from its own path. A copy kept elsewhere prints
empty function tables, which are not zeros.

`--nonblocking` reads the process without stopping it, so the profiled run
keeps its timings. The report counts a frame as Mascope's when its file is
under the backend's or a library's `src/`; every other package, and the
standard library, is someone else's. cProfile is no substitute here: under asyncio it credits
time to the wrong callers, and it does not see the threads `to_thread` runs.

## What is on disk

`storage.py` reads the env's database through the backend's engine, so it
runs wherever `perf.py` does. A snapshot before a step and one after it say
what the step wrote:

```sh
S="uv run python tooling/assignment_perf/storage.py"
$S snapshot before.json --batch $B
uv run python tooling/assignment_perf/perf.py whole $B whole20.json
$S snapshot after.json --batch $B      # prints its tables; `table after.json` prints them again
$S diff before.json after.json
```

A snapshot holds, for each table of the assignment ledger (`LEDGER_TABLES`
in the script):

- its rows, its heap, its indexes and its TOAST relation, and the bytes its
  rows hold in their columns as stored. The heap and the TOAST over those
  bytes is how much of the table is space that rewritten rows left behind: a
  table of small rows reads 1.3 to 2 from the rows' headers alone;
- each index with the scans it has served since the database's statistics
  were last reset. A copy cloned for a run starts at zero, so an index at
  zero after the run is one that run never used;
- each column's stored bytes and how many rows hold a value, and for a JSON
  column the length of its text, which is what the application wrote before
  the database compressed it;
- a JSON column's top-level keys, ranked by the bytes of text under each.

Every other table is one row of totals, so the ledger's share of the
database reads off the same snapshot. With `--batch` it counts the batch's
samples, batch peaks and members, the passes kept and their snapshot rows,
and gives the ledger per sample and per member.

`diff` gives, per table, the rows inserted, updated and deleted between the
two snapshots, how many of the updates were made in place (a "HOT" update,
which writes no index entry), the dead rows left, and the growth of the
heap, the indexes and the TOAST; and the WAL written meanwhile. The WAL
position is the cluster's, every database's writes together: it is the
step's own only while nothing else writes on the box.

To see what fills one JSON column, descend into it. An array on the way
stands for its elements:

```sh
$S keys batch_peak_run summary --path stages.outcomes.data
$S keys batch_peak provenance --path batch_checks
```

The batch peak table is the one a pass writes over and over. `touches` runs
a pass as `perf.py` does, counting the rows each stage updates and the whole
rows it selects, by the function that asked; `records` dumps every batch
peak's records (the keys of `provenance`, and `continuity`), and `moved`
says how many differ between two dumps:

```sh
$S touches whole $B whole.json         # Assign batch, from nothing
$S records $B after-whole.json
$S touches again $B again.json         # every stage again, nothing changed
$S records $B after-again.json
$S touches foldin $B foldin.json       # one held sample arrives, and its pass
$S records $B after-foldin.json
$S moved after-whole.json after-again.json
$S moved after-again.json after-foldin.json
$S touches table whole.json            # prints a saved run's tables again
```

- Every stage stamps its record with the run's id and with its version, a
  count of the stage's runs. So `moved` counts three times: as stored,
  without the run ids, and without the version too. The last is what the
  stage read or decided differently; its fields are named, most moved
  first, with `[]` for a list's items.
- `again` starts at the first stage without folding. **Assign batch** on a
  batch where nothing changed has no stage to run and writes nothing.
- `again` and `foldin` start from the ledger as it stands. They are refused,
  with the reasons and before anything runs, where the pass would fold every
  sample first: after an engine version or the library changed, for example.
  Run `whole` first.
- The counts are of statements and rows, so they do not depend on the box's
  load. An update the database makes itself, for a foreign key, is in
  `diff` and not here.

The sizes are of the run's own database. Postgres reuses the space a
vacuum frees but does not hand it back, so a table's size is the most it
has needed, not what its rows need now; the counters are since the
statistics were last reset, which for a cloned env is its creation.

## What a pass does twice

`profile_report.py` names the functions a pass spends its time in.
`repeats.py` says how much of that time asks a question the pass has
already answered: it wraps the functions that predict an ion's lines
(`TARGETS` in the script) and counts, per function, the calls, the distinct
(ion, file) questions among them, and the ions asked at more than one file
with whether every file got the same answer.

```sh
R="uv run python tooling/assignment_perf/repeats.py"
export MASCOPE_ENV=perf4        # a copy `perf.py limit` cut to N, nothing assigned
$R whole <sample_batch_id> /tmp/repeats-whole.json
$R foldin <sample_batch_id> /tmp/repeats-foldin.json   # on the copy `whole` left
$R table /tmp/repeats-whole.json
```

Read it this way:

- **Calls that repeat one** are calls an exact memo kept through the pass
  would not make again: same ion, same file. Their seconds are what it
  would save of that function, at most.
- **Of them worked out again** are the repeats that took about as long as
  the question's first call. For a function with no memo that is all of
  them. For one that has a memo (`line_facts.predicted_envelope` and
  `predict_isotopes`, which ask through the pass's own) they are the calls
  the memo missed, and the rest of the repeats are its hits.
- **Calls for an ion answered at another file** are what the samples of a
  batch could share. **Of them one answer at all** says whether they can:
  the ions asked at several files whose answer was the same at every one.
  Where that is nearly all of them, the files' resolving powers differ by
  less than the lines do, and a memo keyed on something coarser than the
  file's own function would hit. Where it is few, only the fine structure
  (`predict_isotopes`, which reads no file) is there to share.
- A file is told apart by what its resolving power reads at four m/z, not
  by the object, so two judgings of one sample count as one file.
- The rows overlap: `predict_resolved_isotopes` calls `predict_isotopes`
  and `resolve_lines`. The seconds are inclusive and do not add up.
- The counting hashes every call's arguments and answer. The run is slower
  than a timed one and its seconds are not a pass's: time with `perf.py`,
  count with this.

A function that is renamed or moved fails the run at its start, naming the
target to update. A changed signature shows as a function whose every call
is one question; `test_assignment_repeats.py` holds the library's
signatures to the keys.

## The batch steps and their rivals

`steps.py` times the steps that measure a batch decision on a sample
(MAS-1363): the batch search's propagation, *Detect series*, an import and
the batch's own judging of a sample again. Each asks the formula grid for
the rivals of the readings it judges. Per step it records the wall time,
each sample's propagation or judging, and the rivals' split: the grid read
and its parts by function, the rivals' seeded pass, the readings' own
seeded pass, the readings the grid was asked of and the rivals measured.

The steps run in a pass's order, with one store of what the pass measured
(`KeptMeasurement`): the search, then every sample judged again; *Detect
series*, then every sample judged again; an import of the batch's own
consensus readings, which runs in no pass and so with no store; then every
sample judged with a new store and once more with it. A backend whose
propagation reads the pass's store (`kept_measurement.PASS_KEPT`) has it
set around the search and the series, as a pass sets it around a stage; an
older one runs them without it, and the JSON says which.

The demo env's batch has no ledger. `ingest` folds each of its samples as
ingest does, earliest first, which records the model each sample is measured
at; the store keeps nothing of a sample without one. On a batch `perf.py
limit` cut, it folds the samples the batch kept. Fold one env, then copy
it for each run: each run writes in its env.

```sh
export PYTHONUTF8=1 B=<the uronium batch's id>
MASCOPE_ENV=stepsbase uv run python tooling/assignment_perf/steps.py ingest $B
# one copy of stepsbase per build (db clone --source stepsbase, filestore copy)
MASCOPE_ENV=stepsa uv run python tooling/assignment_perf/steps.py run $B a.json --rows a.rows.jsonl
MASCOPE_ENV=stepsb uv run python tooling/assignment_perf/steps.py run $B b.json --rows b.rows.jsonl
uv run python tooling/assignment_perf/steps.py table a.json b.json
uv run python tooling/assignment_perf/steps.py rows a.rows.jsonl b.rows.jsonl
MASCOPE_ENV=stepsa uv run python tooling/assignment_perf/steps.py state $B a.state.json
MASCOPE_ENV=stepsb uv run python tooling/assignment_perf/steps.py state $B b.state.json
uv run python tooling/assignment_perf/steps.py diff a.state.json b.state.json
```

To run two builds side by side, run each from a `git archive` copy of its
commit, with `PYTHONPATH` naming the copy's `server/backend/src` and each
`libraries/*/src`, and this script from either: it finds the backend by
import. `rows` compares every judged row of the two runs, step by step:
tier, level, density, rival set and identification level. `diff` compares
what the batch stores after them: every member's columns, the levels kept on
members included, every anchor's but its records and times, and
`perf.py`'s digest of the records. With `--rows`, the files run to a few
hundred MB each at N = 81.

On the uronium batch at N = 81 a run takes about an hour on the agent box
under its usual load.

## Reading it

- A run's wall time depends on the box's load. Each JSON records the load
  average at its start and the CPU count; compare runs made under like load.
  Two runs made one after the other agree within about 5 % per step, and
  within 6 % on a stage (the note's section 2.1 has the pairs); two made
  side by side, each slowing the other, can differ by a third.
- On develop at the third measurement (MAS-1199, after #3697), `whole` at
  N = 80 takes about 36 minutes on the agent box and `foldin` about 20
  minutes more.
  Runs in separate envs can go side by side, though each slows the others.
- The demo's names never go into a PR or an issue: the tables name stages,
  steps and functions, and N.
