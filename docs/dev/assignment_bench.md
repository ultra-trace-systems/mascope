`ULTRA TRACE MASCOPE - DESIGN DOC - ASSIGNMENT BENCH`

# The assignment bench: both engines on demand, on the agent box

- **Status:** building
- **As of:** 2026-12-21
- **Tracked in:** [Assignment quality plan](https://linear.app/ultra-trace/project/assignment-quality-plan-553f4854192c) (Linear, milestone 6: MAS-64, MAS-835 to MAS-841, MAS-849, MAS-955, MAS-1055, MAS-1057, MAS-1140, MAS-1256, MAS-893; the card on the level and the truth sets are milestone 1 of [Assignment levels](https://linear.app/ultra-trace/project/assignment-levels-18ca39f7f49b))
- **What:** One command on the agent box that runs a branch's in-app assignment engine beside peaky at a pinned release on fixed sample sets, prints the plan's metrics as a card, and posts it on the PR; a worker runs it in its own session.

## 1. Why

The [assignment quality plan](assignment_quality_plan.md) measures every
step on fixed sample sets with the reference engine's run beside the
in-app engine's. Until now that measurement has been the plan owner's
pass: deploy the branch to the testbed, run the engine on the sets, run
the comparison tool, compute the metrics the tool does not, paste the
table into the measurement log. It takes an afternoon, it needs the
testbed, and it is the one thing an agent building a step cannot do, so
an agent's PR carries unit tests and an as-built note but no reading of
what the change did to the ledgers.

Two facts settled on 2026-11-11 make a bench worth building now. The
assignment in Mascope is developed in parallel with peaky until it reaches
a stable state; peaky's pipeline stays mostly as it is, with adjustments to
its evidence ladder. So the comparison is the daily instrument for months,
not a gate run a few times. And the agents build the steps, so the
instrument must answer them, on their own, without a login to the machine
it runs on.

The bench runs on the agent box, never on a workstation: a reference run
over a gate set is minutes of several cores and gigabytes of memory
([`peaky_mascope_boundary.md`](peaky_mascope_boundary.md) measured it), and
the box already holds the agents, the fleet regression corpus store, the
demo bundles and the replay tool that builds any ref into an instance
slot of its own.

## 2. What the bench is

```mermaid
flowchart LR
    A["worker, in its session: bench run <branch> --post <pr>"] --> R["bench run"]
    R --> B["build the ref, start it on the bench slot"]
    B --> E["in-app engine on every set, decoy arms"]
    P["peaky at the pin, published once per set"] --> C
    E --> C["compare_runs --card --gate --baseline"]
    C --> S["scrub: set letters only"]
    S --> K["card + diff vs develop"]
    K --> M["one PR comment, edited in place on a re-run"]
```

- **The sets** are fixed sample sets the bench instance holds, named by a
  letter, each with its chemistry (ionization mode, profile, lists) and its
  instrument class; section 4.
- **The reference** is peaky installed at a tagged release, run once per
  set per pin and published into the bench instance through the import
  contract, so both engines' runs sit in one store; section 5.
- **The card** is the plan's table, G1 to G14, the mass-error row, the
  reason coverage and the decoy arms, computed as code from the two runs,
  with a pass-or-fail line against the stage targets and a diff against
  develop's last card; section 6.
- **The ask** is a command in the worker's own session, and the answer
  one comment on its PR; section 7.

The bench judges a change the way the plan judges a step. It does not
decide what is true: the reference is read, not targeted (decision 18),
and the truth corpus's card ([`peaky_mascope_boundary.md`](peaky_mascope_boundary.md)
section 4) joins the bench's card when the corpus baseline exists
(step 4.20).

## 3. Where it runs

The agent box, where the agents run and where the fleet corpus store is
canonical (decision MAS-835, 2026-11-11; the LAN host keeps a nightly
mirror of the store and the demo bundles, and runs the same command off
them for the plan owner when wanted, but it is not a bench the agents
reach). The corpus tool's `replay` already registers a free instance slot
in the agents' runtime home,
builds a ref into a worktree, loads the corpus into the instance and
purges everything afterwards. The bench keeps what the replay throws
away: one persistent instance, env `bench`, whose database and filestore
hold the sets, and against which every `bench run` deploys a ref. A run
builds the ref into a worktree, migrates the bench database forward with
the ref's alembic (a ref older than the database's head is refused),
starts the ref's backend on the bench slot, runs, compares, and stops the
backend and removes the worktree. The instance stays. One run at a time.

Everything that could name a site stays on the box: the manifest that
names the sets' files, the state file with the sample ids, the cards. The
repository carries the tool, a public manifest for the demo dataset (the
one set that can also run in CI), and this note. The box's folder layout,
its env file and the private manifest are described in the testbed notes
outside the repository, as the gate's are.

The bench shares the box with up to four workers and their test suites,
so one run at a time, behind a lock, with a time budget per set. The
alternative, the LAN host with a trigger an agent could reach without a
login there, was weighed in MAS-835 and set aside: a watcher, a second
`gh` login and a label protocol for what is otherwise one command.

