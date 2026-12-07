# Demo dataset & end-to-end reproducibility

Mascope ships a public **demo dataset** so a newcomer can install Mascope and
immediately explore real data, and the same artifact powers an **end-to-end
reproducibility test**. One artifact serves both: the raw instrument files are
the single source of truth, and everything else, an instant-load database
snapshot and the golden outputs the reproducibility test asserts against, is
_derived_ from them by a documented, repeatable build. The local entry point is
one command: `mascope demo`.

## Contents

- [The demo bundle](#the-demo-bundle)
- [Where it lives](#where-it-lives-zenodo)
- [The `mascope demo` command](#the-mascope-demo-command)
- [The bundle in CI](#the-bundle-in-ci)
- [End-to-end reproducibility test](#end-to-end-reproducibility-test)
- [De-identification](#de-identification)
- [Step-by-step: create, load, and update](#step-by-step-create-load-and-update)

## The demo bundle

The canonical artifact is a single versioned **demo bundle**:

```
mascope-demo-dataset/
  raw/             # de-identified Thermo .raw files - the SOURCE OF TRUTH
  seed/            # AUTHORED reference data (ionization modes, instrument config,
                   #   calibration/diagnostic collections, demo user); restored by
                   #   --rebuild BEFORE ingesting raw
  snapshot/        # DERIVED pg_dump (.dump) + filestore tree (the "instant" path)
  expected/        # DERIVED golden outputs (parquet) the reproducibility test asserts
  manifest.json    # names, instrument, sha256s, tool versions, tolerances
  DATA_LICENSE     # data license (e.g. CC-BY-4.0), separate from the code license
  README.md        # human-facing description of the measurement
```

The **seed** is _authored_ reference data the pipeline needs before it can
calibrate + match (it cannot be derived from the raw files); **snapshot** and
**expected** are _derived_ by running the pipeline. A from-scratch rebuild
restores the frozen seed, then regenerates everything else from the raw files,
so the authored reference data is a checksummed, reproducible fixture.

### `manifest.json`

The manifest makes a bundle self-describing, so `mascope demo` and the
reproducibility test can verify exactly what they loaded:

```jsonc
{
  "bundle_version": "1.0.0",
  "measurement": {
    "instrument": "Orbion",
    "instrument_type": "orbi",
    "acquired": "2025.08.11", // the earliest acquisition day
    "acquisition_days": ["2025.08.11", "2026.10.15", "2026.10.16"],
  },
  "produced_with": {
    "mascope_version": "<git describe at snapshot time>",
    "opentfraw_version": "<pinned reader version>",
  },
  "raw": [{ "name": "Orbion_pos_Ur...raw", "sha256": "...", "bytes": 531701 }],
  "seed": { "dump": "seed/mascope_demo.dump", "sha256": "..." },
  "snapshot": {
    "dump": "snapshot/mascope_demo.dump",
    "sha256": "...",
    "filestore": "snapshot/filestore",
  },
  "expected": {
    "peaks": "expected/peaks.parquet", "sha256": "...",
    "ions": "expected/ions.parquet", "ions_sha256": "...",
    "ms2": "expected/ms2.parquet", "ms2_sha256": "...", // only with an MS2 acquisition
  },
  "tolerances": { "mz_ppm": 0.1, "intensity_rel": 0.01, "area_rel": 0.02 },
}
```

`produced_with.opentfraw_version` is load-bearing: the reproducibility test pins
it so a reader change that shifts the numbers is caught (the golden-dataset check,
[`reproducibility.yaml`](../.github/workflows/reproducibility.yaml)).

## Where it lives (Zenodo)

The bundle is published to **Zenodo**, which gives a citable DOI and
**immutable** versions: the bytes are frozen, so the reproducibility test can
assert a checksum and trust it indefinitely. The download URL, archive MD5, and
DOI are recorded in the bundle registry
(`tooling/cli/src/mascope_cli/cmd/demo/bundles.py`) and consumed by
`mascope demo fetch`.

The download is made to survive a bad hour at the host. A transfer that stalls
for 60 seconds, ends short of the length the server announced, or is refused
for now (a server error, or a 429 from the host's rate limit) is attempted
again, up to five attempts with a growing pause between them: 5, 10, 20 and 40
seconds, or as long as the server's `Retry-After` asks where that is longer, up
to 60 seconds. A retry asks only for the bytes still missing (an HTTP `Range`
request) where the host allows it. The archive MD5 has the last word either
way: a file of the full length that fails it is downloaded once more from the
start, and a second mismatch is an error - at that point suspect the registry
entry, not the transfer.

None of this outlasts a host that refuses for longer than a few minutes. The
command then fails saying what the server answered, and running it again later
is the remedy.

## The `mascope demo` command

A top-level CLI app (`tooling/cli/src/mascope_cli/cmd/demo/`) that always
operates on a dedicated `demo` runtime env in `dev` mode, so it never touches a
developer's working env.

> **Just want to run the demo (no clone)?** Use the containerized stack instead:
> `docker compose -f docker-compose.demo.yaml up` pulls the published images and
> loads the same bundle (its `demo_init` step runs `tooling/demo-init.sh`, which
> reuses the fetch + `seed_demo` paths below). The `mascope demo` command here is
> the from-source path for contributors and maintainers.

```sh
mascope demo                 # fetch (if needed) -> restore snapshot -> launch
mascope demo --fresh         # clean empty env (no bundle) for authoring reference data
mascope demo --rebuild       # ingest from raw through the real pipeline instead of restoring
mascope demo --local <dir>   # use a local bundle dir instead of fetching (pre-publish testing)
mascope demo --no-launch     # seed only, don't start the app
mascope demo fetch           # download + checksum-verify the bundle into the local cache
mascope demo verify          # run the reproducibility comparison against expected/ goldens
mascope demo snapshot        # MAINTAINER: (re)build a bundle from raw/
```

### Seed path (default): the "instant" experience

`mascope demo` pins `MASCOPE_ENV=demo`, creates the dev secrets and `demo` env
dirs if missing, starts PostgreSQL + Redis, fetches and checksum-verifies the
bundle from Zenodo, restores `snapshot/mascope_demo.dump` + the filestore into
the demo env, launches `backend`/`frontend`/`file-converter`, seeds the fixed
demo credentials, and prints the URL, login, and SDK token.

It also lists the MS2 groups of the files that have an MS2 store, as
`tooling/demo-init.sh` does for the containerized stack. The group inventory
(`ms2_group`) is written when a file's store is, so a snapshot taken before the
inventory existed restores stores it does not list, and the samples list, the
batch MS2 groups and the sample detail would show no MS2. Both run
`backfill_ms2_store` in run mode on every start: it reads the stores, opens no
raw file, and finds nothing to do once the groups are listed.

The seeded demo user + token are the real unlock for a low threshold: they
remove the owner-registration and token-generation steps, and make the SDK
(`pip install mascope_sdk`) work against the local demo out of the box.

### Demo credentials

Fixed and well-known, seeded after the database is ready by `seed_demo.py` (also
runnable via `mascope dev db script run seed_demo`). Idempotent: it resets the
password and re-creates the tokens with fresh timestamps each run, so they work
regardless of how old the restored snapshot is.

| What      | Value                               |
| --------- | ----------------------------------- |
| Web login | `demo@mascope.app` / `mascope-demo` |
| SDK token | `mascope_demo_sdk_token`            |
| Role      | `owner`, superuser                  |

The demo user is an **owner** (satisfies the app's "first owner" registration
gate). The seed also creates a `file-agent` service token, which the rebuild
uploader uses; the upload route mints the converter's token for each upload
itself. Tokens are seeded at demo time (not baked into the snapshot) so they never expire.
These credentials are **public and for local demo use only**, never seed them
into a real deployment.

### Rebuild path (`--rebuild`): the "reproducibility" experience

Same as the seed path, but instead of restoring the snapshot it restores the
**reference seed** (so the pipeline has the ionization modes, instrument config,
and calibration/diagnostic collections), launches the app, then a background
thread uploads each `raw/` file through the real resumable (TUS) upload
endpoint, `/api/sample/files/upload/tus` — as the File Agent does (the SDK's
`api_post_file_tus`, bearer `file-agent` token + `X-Service-Name: file-agent`). The `file-converter` ingests them and runs the
real `RawProcessor` -> peak detection -> matching pipeline.

Direct drops into `filestreams/` cannot work: the file context (uploader
identity + token) is registered only by the upload endpoint, so a dropped file
is "not registered" and fails. This path runs the real pipeline, so it is what
the reproducibility test drives.

**Uploading is gated on the converter, not just the backend.** The server
refuses an upload with 503 while no file-converter is connected, before any
bytes move, so a refused file reaches neither `<env>/filestreams/` nor its
`failed_files/` quarantine and nothing downstream would retry it. The uploader
therefore samples the demo backend's `mascope:demo:service:file-converter`
presence key *before* the stack starts and holds the first upload until a
converter has connected since. Waiting for the key to merely exist would be
satisfied by a stale key from a killed run, whose disconnect handler never
fired. The key carries the env, so another worktree's converter does not set
it; with `MASCOPE_COOKIE_SCOPED` off it is the bare
`mascope:service:file-converter`. If none connects within five minutes it uploads anyway, and
re-posts the refused files in up to two more passes, each held until a
converter is connected.

**A failed upload is looked up before it is re-posted.** After each pass, the
last included, the uploader checks every file that failed: one pending in
`filestreams/`, quarantined in `failed_files/`, or already a sample file in the
demo database reached the server despite the error, and is not posted again.
A second copy would be quarantined as a duplicate (`FileExistsError`) and
reported as never ingested. The database is matched on the 14-digit acquisition
stamp, since it stores the name the converter rebuilds from the file's metadata.

The uploader then keeps sweeping `failed_files/` for the rest of the run,
re-uploading the bundle's own files up to twice each, dropping a quarantined
copy of a file the database already holds, and reporting by name any that
still never made it.

**Leftovers of an earlier rebuild are cleared before the stack starts.** Copies
of the bundle's own files in the `filestreams/` root (from a run killed
mid-ingestion) or in `failed_files/` would otherwise be ingested a second time
or re-fed as duplicates. Files with other names are left alone.

**Two converters on one directory quarantine files, and the guard above does
not catch it.** A second stack that mounts this env's runtime home into its own
file-converter puts two converters on one `filestreams/` directory. Whichever
picks a file up first claims it, and when that is the other stack's converter
the file was never registered with it, so it fails with "not registered in file
converter service" and lands in `failed_files/`. The presence-key guard passes
throughout, because a converter *has* connected; it is simply not the only one.
A rebuild then stalls part-way with a large quarantine. It is not the startup
gate: a converter that was not up yet gets the upload refused with 503, which
leaves nothing in `failed_files/`, so do not look in the uploader's
presence-key logic for it.

A quarantine like this means another converter is running, so check
before starting a rebuild rather than diagnosing afterwards. Nothing should be
printed:

```sh
docker ps -q | xargs -r docker inspect \
  --format '{{.Name}}{{range .Mounts}} {{.Source}}{{end}}' \
  | grep -F "$(mascope path)/.runtime/env/demo"
```

A stack that mounts the env matches twice, its backend as well as its file
converter. **Only the converter consumes `filestreams/`**, so it is the one that
collides; a backend sharing the directory is harmless, and the second line is
not a second offender.

Rebuild on a host that is not running another stack over the same env, rather
than stopping a live service to free it: the collision is a property of the
machine, and the same bundle rebuilds cleanly elsewhere. Measured both ways on
one branch and one bundle, changing nothing but the host: where the check named
a converter, 58 of 161 files ingested and 104 were quarantined; where it named
nothing, 161 of 161 with none quarantined, first attempt, and that host's own
stack stayed up throughout. Note also that the check sees only the local
daemon.

`check_raw_coverage` refuses goldens from a short run, so a collision costs a
rebuild rather than a corrupted bundle.

## The bundle in CI

CI does not download the bundle for every run: a job that depends on the host
answering fails whenever it refuses or stalls, for as long as it does. Each job
that starts the demo stack first restores the extracted bundle from the GitHub
Actions cache into the checkout's `.runtime/demo`
(`.github/actions/demo-bundle-cache`), then starts the stack with a second
compose file that mounts that directory into `demo_init` in place of its
`demo_cache` volume:

```sh
docker compose -f docker-compose.demo.yaml -f .github/docker-compose.demo.ci.yaml up -d
```

`docker-compose.demo.yaml` on its own is unchanged and remains the demo; the
second file is for CI. It also switches peak assignment on in the backend and
the file converter (`MASCOPE_PEAK_ASSIGNMENT=1`), which the demo ships with
off. The SDK contract tests that launch assignment runs, record verdicts and
read the batch ledger those runs build then run in CI instead of skipping. A
sample ingested on that stack is assigned as it arrives. The UI stays the
demo's: the frontend reads `peak_assignment` under `[meta]`, not the variable.

The e2e job then runs the two specs of the assignment views a second time,
`inspector-card` and `batch-assign`, which skip on the demo's UI. It recreates
the frontend container alone with a third file,
`.github/docker-compose.demo.assignment.yaml`, which publishes the runtime the
image was built with and `peak_assignment` on
(`.github/scripts/frontend_runtime.py` derives it). The rest of the stack stays
as the first run left it. `MASCOPE_E2E_REQUIRE_ASSIGNMENT=1` makes either spec
fail where it would skip, so a frontend that came up without the views fails
the step. The bundle ships no assignment runs, so the inspector spec makes its
own: it copies a demo sample into a scratch workspace, assigns the copy and
deletes the workspace afterwards.

**The fetch has the last word, not the cache.** `demo_init` runs the same fetch
either way. It uses a copy that is already there only when every checksum in
its manifest verifies; with no copy, or one that fails, it downloads the
archive and checks it as it does any download. A cache that is missing, stale
or damaged therefore costs a download and cannot put the wrong data under a
test. The manifest lists the raw files, both dumps and the goldens. The
snapshot's filestore tree is not in it: that tree is covered by the archive MD5
when it is downloaded, and a cached copy of it is what a job saved after such
a download.

- **Key.** The default bundle's version and archive MD5, read from the
  registry. Registering a new bundle ([D](#d-publish-to-zenodo-versioning)) is
  all it takes to stop reading the old one: the first run after it misses,
  downloads, and saves under the new key.
- **A miss.** Nothing but `demo_init` downloads, as without the cache. The
  directory is saved when the job has succeeded, which it cannot have done
  without getting past `demo_init`, so only a bundle the fetch verified is
  saved.
- **Who can read a saved copy.** GitHub's rule: a run reads caches saved on its
  own ref, on the default branch and, for a pull request, on its base branch.
  What a pull request saves is readable by that pull request alone, so
  `.github/workflows/demo-bundle-cache.yaml` fills the cache on every push to
  `develop` and `master`, where every pull request into them reads it. Its
  runs are also what puts the cache back after GitHub evicts it (least recent
  use once the repository is over its quota, or a week unread).
- **One copy per job.** `.runtime/demo` is where the CLI's fetch keeps the
  bundle for a checkout, so a step that fetches on the runner - the
  reproducibility test does - finds the copy `demo_init` used instead of
  downloading a second one, and the e2e job takes the raw file for its upload
  spec from the same place.

Each job prints what `demo_init` did for the bundle right after it starts the
stack: `Demo bundle '<version>' already cached` for a restored copy that
verified, `Downloading ...` otherwise. A job that prints
`Cached bundle '<version>' failed verification; re-fetching` on every run is
reading a bad cache entry it cannot replace. Delete it
(`gh cache list --key demo-bundle-`, then `gh cache delete <id>`) and the next
push to `develop` saves a good one.

## End-to-end reproducibility test

Location: `server/backend/tests/system/reproducibility/`. It is the asserted
form of the `--rebuild` path, driven against a **rebuild-mode demo compose
stack** (`MASCOPE_DEMO_REBUILD=1` makes `demo_init` restore the reference seed
instead of the snapshot, so the stack comes up with no samples):

```sh
MASCOPE_DEMO_REBUILD=1 docker compose -f docker-compose.demo.yaml up -d
MASCOPE_REPRO_TEST=1 uv run pytest server/backend/tests/system/reproducibility/ -v
```

What it asserts:

1. Assert input integrity: every `raw/` file SHA-256 matches the manifest.
2. Run the real conversion + peak detection + matching pipeline on `raw/`.
3. Export the produced peaks and compare against `expected/peaks.parquet`. The
   goldens are the **found** isotope peaks (`match_score > 0`). Matching scores
   every possible isotopologue, but the vast majority have negligible abundance
   and are never detected. Each peak is joined on the **stable key**
   `(filename, target_isotope_id)` — both survive a rebuild, unlike
   `sample_item_id`, which is regenerated every ingestion and asserted within
   the manifest's tolerances (m/z within `mz_ppm`, intensity within
   `intensity_rel`, no unexpected peaks).

   A bundle with an MS2 acquisition also ships `expected/ms2.parquet`: every
   (precursor, activation) group of each sample whose scan-stream census
   records fragmentation scans, read through the same compute path as the
   MS2 routes, with the group's averaged centroids down to the peak store's
   signal-to-noise floor (`SIGNAL_TO_NOISE_THRESHOLD` in
   `mascope_signal.peak`, deeper than the route's default) and its scan count
   and isolation width. Nothing about an MS2 spectrum is stored in the
   database, so a group is keyed by what the scan filters say,
   `(filename, polarity, parent_peak_mz, activation)`, which a rebuild reads
   the same. The test exports the produced spectra the same way
   (`export_goldens --ms2-json`) and compares them group by group
   (`compare_ms2`): a group on one side only is missing or unexpected; within
   a group the centroids are paired by m/z within `mz_ppm`, nearest first,
   what is left unpaired on either side is missing or unexpected, and a
   pair's intensity must agree within `intensity_rel`. An MS1-only bundle
   has no `ms2` block, and the step is skipped.
4. Pin `opentfraw` to `produced_with.opentfraw_version`; a mismatch fails loudly.

Step 2 waits for the pipeline to settle rather than for a fixed time, so a file
that fell out mid-run would otherwise show up only as a timeout. Once the
counters stop moving the test looks in `failed_files/` first: a quarantined file
never produces sample items, so it fails immediately naming them and the usual
cause, instead of idling out the stall window with a bare "pipeline stalled".

The wait has a deadline as well, `MASCOPE_REPRO_TIMEOUT` (2700 s unless set),
and the workflow sets it to 5400 s. Since bundle 1.5.0 the seed carries the
reference lists Mascope ships ([F](#f-the-uronium-seed-and-the-scan-counts-150)),
and peak assignment reads them for every sample, so a CI runner needs about
three times as long as on 1.4.4's seed: that settled in 15 minutes, and two
1.5.0 runs had 141 and 157 of the 165 files done when 45 ran out.

The export seam is
`mascope_backend.db.scripts.export_goldens.get_golden_peaks` (a plain ORM read);
the comparison (`compare_peaks`) is shared with `mascope demo verify` and
unit-tested in `tooling/cli/tests/test_demo_verify.py`, so the CLI and the test
never drift. Because the key includes `filename`, goldens must be captured from
a from-bundle rebuild (step A3) so the stored filenames match a reproducibility
rebuild of the same `raw/`.

Booting the stack and ingesting raw files makes this a **heavy** test. It does
not run on every PR: CI runs it nightly against the default branch, on every PR
into `master` - a repository ruleset makes it a required check there, so a
release cannot merge while it is red - and on manual dispatch
(`.github/workflows/reproducibility.yaml`). PRs into `develop` do not run it, so
dispatch it on a branch before merging a pipeline-touching PR; otherwise a
change that moves the goldens surfaces only when the next release PR is opened. When the pipeline legitimately changes
the numbers, regenerate the goldens with `mascope demo snapshot --update`,
review the diff, and cut a new bundle version. Goldens are never updated
silently.

## De-identification

The data is a **real, de-identified** measurement, so the published bundle must
not leak anything sensitive. `mascope demo snapshot` writes a de-identification
**report** (`<BUNDLE>.deid_report.md`) of everything readable from the files for
human sign-off. Candidate identifiers here:

- **Filenames** embed the instrument label, a redundant timestamp, a run index,
  the sample short-names (`Ur`, `Br`), and a compact acquisition stamp. The
  instrument label is aliased and the redundant timestamp + run index are
  stripped (below); the sample short-names are standards (kept) and the compact
  stamp is kept so the timeseries stays meaningful.
- **Embedded `.raw` metadata** may include operator name, sample comments,
  instrument serial, the instrument method's path, the original file's path
  and the acquisition computer's name. The tooling reads none of it: the
  report names what to look at, and the maintainer decides what (if anything)
  to scrub. A method path can carry its author's name and a file path the
  site's, so read them with the raw reader before signing off a file the
  instrument's sequence named. Deep rewriting of `.raw` internals is avoided
  unless something genuinely sensitive is flagged, the publishability call
  rests with the data owner, not the tooling.

### Filename de-identification

The build renames every raw file, keeping byte content (and checksums)
unchanged:

```
KORBI2_2025.08.11-14h23m12s_pos_Ur_NoRI_1_20250811142302.raw
  -> Orbion_pos_Ur_NoRI_20250811142302.raw
```

An acquisition started by hand at the instrument, rather than by a sequence,
has a plain name with no polarity segment and no run index. Only the label
and the readable timestamp come off it; the method segment is kept whole,
since it carries the chemistry token the seed binds the file by:

```
<label>_2026.10.15-03h49m40s_MS2_15NO3_manual-C10H18O2_20261015034940.raw
  -> Orbion_MS2_15NO3_manual-C10H18O2_20261015034940.raw
```

`INSTRUMENT_ALIASES` in `build_bundle.py` names the maintainer's own
instrument only. The label of a customer's instrument is what the renaming
exists to keep out of the repository, so it is given to the build on the
command line and never committed:

```sh
mascope demo snapshot --raw <RAW> --out <BUNDLE> --seed --alias <label>=Orbion
```

It then appears in the local sign-off report and nowhere else. Both source
instruments of bundle 1.4.0 carry the one alias on purpose: the demo stack
files each instrument's acquisitions in a workspace named after the label
its stored filenames start with, and the contract and e2e suites bind to
that one workspace (see [E](#e-ms2-acquisitions)).

The published `manifest.json` records only de-identified names. The report lists
the full original -> published map, so it contains the real instrument label and
**must never be published**; the builder writes it as a _sibling_ of the bundle
directory (`<BUNDLE>.deid_report.md`, never inside `<BUNDLE>/`) so it cannot be
archived by accident.

## Step-by-step: create, load, and update

Commands run from the repo root with the venv active (or `uv run`-prefixed);
Docker must be running. `<RAW>` is the directory of raw files (kept outside the
repo); `<BUNDLE>` is the working bundle directory the tooling accumulates into.

### A. Create a new demo dataset

1. **Author the reference data.** Bring up a clean, empty demo env:

   ```sh
   mascope demo --fresh            # offers to reset mascope_demo; say yes
   ```

   Log into the UI (`http://localhost:8090`, `demo@mascope.app` / `mascope-demo`)
   and create what the pipeline needs _before_ it can process raw: ionization
   modes/mechanisms, the instrument config, and the calibration + diagnostic
   target collections. Do **not** ingest raw yet.

2. **Capture the reference seed:**

   ```sh
   mascope demo snapshot --raw <RAW> --out <BUNDLE> --seed
   ```

   Copies + de-identifies `raw/`, writes `manifest.json` + the
   `<BUNDLE>.deid_report.md` sign-off report, and exports `seed/mascope_demo.dump`.
   Stop the demo (Ctrl+C) before the next step so the database can be reset.

3. **Rebuild from the seed** (restores the seed, ingests raw through the real
   endpoint, runs the pipeline):

   ```sh
   mascope demo --rebuild --local <BUNDLE>
   ```

   Watch for `Uploading N raw file(s)`; in the UI, confirm calibration and
   run/confirm matching against the target collection.

4. **Capture the full snapshot + goldens:**

   ```sh
   mascope demo snapshot --out <BUNDLE> --update
   ```

   `--raw` is omitted (step 2 already copied it). Exports `snapshot/` (pg_dump +
   filestore) and `expected/` goldens, preserving the `seed/` block. `<BUNDLE>`
   now holds `raw/ + seed/ + snapshot/ + expected/ + manifest.json`.

   Capture before anything else runs against the rebuilt app. A test suite
   can leave collections behind, and a snapshot captured after it ran ships
   them: bundle 1.4.4's carries one, `plans fb2c08`. Run the suites on the
   restored snapshot instead (`mascope demo --local <BUNDLE>`), which is also
   what CI loads.

   Before writing `expected/`, this checks that the demo database actually
   covers the manifest's whole `raw` set and **refuses to write goldens** that
   would not, naming the files that are missing (`build_bundle.check_raw_coverage`).
   The database stores the filename the converter reconstructs from the file's
   own metadata (`Orbion_2025.08.11-14h23m50s_neg_Br_NoRI_20250811142350`), not
   the bundle's de-identified name, so the comparison keys on the compact
   14-digit acquisition stamp the two share. If it refuses, go back to A3: a
   short rebuild is a rebuild that dropped files, and goldens captured from it
   freeze an incomplete expectation that nothing downstream questions. This is
   the check that would have caught bundle v1.0.0 shipping with 152 of its 161
   files.

   On a refresh it also refuses to drop goldens the prior manifest had, file
   by file (`build_bundle.check_goldens_kept`): the MS2 goldens of a file
   still in the raw set that produced no spectra this time, and the per-ion
   goldens (`expected/ions.parquet`) of a file still in the raw set that
   exported no ions this time. Either refusal leaves `expected/`, `snapshot/`
   and the manifest as they were. A file that left the raw set takes its
   goldens with it: that is a deliberate change of the raw set, and the run
   logs a warning naming the files. When no file is left to cover, the run
   writes no `ms2` or `ions` block and, once the new manifest is written,
   deletes `expected/ms2.parquet` or `expected/ions.parquet`, so the zip
   published in D ships no golden that the manifest does not name. A run that
   fails before the manifest is written, in the snapshot dump say, keeps the
   file the old manifest still names, and re-running it is safe.

5. **Publish** to Zenodo and register the bundle — see [D](#d-publish-to-zenodo-versioning).
   Confirm `<BUNDLE>.deid_report.md` before publishing.

### B. Load the demo (newcomer)

```sh
mascope demo            # instant: fetch bundle -> restore snapshot -> launch
mascope demo --rebuild  # full pipeline: fetch -> restore seed -> upload raw -> launch
```

Both seed the fixed credentials and print the URL + login + SDK token.
`mascope demo fetch` downloads + checksum-verifies without launching;
`mascope demo info` shows the registered/cached status.

### C. Update an existing demo dataset

- **Re-author reference data:** repeat A1-A2 to refresh `seed/`, then A3-A4 to
  regenerate `snapshot/` + goldens.
- **Pipeline changed the numbers:** re-run A3-A4, **review the golden diff vs the
  previous bundle**, and pin the new `opentfraw` version.
- **Add/replace raw files:** update `<RAW>`, re-run from A2.

Either way, publish as a **new Zenodo version** (D) and bump the registry.

### D. Publish to Zenodo (versioning)

The published artifact is a zip of `<BUNDLE>`. The sign-off report lives outside
`<BUNDLE>`, so a plain archive contains nothing sensitive.

1. **Package:**

   ```sh
   cd <BUNDLE> && zip -r ../mascope-demo-v1.zip . && cd -                              # POSIX
   ```

   ```powershell
   Compress-Archive -Path <BUNDLE>\* -DestinationPath ..\mascope-demo-v1.zip -Force   # Windows
   ```

2. **Upload to Zenodo.** First release: new upload, attach the zip, fill in
   authors/description/license (e.g. CC-BY-4.0), publish — Zenodo mints a
   **concept DOI** (always latest) and a **version DOI** (this version). Later
   releases: open the record -> **New version** -> replace the file -> publish
   (keeps the concept DOI, mints a new version DOI). Never edit a published
   version's files in place.

3. **Get the file URL** (the direct `.../records/<id>/files/<name>.zip` link) and
   the archive **MD5** Zenodo displays next to the file — no local hashing needed;
   per-file integrity uses the manifest SHA-256s.

4. **Register** the version in
   [`bundles.py`](../tooling/cli/src/mascope_cli/cmd/demo/bundles.py):

   ```python
   BUNDLES = {
       "1.0.0": Bundle(
           version="1.0.0",
           url="https://zenodo.org/records/<id>/files/<name>.zip",
           archive_md5="<MD5 shown by Zenodo>",
           doi="10.5281/zenodo.<version-id>",
       ),
   }
   DEFAULT_BUNDLE_VERSION = "1.0.0"
   ```

   Use a semver version (Zenodo recommends it): PATCH when a pipeline/scoring
   change regenerates the goldens, MINOR when samples or reference collections
   are added, MAJOR when the underlying data changes. Keep old entries so pinned
   reproducibility runs stay resolvable; reference the concept DOI in the
   top-level README.

5. **Verify** end to end:

   ```sh
   mascope demo fetch --force      # download + checksum-verify
   mascope demo                    # instant load from the published snapshot
   ```

### E. MS2 acquisitions

Bundle 1.4.0 added four MS2 acquisitions to the 161 MS1 acquisitions of
1.3.2 (a MINOR version: samples added); 1.4.1 is the same raw set and seed
rebuilt with the raw reader the stack pins, as 1.3.2 was of 1.3.1, with
goldens identical to 1.4.0's. 1.4.2 is the same raw set and seed again,
rebuilt once the reader judged a file's first scan against the scans of its
own MS order and polarity: the rule before counted the MS2 scans, and left
these four files' first MS1 scan out as a TIC outlier. Their MS1 peaks and
ions moved with it (heights by a median of 0.1 to 0.8%), their MS2 spectra
only by the calibration's shift (under 0.002 ppm), and the 161 MS1 files not
at all. 1.4.3 is the same raw set and seed once more, rebuilt with the peak
detection of v1.16: the instrument's side-lobe flag (a peak whose per-scan
centroids are mostly marked Exception is a satellite, see
[peak detection](user/how-it-works/peak-detection.md)) and the Orbitrap
local floor. 97 of the 165 files move. 237 golden peaks leave: 233 sit on
peaks now flagged satellite, one on the peak the local floor flags weak, and
three were displaced when a sibling isotope line of the same ion, its own
peak flagged, moved onto theirs. 87 isotope lines match another peak and 171
new lines score, for 43,004 golden peaks against 1.4.2's 43,070; the other
42,746 keep their m/z and height, and all but one their score. 58
probable-match ion rows whose monoisotopic peak is now a satellite are gone,
for 17,395 ions against 17,453. The MS2 spectra are identical. 1.4.4 is the
same raw set and seed again, rebuilt once matching read an Orbitrap isotope
line's ratio over the scans the line shares with its ion's most abundant
line (see
[matching](user/how-it-works/matching.md#what-an-isotope-ratio-is-read-over))
and the reader capped an averaged centroid's label resolutions at twice the
scan's. The 42,397 golden peaks the two bundles share keep their m/z and
height, and 3,430 of them are rescored. 607 dim isotope lines (18O, 2H, 13C,
15N, in 158 files) now read outside the isotope ratio tolerance and are gone.
27 lines score anew: 23 lines of bromide ions whose ratio now reads within
it, and a 13C line of two isomeric uronium ions in two files, on a peak the
cap no longer flags satellite. That is 42,424 golden peaks against 1.4.3's
43,004. 56 ion rows change category, 39 up and 17 down, and all but two of
them are bromide ions; one row is gone, for 17,394 ions. The MS2 spectra keep
their m/z and intensity, and the cap lowers the resolution of 246 of their
centroids in three files, which the comparison does not assert. The four MS2
files are hand-started, stepped-energy
acquisitions of alpha-pinene oxidation products from a chamber oxidation
experiment, on a second Orbitrap of the same model whose label was aliased
to the demo's on the command line, in the three reagent-ion chemistries the
experiment ran: one to nine precursors per file, each
isolated (1 Da) and fragmented at a ladder of HCD energies in consecutive
blocks, with the MS1 scans recorded first and the fragment scans after. Their
names are plain (no polarity segment, no run index) and carry the chemistry
token the seed binds them by:

| File | Mode (token, polarity) | Precursors | Steps | MS1 / MS2 scans |
| --- | --- | --- | --- | --- |
| `Orbion_MS2_15NO3_manual-C10H18O2_20261015034940.raw` | Nitrate-15N (`15NO3`, -) | 1 | 4 | 19 / 33 |
| `Orbion_MS2_15NO3_manual-C10H18O4-O7-TFA_20261015033640.raw` | Nitrate-15N (`15NO3`, -) | 5 | 4 to 5 | 126 / 162 |
| `Orbion_Ur_RI_manual-MS2_20261015050615.raw` | Uronium RI (`Ur_RI`, +) | 6 | 4 to 5 | 63 / 193 |
| `Orbion_NH4+_14N_manual-MS2_20261016030443.raw` | Ammonium (`NH4+_14N`, +) | 9 | 2 to 7 | 175 / 296 |

The seed carries the three modes beside the two of 1.3.2. Uronium RI reuses
the uronium calibrants and monitor, the same chemistry on another
instrument. Ammonium and Nitrate-15N have a calibrant collection each (the
strongest product ions of their acquisitions, which their operator chose as
precursors, and for nitrate the reagent's own dimer, `H^NO3`) and a monitor
each with the uronium monitor's compounds, read as their own adducts. The
four files land in the demo workspace's 2026 dataset, in a batch per day and
chemistry, so the 2025 batches the other contract and e2e tests index into
are as they were, and the SDK contract suite's `ms2_sample_id` probe finds
them as the first sample of their batch.

Their MS1 peaks are in `expected/peaks.parquet` as any file's are, and their
MS2 spectra in `expected/ms2.parquet` (see the
[reproducibility test](#end-to-end-reproducibility-test)). Unlike the
sequence-run files of 1.3.2, these four carry no embedded sample
information, method path or file path; what they carry, as every file does,
is the acquisition computer's name.

#### Adding another

1. **Choose the file.** Pick a small MS2 acquisition whose owner agrees to
   publish it under the bundle's data licence. A stepped-energy one exercises
   both the default per-parent response and the `by_activation` split. MS2
   scan headers carry more per-scan metadata than MS1 (precursor, activation,
   isolation, energies), and a sequence-run file embeds its method's path and
   its original path, so read the de-identification report, and the file's
   embedded metadata with the raw reader, before signing off. The build
   renames only files matching its acquisition-filename patterns (a
   sequence-run name, or a hand-started plain one), and aliases only
   instruments in `INSTRUMENT_ALIASES` (`build_bundle.py`) or given with
   `--alias`. The report flags anything else as `NOT aliased!`. Such a file
   would be published under its real label.
2. **Put it where the tests look.** Ingest files each instrument into a system
   workspace of its own (`Acquisitions <instrument>`, from the label the stored
   filename starts with), with a dataset per acquisition year and a batch per
   acquisition day and ionization mode. The contract suite binds to one
   workspace. It probes the first sample of each batch for MS2 scans. So the
   file needs the demo's instrument alias (`--alias <label>=Orbion` on the
   `snapshot --raw` run; the label itself is never committed) and an
   acquisition day and chemistry the existing files do not share. That way
   it gets a batch of
   its own, and the existing batches that the other contract and e2e tests
   index into stay as they are. A file that cannot meet this can be named to
   the suite with `MASCOPE_SDK_TEST_MS2_SAMPLE` instead. Either way, check
   that the manifest's `measurement` block still reads true: it names the one
   alias and lists every acquisition day.
3. **Seed.** The file binds to an ionization mode by a token in its name. If
   its chemistry is one the seed carries (`Ur_NoRI`, `Br_NoRI`, `Ur_RI`,
   `NH4+_14N`, `15NO3`), the name must contain that token and no other mode's;
   otherwise re-author the seed (A1-A2) with a mode, its mechanisms and its
   calibrant and monitor collections, as 1.4.0 did for its two new
   chemistries. Then add the file to `<RAW>` and re-run from A2 (see C).
4. **Rebuild and capture** (A3-A4). The coverage check refuses to write goldens
   until the new file is in the database, and counts a file covered when it
   has matched MS1 peaks or MS2 spectra. The MS1 goldens grow by the new
   file's found isotope peaks and the MS2 goldens by its spectra; review both
   diffs.
5. **Publish and register** (D) as the next MINOR version, then dispatch the
   reproducibility workflow on the branch. Before merging, check on a demo
   stack that the MS2 contract tests run rather than skip:

   ```sh
   MASCOPE_SDK_CONTRACT=1 uv run pytest libraries/sdk/tests/test_contract.py -k Ms2 -rs -v
   ```

### F. The uronium seed and the scan counts (1.5.0)

Bundle 1.5.0 is 1.4.4's raw set rebuilt with a corrected seed, a MINOR
version because its reference collections changed. Two things are new in it.

**Every Orbitrap peak store carries the scan counts.** 1.4.4's stores were
detected before peak detection counted, per peak, the scans that hold it
(`n_scans` beside `n_scans_total`, see
[peak detection](user/how-it-works/peak-detection.md#scan-presence-orbitrap)),
so a stack restored from 1.4.4 served both empty. All 165 stores of 1.5.0
carry them: 156,039 of their 337,759 peaks are missing from some of the
scans averaged into them. The counts move no m/z and no height. Every
golden peak the two bundles share keeps its height.

**Nine uronium targets read the right neutral.** Each of the five
nitrogen-bearing targets below was a lighter oxygenate plus HNCO, read
through `[M+NH4]+`. NH4+ plus HNCO is protonated urea, so formula arithmetic
alone cannot tell the two readings apart. The 81 uronium files' other
channels can. This source spreads a known oxygenate over `[M+H]+`,
`[M+NH4]+` and the urea adduct `[M+CH4N2O+H]+` at about 1 : 0.3 to 0.4 :
0.35 to 0.45, and the oxygenates show all three. The ions are flat across
the files where the pinene products vary 27 to 65 times, so they are
background, not chamber products
([#3191](https://github.com/ultra-trace-systems/mascope/issues/3191)):

| m/z | target in 1.4.4 | target in 1.5.0 |
| --- | --- | --- |
| 235.1652 | C10H19NO4 `[M+NH4]+` | C9H18O3 `[M+CH4N2O+H]+` |
| 251.1601 | C10H19NO5 `[M+NH4]+` | C9H18O4 `[M+CH4N2O+H]+` |
| 237.1809 | C10H21NO4 `[M+NH4]+` | C9H20O3 `[M+CH4N2O+H]+` |
| 219.1703 | C10H19NO3 `[M+NH4]+` | C9H18O2 `[M+CH4N2O+H]+`, medium confidence |
| 203.1754 | C10H19NO2 `[M+NH4]+` | C9H18O `[M+CH4N2O+H]+`, low confidence |
| 171.1492 | C9H15NO `[M+NH4]+` | C9H18N2O `[M+H]+`; its identity is not established |
| 154.1226 | C9H15NO `[M+H]+` | none |
| 158.1539 | C9H19NO `[M+H]+` | unchanged |
| 168.1230 | C6H17NO4 `[M+H]+` and C6H14O4 `[M+NH4]+` | C6H14O4 `[M+NH4]+` |

A target is a compound, read through every mechanism of its mode. The seed
cannot hold a compound to one mechanism: keeping C9H15NO for m/z 154.1226
would have kept its `[M+NH4]+` on m/z 171.1492 beside C9H18N2O, so it is
dropped. The ammonium and nitrate-15N monitors carry the uronium monitor's
compounds, so all three monitors change together. The `[M+H]+` of every
compound that left was also the `[M+NH4]+` of a pinene product the monitors
hold (C10H16O2 to C10H16O5, C10H18O4).

The last row is the same misreading, with a check beyond the files: C6H17NO4
is no molecule. Six carbons and a nitrogen hold at most 15 hydrogens, so its
double-bond equivalent is -1, and it is triethylene glycol (C6H14O4) plus
NH3. The glycol's three channels are in all 81 uronium files, `[M+H]+` :
`[M+NH4]+` : urea adduct at 1 : 0.6 : 1.4, flat across the files. Neither of
C6H17NO4's own other channels is in any file. No uronium
ion is read by two seeded compounds in 1.5.0, where 1.4.4 had six.

**The goldens.** 1.5.0 has 41,425 golden peaks against 1.4.4's 42,424, and
17,435 ions against 17,394. Every golden row only 1.4.4 has belongs to a
compound that left (2,904 peaks, 1,055 ions). Every row only 1.5.0 has belongs
to a compound that arrived (1,905 peaks, 1,096 ions). Of the 2,903 peaks the
compounds that left had matched, 2,162 are goldens still, of the compound
that reads them now. The 39,520 shared golden peaks keep their height, and
their m/z in every file but one. The Uronium RI acquisition's 147 peaks and
336 MS2 centroids all read 0.0415 ppm lower.
The calibration now leaves out a file's brightest calibrants (see
[calibration](user/how-it-works/calibration.md#the-brightest-calibrants-are-left-out)),
and in this file it fits five lines where it fitted six. No shared ion
changes category, and the MS2 spectra keep their intensities. The bundle
reproduces itself: a second rebuild from it matches its goldens file for
file.

**The seed holds the shipped reference lists.** `mascope demo` seeds the
reference lists Mascope ships on every start, and 1.5.0's seed was dumped
from an env it had started, so the seed carries them (13 sources, 784
compounds), where 1.4.4's carried none. A rebuild through `mascope demo
--rebuild`, the one the goldens come from, read them on both bundles. The
Docker stack's rebuild (`tooling/demo-init.sh`, which the reproducibility
workflow runs) seeds no lists of its own: on 1.4.4 it read none, and on 1.5.0
it reads the seed's, as the goldens were made. The lists move no golden, since
1.4.4's Docker rebuild matched goldens made with them. They make a rebuild
slower, because peak assignment reads them for every sample, and the
workflow gives the test 90 minutes where it gave 45 (see the
[reproducibility test](#end-to-end-reproducibility-test)).

**The tests pick their batch by name.** The server lists datasets and
batches in no set order, and a rebuild draws new IDs, so which batch a
listing gives first changes from one bundle to the next. 1.4.4 lists the
2026 Nitrate-15N batch first, and 1.5.0 the 2026 Uronium RI batch, which
holds a single sample. The contract suites now take their dataset and
batch by name, which is the 2025 dataset and its bromide batch on either
bundle ([#3596](https://github.com/ultra-trace-systems/mascope/issues/3596)).
