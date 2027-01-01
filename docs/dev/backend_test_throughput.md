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

  Parametrised, the unit tier's 7,524 functions are 10,712 test runs.

- **The unit tier needs a database to start, and almost none of it uses one.**
  - `tests/conftest.py` calls `_check_postgres_available()` at import, so with credentials set
    and no server every test fails before it runs, a pure function's test included.
  - Every unit test requests the engine: `tests/unit/conftest.py` binds the database through
    two autouse fixtures, `patch_db` (once a session) and `bind_db` (every test), which take
    the session factory and so the engine.
  - Measured in the review of this note's pull request, with a pytest plugin that counts the
    sessions opened during each fixture's setup and each test's call: 536 of the 10,712 runs,
    in 33 of the 386 files, touched Postgres. The other 10,176 touched nothing.
  - 308 of those runs, in 15 files, ask for no database fixture of their own. The code under
    test opens its session through `mascope_backend.db.async_session()`. Most are the
    assignment package's tests. So a fixture name does not say which tests need a database.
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
2. **The unit tier imports and runs without Postgres** (MAS-1864, after step 1).
   - The autouse binding stops creating the engine up front: a session maker that connects on
     first use.
   - The availability check runs at that first use, not at import.
   - The `db` marker comes from use, not from fixture names: a measured list, or a test that
     opens a session without the marker fails with a message that names it.
   - CI's unit shard runs the unmarked tests with no database service.

   A developer on a machine without Docker can then run 95 % of the unit tier.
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