## 4. The sets

Decided 2026-11-11 (MAS-836): the bench starts with the demo dataset
alone, the published bundle at the CLI's default version, named in the
manifest by bundle version and sample name, nothing copied; its manifest
is public, in the repository, and it is the set that also runs in CI. The
other sets are a separate task (6.8, MAS-849): the plan owner names the
files, one set per chemistry and instrument class the plan judges
(uronium Orbitrap sparse and dense, labelled nitrate, bromide Orbitrap,
bromide and nitrate TOF, the charge-transfer source) drawn from the fleet
corpus, and the gate sets A to L where the corpus lacks them, which the
de-identified testbed copy on the agent box already holds. A set's files
live in the fleet corpus store, canonical on the agent box and mirrored
nightly to the LAN host, so they are on both boxes with no copy step of
the bench's own; a file not yet in the store enters through the corpus
inbox and the owner's promote, and the private manifest names it by
object hash. The gate sets stay the plan owner's gate on the testbed until
one parallel pass shows the bench's sets read the same way; then the card
is the plan's measurement.

Data that is not the fleet's stays out of the corpus store. Published or
shared research datasets, with the peak lists their authors assigned, give
the bench chemistries and TOF instruments the demo lacks. The corpus store
is the wrong home for them: every corpus replay reads the whole store, and
such a set's ionization mode would also route the fleet's files. They sit
in a folder on the agent box with the private manifest, which names each
file by its path in that folder and its hash, and seeds their mode from a
seed file of the corpus seed's shape in the same folder. `init` checks each
file's hash before it uploads it. The first such picks (2026-11-17, the plan
owner's, under 6.8) are three nitrate TOF sets and one nitrate Orbitrap
set, 24 samples. The authors' peak lists are not loaded into the bench's
instance, since the engine reads a batch's own target collections as known
targets and a list attached there would hand it the answers; the card reads
both engines against them instead (section 6).

The hand-over's truth sets (MAS-1632, decided in MAS-1737) are the files its
final runs assigned, 1,442 of them in 24 sets, with their modes as the
servers held them (MAS-1749). They sit in a private folder of their own on
the agent box, beside the hand-over's files, with a manifest, a seed and the
reference's settings of their own. Each is off the default card, sits in a
batch of its own, and is scored by the hand-over's pinned scorer on three
columns: the in-app engine read off its batch ledger after one pass, the
reference live with the hand-over's settings, and the reference's archived
final run. Until the epic that adds them reaches develop they run on a second
bench (`--home`, `--env`); the shared bench takes them in with its owner's
`init` after that. The README's "Truth sets" has the rest.

The manifest (step 6.2) names, per set: its letter, its files, its
ionization mode and profile, the target collections and reference lists to
seed, the instrument class, and the window the reference is run at (the
TOF sets at 8 and 25 ppm, as the gate ran them). `bench init` builds the
instance from it and verifies every sample resolved a mode and has peaks,
because a fresh instance has no ionization modes and silently assigns
nothing.

As built (6.2, `tooling/assignment_bench/`): the demo manifest holds the
demo bundle's MS1 acquisitions as two sets, one per chemistry, `Db`
(bromide, 80 files) and `Du` (uronium, 81 files); its four MS2
acquisitions are left out. A set is named by the gate card's rule (an
upper-case letter, then at most a digit or a lower-case letter, then at
most a sign), so the bench's state can feed the card. `init` uploads each
file with its SHA-256 and finds its sample file again by that hash, keeps
its state in the runtime home (`$MASCOPE_PATH/.runtime/bench`, a copy of
the manifest beside `state.json`) and stops the backend when it is done;
the instance's database and filestore stay.

## 5. The reference at a pin

Decision 29: the reference is read at a tagged release, never at a main
commit or a pre-release, except one the decision names: `v0.11.0b1`, the
state peaky was handed over at (2026-12-14). A pin means the tag's locked
dependencies (decided 2026-11-22, MAS-862): peaky is installed with the tag's own `uv.lock` as constraints,
so `mascope-tools`, the library both engines score with, is the version
the release was cut and tested with, and a reinstall reproduces it. Step 6.3 installs peaky at the tag into its own tool environment
under the bench folder, runs it per sample of every set with the set's
profile and window, and publishes the runs into the bench instance with
the engine badge `peaky` and the version string, cached by pin, set,
sample and library version. `bench reference --pin` at the next release is
step 5.1's refresh, and the sets whose reference changed are listed for
the boundary review the plan owner writes. Since step 5.6 a batch import
row carries the engine's own tier, so the bench wants every tier
published, not only the reference's Assigned rows; where the pinned peaky
cannot do that, the bench publishes per sample and the ask goes to peaky's
owner through 5.1.

