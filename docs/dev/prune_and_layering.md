# Prune and layering

- **Status:** design
- **As of:** 2027-01-01
- **Tracked in:** [Prune and layering](https://linear.app/ultra-trace/project/prune-and-layering-5f09897910c6)
  (Linear, P-MAS-33, filed 2027-01-01: the steps are MAS-1853 to MAS-1861 and MAS-1865 to
  MAS-1867; the two decisions are MAS-1823 and MAS-1824)
- **What:** Deleting what nothing calls and fixing which package may import which: routes with no client, finished one-off database scripts, dead modules, and three libraries that import the backend.

Status: **design, nothing built** (2027-01-01). Anchors were read on `develop` at `faf1fba94`
unless a line says *survey*, which marks a count from the 2027-01-01 review that was not read a
second time. Every deletion below gets its own check before it is made.

## 1. Why

Code that nothing calls still costs: it is read by every review of the area, kept passing lint
and every model change, and, when it is a route, covered by every access review. In three months
the tree grew from about 1,900 tracked files to 3,400, and almost nothing was removed.

### Routes with no client

These path prefixes have no caller in the application's clients: the frontend, the SDK, the AI
library, the File Agent and the CLI. The frontend addresses routes by path, so a search by
prefix is meaningful; what it cannot see is a script of a user's own. Of the test suites, the
e2e and assessment suites call none of them, and the SDK's contract tests call one.

| Prefix | Endpoints |
|---|---|
| `/api/match/ions`, `/isotopes`, `/compounds`, `/collections`, `/samples` | 4 each, 20 in all, about 600 lines |
| `/api/target/associations/target_collections_in_sample_batch` | 1 |
| `/api/target/associations/target_compound_in_target_collections` | 1 |
| `/api/target/isotopes` | 2 |
| `/api/datasets/acquisition` | 3 |

The match routers offer POST and DELETE of rows the matcher derives. All 27 are in the published
OpenAPI document.

**One of the 27 has a caller in CI.** `GET /api/match/samples` is read by
`_stored_match_samples` in `libraries/sdk/tests/test_contract.py`, which the `scratch_matched`
fixture uses to wait for a batch copy to finish. CI's e2e job and the nightly SDK compatibility
run both execute that file against the demo stack. A production access log cannot show this
caller, so the fixture needs another way to see a copy finish before the route can go.

### Maintenance scripts accumulate

`server/backend/src/mascope_backend/db/scripts` holds 42 scripts and a helper two of them share
(`_reflag_weak_peaks.py`), 19,236 lines in all. `mascope prod db script list` lists the 42, and
`run` takes any of their names. Many are one-off repairs for a past defect.

- **Nothing records that a script has run on a deployment.** So nobody can say a one-off is
  finished everywhere, and deployments upgrade at different times.
- **One finished one-off is a hazard while it is listed.** `cleanup_copied_batch_matches.py`,
  for a defect fixed in 2025, selects every batch whose name contains "copy" and removes its
  matches.
- **Each script does its own set-up.** The dry-run switch is spelt six ways and 15 scripts write
  with no dry run (*survey*).

### Libraries import the backend

The backend depends on the libraries. Three of them import it back, and none declares it:

- `libraries/signal/src/mascope_signal/peak.py` imports `mascope_backend.db.id.gen_id`, eight
  lines over `nanoid`. Importing it loads the models and reads the database configuration.
  `libraries/match/src/mascope_match/id.py` is a second copy of the same function.
- `mascope_thermo/processor.py` and `mascope_tofwerk/processor.py` import the backend's
  `file_converter.base_processor`, `file_converter.errors` and `api.new.instrument_configs`.
  They are the backend's conversion step, living in the readers' packages.

`deptry`, which fails an undeclared import, runs for the CLI only. In a workspace every package
is installed together, so an undeclared import works in CI and fails for someone who installs a
package alone; four of the libraries are published.

### Dead and duplicated code

- `api/lib/api_debug.py` and `db/admin/delete_sum_signal.py` have no importer. The frontend
  declares `chart.js` and imports it nowhere. `src/routes/TestRoute.vue` is a registered route.
- The 13C spacing is written as a literal four times with three values: `1.0033548`,
  `1.003355` twice (the second in `tooling/score_eval/corroboration_benchmark.py`) and
  `1.0033548378`. The largest difference is 2e-7 Da, below any tolerance in use.
  The double-bond equivalent has four implementations (*survey*).

### Two directories, not two architectures

The API lives in `api/routes` with `api/controllers`, and in `api/new/<feature>/`. The names
suggest a migration. The code does not: both use `@api_route` and `@api_controller`, the same
error body and the same session idiom, and they import each other. A contributor has to guess
which tree's habits to copy.

## 2. The plan

Five steps, one for each part of section 1. The issues inside a step are in order.

1. **Routes.**
   - Count calls to the 27 routes in production access logs (MAS-1853). A read-only prod job;
     the output names no client and no server.
   - Delete what nothing called, with a `removed` changelog fragment per path (MAS-1854, after
     the decision MAS-1823). `GET /api/match/samples` goes only once the SDK contract tests'
     `scratch_matched` fixture no longer reads it.
2. **Scripts.**
   - Take `cleanup_copied_batch_matches` out of the runner now (MAS-1855).
   - The runner records what ran on a deployment: script, version, times, outcome (MAS-1856).
   - Retire the finished one-offs (MAS-1865, after the decision MAS-1824 and MAS-1856).
   - One set-up, one `--dry-run` and one paging helper for the scripts that remain (MAS-1867,
     after MAS-1865). It changes no script's default.
3. **Layering.**
   - `gen_id` moves to `mascope_runtime`, on the standard library if it is fast enough, since
     that package is published (MAS-1857).
   - The two processors move into the backend's `file_converter` (MAS-1858). The readers stay
     in their libraries. No behaviour change; the reproducibility workflow is dispatched.
   - `deptry` for every library (MAS-1866, after MAS-1857 and MAS-1858).
4. **Dead and duplicated code.**
   - Delete the modules and dependencies nothing uses (MAS-1859).
   - One value for the 13C spacing, derived from the isotope masses, and one double-bond
     equivalent if the four agree; if they differ, a report and not a silent choice (MAS-1860).
5. **The API's conventions,** written once for both route directories, in
   [`developer_guide.md`](developer_guide.md) (MAS-1861).

Already filed and related: MAS-309 (drop the legacy multipart upload route) and MAS-308 (remove
the `tof-agent` scope and namespace).

## 3. Decisions for the owner

- **MAS-1823. Delete the unreferenced routes, or deprecate them for a release first?** Blocked
  by the log read. The recommendation: delete what the logs show uncalled on every production
  server, deprecate first anything that was called.
- **MAS-1824. When may a finished one-off script be deleted?** The recommendation: when the
  ran-once record shows it complete on every deployment, or the release that made it unnecessary
  is older than the oldest deployment.
