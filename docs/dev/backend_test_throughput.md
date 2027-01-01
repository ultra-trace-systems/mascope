# Backend test throughput

- **Status:** design
- **As of:** 2027-01-01
- **Tracked in:** [Backend test throughput](https://linear.app/ultra-trace/project/backend-test-throughput-f53457ea5953)
  (Linear, P-MAS-32, filed 2027-01-01: the steps are MAS-1850, MAS-1864, MAS-1852 and MAS-1851;
  the decision is MAS-1822)
- **What:** Cutting the backend suite's wall time: shard the CI job by directory now, let the unit tier run without Postgres, then give integration tests a database nobody else wrote to.

Status: **design, nothing built** (2027-01-01). Counts were read on `develop` at `faf1fba94`;
CI times were read off recent pull-request runs.

## 1. Why

The backend suite is the slowest required check on every pull request, and the merge queue runs
it again for each one. When the agent loop lands dozens of changes a day, its wall time sets how
fast `develop` can move.

- **One job, in series.** `test` in `.github/workflows/tests.yaml` starts one Postgres service
  and runs `uv run pytest server/backend/tests/ -v` with a 45-minute limit. Recent runs took 19
  to 29 minutes. MAS-1565 was the job running into its earlier 30-minute limit.
- **The tree:**

  | Directory | Test files | Test functions |
  |---|---|---|
  | `tests/unit` | 386 | 7,524 |
  | `tests/integration` | 212 | 2,997 |
  | `tests/migrations` | 63 | not counted |
  | `tests/system` | 7 | 34 |

- **The unit tier needs a database to start.** `tests/conftest.py` calls
  `_check_postgres_available()` at import, so with credentials set and no server every test
  fails before it runs, a pure function's test included. Most unit tests ask for no database
  fixture. How many do is not measured: a grep for engine and session fixture names matches 130
  of the 386 unit files, which bounds the files and says nothing of the tests.
- **A category shares one database for the session.** `async_engine_factory` makes one per
  category, and tests commit into it: 1,012 `.commit()` calls under `tests/integration`. What
  one test leaves, the next finds. So tests cannot run in parallel within a category, and some
  carry comments working around another test's rows.
- **Size has not bought coverage everywhere.** The suite is about 10,500 tests, and the two
  functions that delete a raw file with its rows and stored files, `delete_sample_files` and
  `delete_sample_file`, are named in none of them.

What already helps: each category's database is named for the checkout
(`mascope_test_<env>_<category>`), so runs from different checkouts do not collide, and
directories do not share state with each other.

## 2. The plan

1. **Shard the CI job by directory** (MAS-1850). A matrix over shards cut from measured
   timings, each with its own Postgres service, no xdist. A last job keeps the name `test`,
   needs the shards and is skipped for a docs-only pull request as today, so the required check
   and the merge queue's settings do not change. This needs nothing from the steps below and
   should come first.
2. **The unit tier imports and runs without Postgres** (MAS-1864, after step 1). The
   availability check moves into the engine fixture; a `db` marker is applied automatically to
   any test that requests an engine or session; CI's unit shard runs the rest with no database
   service. A developer on a machine without Docker can then run most of the unit tier.
3. **Per-test isolation for the integration tier** (MAS-1852, after the decision MAS-1822). A
   rolled-back transaction per test, a database per xdist worker cloned from a migrated
   template, or both. Its first task is a trial on one directory that counts what breaks.
4. **Tests for deleting sample files** (MAS-1851). Through the route: what is removed, what
   happens to a sample in a user's batch, a refusal, and a failure half-way. If the half-way
   state is inconsistent, that is filed as a defect, not fixed in the test change.

Not planned here: `mascope test run` on a developer's machine stays one run.

## 3. The decision

**MAS-1822. How does a test get a database nobody else wrote to?**

- A transaction per test, rolled back, with the session joined in savepoint mode. True per-test
  isolation. It does not fit code that opens its own connection, and the backend does that
  often: `async with async_session()` appears 552 times in 195 files under
  `server/backend/src`, 93 of them in `db/scripts` and `db/admin`.
- A database per xdist worker. It allows `pytest -n`, and isolates workers from each other but
  not the tests one worker runs.
- Both.

The recommendation is to run the trial before choosing: if most of what breaks under rollback is
the second-connection pattern, a database per worker alone.

## 4. Related

- `server/backend/tests/README.md`: how the suite's databases are made and named.
- `CLAUDE.md`, "Running tests": the commands, and why concurrent runs from different checkouts
  are safe.
- MAS-424: merge-queue runs may miss `develop`'s caches, which is the other half of queue time.