As built (6.3, `tooling/assignment_bench/reference.py`): `bench reference
--pin vX.Y.Z` refuses anything but a release tag or a pre-release named in
`NAMED_PRERELEASES`. It clones peaky into the bench's home, exports the tag's tree and installs it with `uv tool install
--python 3.12` into a tool environment under the bench folder, constrained
by the tag's `uv.lock` (exported with `uv export --frozen --no-dev
--no-hashes --no-emit-workspace`; a tag with no lock is refused, MAS-862). The installed
peaky is asked for its version string, the `mascope-tools` version it
scores with, and which of the sets' profiles it knows. Each sample then runs
alone through `peaky assign` with its set's profile and window, and
`peaky publish` imports the ledger with that version string. The pinned
0.9.0's per-sample publish already carries every role and peaky's own tier
(`engine_tier`) on its M0 rows, so no ask of peaky's owner was needed. The
cache key's "library version" is the installed `mascope-tools`. Before
MAS-862 peaky's own dependency range let it move under one tag (v0.9.0
resolved 2026.11.4 on 2026-11-12, where its lock names 2026.9.30); the
lock now holds it, and `installed.json` records the lock's digest. A
reference block published from another lock, or from an install made
before the lock (none recorded), is published again. A new pin lists the sets whose
reference changed, sample by sample, by a digest of each ledger row's
peak, role, formula, adduct and tier. peaky runs with the bench's URL and
token only: the caller's `MASCOPE_*` variables are dropped, so a sourced
testbed env cannot redirect it.

**The reference as its owner runs it** (MAS-1630, 2026-12-17). The release
is a batch engine: one mass axis per batch, the files merged, the levels
pooled per reading, and on a TOF no level without a fitted batch axis.
Peaky derives a level only in the batch's merge step, so a `peaky assign`
ledger carries none, and the hand-over's final run used switches and level
options other than peaky's defaults. `bench reference --pin vX.Y.Z
--settings FILE` runs `peaky batch` once for each batch a set's samples sit
in (a batch must hold the set's samples alone), with the switches,
`PEAKY_*` variables and level options a settings file names, and the name
universe it pins installed in the reference's peaky home (2026.11.1 on the
agent box). The file stays in the bench's private manifest folder, since a
run's switches can name a site; the final run's settings are there, read
off its batch command lines. The merged rows are published per sample: each
lands on the sample's own M0 peak it was merged from (the same reading,
else the same ion, else the nearest within the run's merge tolerance), with
the merged formula, tier and level. A peak the merge gave another reading
than the sample's own drops what the sample said of that reading, and its
m/z error is computed again for the merged ion; its isotopologue rows are
renamed for the merged reading when the ion is unchanged, and unexplained
when it is not, as peaky keeps them. An M0 reading the merge did not keep
is published as unexplained. A reference list the owner's run unlocked by a
keyword in a dataset's name is named in the settings file per set
(`--lists`), since the bench passes peaky ids. A sample the batch did not
assign gets no run, and the card leaves it out as having no reference. The
settings file's sha256 and the universe's version and lock digest are part
of the reference's key, as the lock is, and the card names them. The
per-sample mode stays, a regression guard on formula, role and tier; each
mode compares a new pin with the last block of its own.
`tooling/assignment_bench/README.md` ("The reference as its owner runs it")
has the file's format.

## 6. The card

Step 6.4 moves the metrics out of the planner's hands. Every metric of the
measurement log's table becomes a function in the comparison tool with
its definition quoted: G1 to G8 as the log states them, G9 to G14 from
the tier reasons and roles as the plan's stage 3 defines them, the
mass-error MAD, the reason coverage, the decoy arms. `compare_runs.py
--card` prints one card per set and one pooled, as markdown and JSON;
`--gate thresholds.json` marks each metric against its stage target and
prints the pass-or-fail line; `--baseline` diffs against a previous card
row by row.

The scrub is the card's last step and the repository's rule made
mechanical: the card names sets by letter and nothing else. A deny list
built from the manifest (sample ids, batch, dataset, workspace and
instrument names, host names) is checked over the card's text, and a
match refuses the card and names the token. Nothing leaves the cards
folder unscrubbed.

As built (6.5, `tooling/assignment_bench/run.py`): `bench run <ref>` checks
the ref out into the bench's worktree with `uv sync --frozen`, refuses it
when it does not know the bench database's alembic revision, and otherwise
migrates the database to the ref's head. It starts the ref's backend on the
bench slot with peak assignment on and eight uvicorn workers (four until
MAS-934), written into the env's own config layer, since an engine run is
CPU-bound in its worker. It leaves out a sample whose newest
reference run is not the one `bench reference` published at the pin, and
runs the in-app engine on every other sample with no run config, the
engine's own defaults (with `--config`, a run config of the caller's on
every run, each run checked to have taken it, the card saying so and never
the baseline: MAS-893, the README's "A run config"); `--decoys` adds the arms of the set's class (9 ppm
either way and the swapped adducts on an Orbitrap, 0.35 Da and the swapped
adducts on a TOF), each against that run. A set has a time budget of its
own; one that runs out is left off the card whole. After the runs it checks
that each sample's newest in-app run is this run's and its newest reference
run still the pin's, since the card reads the newest. The card is made by
the comparison tool of the checkout the bench runs from, never the ref's,
and on a card that tool now reads a decoy arm only where its control is the
run the card reads. The comparison has no budget, since its time grows with
the rows it reads; one that writes nothing for 30 minutes is stopped. The
bench gives the tool a deny list of every name and id the instance holds,
then scrubs what the tool wrote again before it moves it into
`cards/<ref>/<timestamp>/`. The private run log and the comparison's input
stay beside it. `--baseline` diffs against develop's rolling baseline,
which a run of develop's head with `--baseline` replaces when it read every
set with nothing left out; a run of some sets diffs those sets' columns
only. The backend is stopped and the worktree removed after every run,
including a failed one, so `bench reference` now checks its own build out
before it starts a backend.

The authors' lists. A set drawn from a published or shared study comes
with the peak list its authors assigned. On 2026-11-17 a one-off script
read the in-app engine's assigned tier, run blind, against such lists: on
Orbitrap data the lists held 36 of its 38 formulas on one dataset, 6 of 6
on another and about 46% on a third whose list has only 345 ions; on TOF
data 21 of 71, and the engine's coverage of the lists was low. The card now
takes that reading as code, for both engines. A set's manifest names its list as `truth`, a JSON list
of neutral formulas in the private folder named by its path and hash, so a
list that changes is a manifest that changes. `init` reads it into the
bench's state and nowhere else: it is never seeded into the instance. `run`
hands it to the comparison, and the set's column gains, per engine, the
share of its assigned monoisotopic formulas the list holds, the share of
the list it assigns, and the share it commits at assigned or candidate,
with the list's size. The reference is read at its own tier, as G2 reads
it. Formulas are compared by element counts (the sources write them in
different orders) and counted distinct over the set's samples, the pooled
column adding each set's counts against its own list. The lists are not
exhaustive: the authors assigned what their study needed, so a formula off
the list is not wrong, and a share of the list is not a recall. They are
readings, gated by no target, and the card says so above its table. Unlike
the truth corpus's hold-outs, the lists stay readable to the agents' account:
they are published, nothing is gated on them, and `bench run` reads them in
the agent's own session (the plan owner's call, 2026-11-17).

The gate against develop (MAS-1056). From 2026-11-13 develop itself
missed five gated readings, so every card read `FAIL`, whether a PR changed
nothing, added a miss or fixed one, and each reviewer diffed the misses
against develop's card by hand. A card diffed against a card of develop now
splits its misses into the ref's new ones, develop's, which both miss, and
the ones the ref fixed; a shared miss the ref makes worse by more than the
metric's noise is new. Its verdict is `PASS for this ref` with no new miss,
and the line always counts develop's misses. Two cards of one commit read
alike on every gated metric, so the noise is 0 (`thresholds.json`). A card
of develop's head, or one with no baseline, keeps the absolute line, so the
nightly card still fails while develop misses the stage gate. Whether a PR
card may read `PASS` while develop misses is the plan owner's call; it is
built that way, with develop's misses always on the line. On a PR whose
merge base is newer than the rolling baseline, the card is now diffed and
judged against the newest card of develop behind the PR's head, and names
its commit, where it gave no diff before.

The batch arm (MAS-1140). The bench judged the in-app engine one sample at
a time, so nothing a batch decides reached a card: the isotope-line owners
(strips and stamps), the known species and the water ladder, the series,
and what the batch's untargeted search adds. Develop's card of 2026-11-22
read G4 at 22.7 % on Db and 0 on Du and the nitrate sets, and G6 at 1,607,
1,781 and 217 main peaks on reference isotopologues: both are what the
batch stages decide. `bench run --batch` reads them. After a set's control
runs (and its decoy arms), each sample runs once more; one pass of the
batch stages runs on the set's batch with every sample folded first, from
those runs; then every sample runs again, and those runs read the batch's
decisions as declared inputs (MAS-985). The extra run before the pass is
there because two stages, the strip and the known species, rewrite the
stored rows of the runs the pass folded: folded from the control, the
control would no longer be what a run without the arm reads. The card reads
the control and the runs after the pass by name, side by side: every
reading in both, and the rows that moved, counted by the batch decision
each cites. The gate judges the control until the plan owner says
otherwise; the decoy arms stay on the control; readings that live on the
batch peak alone (co-variation, the batch checks, blends, the ratio grade)
are on no sample's row and so on no card (MAS-909). On the demo's bromide
Orbitrap batch the series lifts lone peaks to assigned, and G12 read 1,392 on
the arm (MAS-1208); the plan owner ruled the series corroboration enough
(MAS-1255), so G12 now exempts a series-anchored row as the tiering rule
does, and the lines under it count the lifted rows and how the reference
reads them beside the run's other assigned search rows (MAS-1256), on a
column whose runs hold any, the arm's. A pass that is refused,
fails, is cancelled or ends with a stage stale, a set over its budget, a
sample in no batch or a batch two sets share leaves the arm off that set's
card, named with why, and the control stands. A pass writes decisions a
later run's control would read, so a run with the arm dumps the database
before it starts and puts it back after, whatever the ref; `run.json` keeps
both times, and each pass's run, its minutes per stage, whether it ended
current and what its fold could not read. A card with the arm serves a
request without it, not the reverse. The nightly baseline runs without it.

The card on the level (MAS-1631). Decision 39 has the bench and the gates
measure on the level, the one statement of confidence a user will see, and
read the reference's level rather than its tier
([`assignment_levels.md`](assignment_levels.md), *Measuring on the level*).
Each reading that counted the rows at assigned, G1, G2, G6, G7, G9, G11 and
the authors' lists, now has a twin that counts the rows at level 4 or above,
beside it on the card; the reference's rows are counted at its own level. The
card reads that level off the ledger's `engine_level`, which the import takes
on the reference's scale 0.13 verbatim, its 2c and 4c and its buckets
`reagent` and `NA` included. A run published before that states it only in
its provenance, and the card reads it there, one detail read per reference M0
row, so the runs at the hand-over's tag need no new publish. Until Mascope
states the reference's scale (MAS-1634), the card reads the reference's 4c as
Mascope's 4b, its 4b and 4a as 4a and its 2c as 2b, on the card only. Beside
the twins, each engine's share at 4 or above, the reference's levels on
Mascope's scale, and on the peaks both read as the same formula, how the two
levels stand. The tier's readings stay on the card, labelled *on the tier*,
and their targets become readings, until the tier leaves the user's view
(MAS-1637). Four readings on the level carry a target (decision 44,
MAS-1654; `assignment_levels.md`, "The card's targets"); the others are
readings. A TOF's per-file reference rows read `NA`, not assessed, so its
reference readings on the level read `-` until the reference runs as a batch
(MAS-1630).

A branch with a migration of its own moves the bench database to its
revision, and develop is then refused until that migration is on develop;
one that never lands leaves the bench where only `init --rebuild` brings it
back. The brief's rule, kept as written; the options are #3171.

## 7. The ask and the answer

Decided 2026-11-11 (MAS-835): there is no trigger. An implementer whose
brief asks for a card runs `bench run <branch> --post <pr>` from its
worktree once CI is green; the reviewer re-runs it on the PR's head. The
command posts the scrubbed card's headline, gate line and diff against
develop's baseline as one PR comment, edited in place on a re-run so a PR
carries one bench comment, under the worker's own identity, the one that
writes every other comment the agents make; no token is added anywhere. A
nightly user timer on the box runs develop's head for the baseline card.
The agents' skills learn the step in the ops repository (6.7), and the
brief shape gains a `**Bench.**` line naming the sets and the metrics
that must hold. The options set aside, a PR label polled by a watcher on
the LAN host, a forced-command SSH key from the agent box, an agent
worker on the LAN host, are recorded in the decision.

As built (6.6, `tooling/assignment_bench/post.py`): `bench run <ref> --post
<pr>` reads the PR with `gh` before it takes the lock and refuses one whose
branch lives in a fork. It diffs against develop's baseline as `--baseline`
does. A baseline older than the PR's merge base with develop gives way to
the newest card of develop behind the PR's head (MAS-1056), often that
baseline itself. Every such card is at or behind the merge base, so what
develop merged after it can still show as new or fixed; the run log says
so and the comment names the card's commit. Where the baseline is not at
the PR's merge base, behind it or ahead of it, the comment says so in one
sentence under its baseline line, with the count of develop commits
between the two, and `diff.json` keeps it as `baseline.merge_base`
(MAS-1070, #3362). The verdict is unchanged: marking such a miss "may be
develop's", or keeping a develop card at each merge base, is set aside
until the count of how often it happens says it is worth it. With no such card the comment says which baseline
and which merge base, and nothing is diffed. The comment starts
with a fixed marker, and a re-run edits the first marked comment it may
edit, so a PR carries one bench comment. It holds the ref and its commit
(and whether that is the PR's head), the reference's pin, the samples read,
the gate line, the headline table (the samples read and every gated
reading, a set per column), the baseline line with the headline readings
that moved, the decoy rows per tier whose count changed (MAS-1516), what
was left out, and the whole card and each set's card
collapsed. A card the scrub refused posts the file and the kind of name it
held (an id, a raw file's name, a host, a name the instance holds), never
the name; a run that stopped on an error, or whose comparison wrote no card,
posts what stopped it and its tail. The whole comment is scrubbed again with
the run's deny list before it is posted, and one the scrub refuses is
replaced by the refusal. The nightly baseline is the user units
`tooling/systemd/bench-baseline.{service,timer}` (section 10).

## 8. The steps

| step | Linear | what |
|---|---|---|
| 6.0 | MAS-835 | Decision: the box and the ask (taken: the agent box, no trigger) |
| 6.1 | MAS-836 | Decision: the sets (taken: the demo dataset first) |
| 6.2 | MAS-837 | `bench init`: the instance from a manifest (built: `tooling/assignment_bench/`) |
| 6.3 | MAS-838 | `bench reference --pin`: peaky at a tag, published per set (built: `tooling/assignment_bench/reference.py`) |
| 6.4 | MAS-64 | the gate card as code: metrics, thresholds, baseline, scrub (was 4.4) |
| 6.5 | MAS-840 | `bench run <ref>`: build, run, compare, card, diff (built: `tooling/assignment_bench/run.py`) |
| 6.6 | MAS-841 | `--post`: the PR comment, and the nightly baseline (built: `tooling/assignment_bench/post.py`, `tooling/systemd/bench-baseline.*`) |
| 6.7 | MAS-839 | the agents' skills run the bench and read the card (the ops repository, OPS-91) |
| 6.8 | MAS-849 | more sets after the demo set: from the fleet corpus and the gate sets (the owner's picks) |
| 6.6 fix | MAS-1055 | the lock as a queue, a clean end on a signal or a lost starter, a stale backend stopped, a failure as a line under the card, `bench.py post` (built: `tooling/assignment_bench/stopping.py`, `bench.py`, `run.py`, `post.py`) |
| 6.6 reuse | MAS-1057 | a head whose engine inputs a complete card was made of gets that card without a run: the engine digest, `--fresh`, the reuse line on the PR (built: `tooling/assignment_bench/run.py`, `bench.py`, `post.py`) |
| 6.9 | MAS-955 | the authors' lists on the card: both engines read against a research set's published peak list (built: `tooling/assignment_compare/metrics.py`, `truth` in the manifest) |
| 6.10 | MAS-1140 | `bench run --batch`: each set's batch assigned, the samples carded as the batch left them beside the control (built: `tooling/assignment_bench/run.py`, `tooling/assignment_compare/compare_runs.py`) |

6.4 started on 2026-11-11 against the testbed's existing runs; 6.2 starts
on the demo manifest, 6.3 waits for 6.2, 6.5 for all three, 6.6 for 6.5,
6.7 for 6.6, 6.8 for 6.2 and the owner's picks. The plan's steps that
need a bench reading (4.3, 4.7, 4.8, 4.10,
4.13, 4.14, 4.15, 4.18, 4.2d, 4.20) are blocked on 6.5 or 6.6 and start
when it exists.

## 9. What the bench is not

- Not a truth. Agreement with the reference, with an authors' list and
  the plan's intrinsic metrics are readings; an authors' list is what a
  study needed, not every compound in its spectra; the truth corpus's precision and recall join the
  card when the baseline exists and are read then, once, over everything
  merged before (decision 34).
- Not a port of peaky's scorecard. The decoy arms are Mascope's own since
  step 5.2; the metrics are the plan's; the reference's own card stays
  peaky's.
- Not a second testbed. The gate sets and the chemist's readings stay on
  the testbed and in the plan owner's hands until the bench's sets are
  shown to read the same way; after that the testbed is the owner's
  instrument for the stage gates and the bench is everyone's for the steps.
- Not a place for a name. A set is a letter; a card that holds anything
  else is refused.

## 10. Operations

On the agent box, in the agents' runtime home: a bench folder with the
private manifest, `state.json`, the reference's tool environment, the cards
and the lock; an env file holding the bench instance's URL and SDK token,
beside the testbed copy's; a user systemd unit for the nightly baseline;
the guard's allow rows for the bench commands. The units' install is below;
the box's other paths and the guard's rows are in the testbed notes and the
ops repository's handbook, not here. The repository's README under `tooling/assignment_bench/` says how
to run the commands against any instance and how to ask for a card.

- **The bench folder** is `.runtime/bench` in the runtime home
  (`MASCOPE_PATH`), private to the box, mode 700. Each run adds
  `cards/<ref>/<timestamp>/`: the card, the diff and `run.json`, scrubbed,
  which are what may leave the box, and `run.log` and `work/`, which name
  samples and never do. `state.json` lists the cards and names develop's
  rolling baseline. `bench review` adds `reviews/<timestamp>.csv`, a sheet
  of the engines' top tier disagreements and the verdicts given on them,
  which names samples and never leaves the box (step 4.3 of the plan).
- **The env file** is the folder's `bench.env`: `MASCOPE_URL` and an SDK
  token, written afresh each time a command signs in. A run sends its
  assign requests with that token, which outlives a signed-in session, and
  hands the comparison that URL and token alone, with every other
  `MASCOPE_*` variable of the caller dropped.
- **The lock** is the folder's `bench.lock`: one bench command at a time.
  A run waits for it, naming the command that holds it; `--no-wait`
  refuses instead, and `init` and `reference` refuse unless given `--wait`.
  The waiters take it in the order they asked, through numbered tickets in
  the folder's `queue/` (MAS-1055: `flock` alone woke them in no order, and
  a run waited two hours behind five later ones).
- **A run that is stopped** (SIGTERM, SIGHUP, Ctrl-C, or its starter gone)
  ends through its cleanup: the backend stopped, the database put back, the
  lock freed, a `stopped` `run.json`. A backend that an earlier run killed
  outright left on the port is stopped by the next run; a stranger there is
  refused. A run with no card adds one line under the PR's bench comment,
  never over its card, and `bench.py post <ref> --pr N` posts a card that a
  run made but could not post (MAS-1055).
- **A card without a run.** A run first hashes the head's engine inputs:
  its tree but for the paths that cannot move a card (the frontend, docs,
  Markdown, changelog fragments, CI, the File Agent, tests, and tooling but
  the bench and the comparison), the caller's bench and comparison, and
  what the bench holds. A complete card of that digest, the same sets and
  the decoy arms where asked for is reused with no lock and no run, and
  posted with a line naming the commit it was made at. On 2026-11-19 the
  bench was busy from 10:27 to 21:41 on ten runs, much of it on heads that
  differed from a carded one only in a rebase or outside the engine
  (MAS-1057). `--fresh` runs regardless.
- **The nightly baseline** is the user units
  `tooling/systemd/bench-baseline.service` and `.timer`, installed in the
  account the agents run as, beside the testbed's service. At 01:30 the
  service moves a checkout kept for it alone to develop's head and runs
  `bench run origin/develop --baseline --decoys --fresh` from it, so
  develop's card is made by develop's comparison tool, made every night, and
  carries the decoy arms; it waits on the lock behind a run in progress. A
  run of develop's head with `--baseline` runs even without `--fresh`, so a
  unit installed before the flag runs fresh too. The arms run every night on
  develop, and on a PR only where the step touches scoring (the plan owner,
  2026-11-20): `--decoys` on a PR only when the brief's `**Bench.**` line
  asks, and a brief asks only where the step changes the scorer, the tiering
  rules, the mass gate, the rival or corroboration tests, or what a decoy
  arm reads. A card with the arms diffs its decoy rows against the
  nightly's; one without them compares the control readings, says in its
  baseline line that the baseline's decoy rows were not run on this ref,
  and keeps its verdict (MAS-1058). After a change to the unit, install it
  again from the repository and reload the user manager (below). Exit 1, a card that failed its gate, counts as success; a run
  that made no card fails the unit. The install, once, from a checkout:

  ```sh
  git -C "$MASCOPE_PATH" worktree add --detach "$MASCOPE_PATH/.runtime/bench-checkout" origin/develop
  mkdir -p ~/.config/mascope ~/.config/systemd/user
  printf 'MASCOPE_PATH=%s\nBENCH_CHECKOUT=%s\n' "$MASCOPE_PATH" "$MASCOPE_PATH/.runtime/bench-checkout" > ~/.config/mascope/bench-baseline.env
  cp tooling/systemd/bench-baseline.service tooling/systemd/bench-baseline.timer ~/.config/systemd/user/
  systemctl --user daemon-reload && systemctl --user enable --now bench-baseline.timer
  ```

  The weekly truth card (MAS-1632) is the units `bench-truth.service` and
  `.timer` beside these, which read the same environment file and run
  `bench run origin/develop --sets truth --fresh` every Saturday at 05:00:
  every truth set, as a control without the decoy arms, never the baseline.
  Install them the same way, once:

  ```sh
  cp tooling/systemd/bench-truth.service tooling/systemd/bench-truth.timer ~/.config/systemd/user/
  systemctl --user daemon-reload && systemctl --user enable --now bench-truth.timer
  ```

  The account needs lingering (`loginctl enable-linger`) for the timer to
  fire with nobody signed in, as the testbed's service does. `journalctl
  --user -u bench-baseline` has each night's console, and `bench.py
  baseline` the card it made.
- **An in-process run that matches the bench.** A worker that needs
  numbers a card does not hold (decoys at *candidate*, single rows, a
  variant's A/B) runs the engine in process. It must run it on a private
  bench, never on a copy of the box's `demo` env. That covers
  `mascope dev db clone --source demo` and every `pr-screens` instance.
  - **Why not the demo env.** The demo env keeps the peak stores of the
    bundle it was loaded from, and they are not refreshed. Two changes to
    detection came after the box's demo env was loaded (2026-10-22):
    - Since 2026-11-06 an Orbitrap store keeps each peak's scan counts
      (`n_scans`, `n_scans_total`). The fit reads a dim isotope line at its
      mean per scan and holds it to its predicted share. Without the counts
      it falls back to the response curve's wider band.
    - Since 2026-10-29 a peak the instrument flags as a side lobe is a
      satellite, and a load leaves it out.
  - **What that does to the numbers.** On Db, develop at `46c7a6fb4`
    commits 10,704 assigned main peaks on such a copy and 9,724 on the
    bench. 79 of the 80 samples have more on the copy, up to 30 each, and
    none has fewer. The decoy arms read high too: 159, 276 and 119 assigned
    on the copy against 156, 257 and 108.
    Copy one sample's store from a fresh ingest into the copy, and the run
    matches the bench's row for row. Remove the scan counts from those
    stores, and all 80 samples read 10,701: the copy's figure but for 3 rows.
    So the missing counts carry the gap, and the side lobes, about 11 more
    peaks a sample, carry 3 rows of it. Du's copy has 2,421 more peaks than
    the bench's (MAS-1517).
  - **The way.** Build a second bench of the set alone (`bench.py --home
    <folder> --env <env> init <manifest>`; the README's `--home` and
    `--env`). Use the set's block of the bench's private manifest. Pass
    `--ref`, the build the bench's `state.json` records for the set's
    samples. Db's 80 files ingest in about 3 minutes. Then:
    1. Check each sample's peak count in the new `state.json` against the
       bench's. Equal counts mean the same stores.
    2. Migrate the env's database to the head of the build under test
       (`MASCOPE_ENV=<env> mascope dev migrate upgrade <revision>`).
    3. Run the engine in process: a Python script run with
       `MASCOPE_ENV=<env>` and `MASCOPE_PEAK_ASSIGNMENT=1`, from the
       checkout of the build under test. It does this:
       - Sets the pool to 1+2, `pool_size` 1 and `max_overflow` 2:
         `db.db_cfg.pool_size, db.db_cfg.max_overflow = 1, 2` on
         `mascope_backend.db`, before `configure_database_engine()`.
         The box's Postgres serves every worker and a running card, and
         the default pool would crowd them out.
       - Awaits `configure_database_engine()`, then for each sample
         `service.assign_sample_peaks(sample_item_id=..., config=...,
         independent_transaction=True, user_id=None, process_id=...)`,
         `service` being `mascope_backend.api.new.peak_assignments.service`.
         `config=None` is the control. A decoy arm passes
         `PeakAssignmentConfig(decoy={"mz_shift_ppm": 9})`, `-9` or
         `{"swap_adducts": True}`.
       - Reads the committed rows off the run id the call returns
         (`data.peak_assignment_run_id`).

       Never a pool below 1+2. At 1+1 the engine's nested checkout
       waits out the 120 s `pool_timeout`, and the run then goes on
       without the step it waited for and still reports success. The
       numbers are a degraded engine's, with no error. After each run the
       log must hold no `QueuePool` line; a control that takes minutes
       where it takes seconds is the same sign.
    4. Before calling the result the bench's, check its control against
       a card of the same build. Develop's Db control at `46c7a6fb4` gave
       9,724 assigned main peaks on such a bench, as its card did.

    The database is the worker's own, so per-row queries are fine. When
    done, remove all four things the bench made:
    - `mascope instance rm <env> --purge -y`: the env's slot and its
      filestore. Name the env: with no argument the command releases the
      current worktree's instance instead.
    - `mascope dev db drop --env <env> --yes`: its database.
    - the `--home` folder.
    - the dump step 2 wrote,
      `$MASCOPE_PATH/.runtime/database/backups/dev/mascope_<env>_*_pre-migration.dump`.
- **The cost.** On the agent box, with the backend's eight workers and
  eight samples at once, the engine takes about 17 minutes over the two
  demo sets and the card about 4, since it reads each committed row's rule
  records off its sample's ledger (MAS-847): about 21 minutes a run, at a
  load average of about 7 to 8 during the engine. Four workers and four
  samples at once took 27 minutes in the engine and 32 a run, at a load
  average of about 3.5 (MAS-934, the two cards identical). A ref from
  before the ledger's rule-record columns makes the card read each row's
  provenance with a request of its own (#3134), about 67 minutes more. The
  decoy arms add three engine runs per Orbitrap sample. The default budget
  is 120 minutes a set, for its runs; the card has none, and is stopped
  only when it writes nothing for 30 minutes. The truth sets are larger and
  have a budget of their own (the README, "Truth sets", "What it costs").

## 11. Open

- Settled by 6.3: peaky's repository is public, so the bench clones it
  with no credential; and the pinned 0.9.0's per-sample publish carries
  every tier (section 5).
- Whether the certified cylinder sets are in the corpus store (decision
  24's ground truth); if not, they are the first sets taken from the
  testbed copy under 6.8.

- The plan owner's, from MAS-1140: whether the parity gate judges the batch
  arm rather than the control (MAS-1116; the stage 4 gate, which first asked
  it, is retired), and whether
  the nightly baseline runs `--batch` (its cost is in the bench's README,
  "What it costs").

## Related documents

- [`assignment_quality_plan.md`](assignment_quality_plan.md): the plan the bench measures.
- [`assignment_quality_plan_log.md`](assignment_quality_plan_log.md): the metrics and their targets.
- [`peaky_mascope_boundary.md`](peaky_mascope_boundary.md): the boundary with peaky and the truth corpus.
- `tooling/assignment_compare/README.md`: the comparison tool the card is built on.
