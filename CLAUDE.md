# Mascope — agent guide

Mascope is a mass-spectrometry analysis web app: FastAPI backend (`server/backend`),
Vue 3 + PrimeVue frontend (`server/frontend`), shared Python libraries (`libraries/`),
Typer CLI (`tooling/cli`, entry point `mascope`). Postgres + Redis run via docker
compose. See `docs/dev/developer_guide.md` for the full picture.

The repository is **public** (github.com/ultra-trace-systems/mascope, Apache-2.0) - do not
assume it is private. Linking end users to GitHub files, raw URLs, or the issue
tracker is fine.

## Running your own instance (agents in worktrees)

Several worktrees on one machine can each run the full app at once against a
single shared Postgres/Redis. Use this when you need the stack up (backend
tests, e2e, manual checks) without colliding with other worktrees on the ports
or database.

The shared runtime home (`MASCOPE_PATH`) holds the infra, database volumes, and
secrets, and is shared by every worktree; `mascope dev run` still launches the
app from *your* worktree's source. Leave `MASCOPE_PATH` at the machine's shared
home — do not point it at your worktree, or you would spin up a second Postgres.

```sh
mascope dev up                 # shared Postgres + Redis (once per machine; idempotent)
mascope dev run --instance     # YOUR isolated stack for this worktree
```

`--instance` (or `-i`, or `MASCOPE_INSTANCE=1`) binds this worktree to a slot and
derives everything from it: a dedicated env with its own `mascope_<env>`
database and filestore, backend on `8090 + slot`, frontend on `5173 + slot`. The
binding is stable and recorded in `.runtime/instances.json`.

```sh
mascope instance list                  # all slots: env, ports, worktree
mascope instance show [--export]       # this worktree's instance (allocates if needed)
mascope instance rm <env> --purge      # release the slot + delete its filestore when done
mascope dev db drop --env <env> --yes  # then drop its database
```

Gotcha (Windows): mascope's terminal logs contain a glyph that crashes when
stdout is captured or piped under the default cp1252 encoding. When you capture
CLI output (as agents do), run with `PYTHONUTF8=1`; interactive terminals are
unaffected. See `docs/dev/developer_guide.md` →
"Running multiple instances on one machine" for the full picture.

## Running tests

| Suite | Command | Needs | Speed |
|---|---|---|---|
| Backend (pytest) | `mascope test run` or `uv run pytest server/backend/tests/` | Postgres (`mascope dev up`) | minutes |
| Libraries (pytest) | `mascope test run libraries` | nothing | fast |
| CLI (pytest) | `uv run pytest tooling/cli/tests/` | nothing (hermetic conftest) | seconds |
| File Agent (pytest) | `uv run pytest tests/` in `agents/file` | nothing (its own uv project; hermetic) | seconds |
| Frontend unit (Vitest) | `npm run test:unit` in `server/frontend` | nothing | ~1 s |
| Frontend e2e (Playwright) | `npm run test:e2e` in `server/frontend` | a running stack, see below | minutes |
| Deployment smoke | `bash tooling/smoke-test.sh` | a running stack | seconds |
| API benchmark | `MASCOPE_BENCH_TEST=1 uv run pytest server/backend/tests/system/benchmark/` | a running demo stack | minutes (scales the data) |

Run the suite that covers what you changed before finishing. Frontend unit tests are
the default place for new frontend tests; only reach for e2e when the behavior spans
the real backend.

**Concurrent backend runs from different checkouts are safe.** The suite's ephemeral
databases are named `mascope_test_<env>_<category>`, where `<env>` is a label - `MASCOPE_ENV`
if exported, else `wt_<checkout directory name>` - followed by a digest of the checkout's
absolute path. The digest is what isolates: neither the directory name nor an exported
`MASCOPE_ENV` is unique to a checkout on its own. Session teardown drops only what that run
created. `MASCOPE_TEST_ENV` replaces the whole segment, digest included, so two runs can
deliberately share one namespace - or a second run in the *same* checkout, which otherwise
still collides, can be given its own. A long env is truncated with a digest to stay inside
Postgres' 63-character limit, so read the real name off `psql -c "\l mascope_test_*"` rather
than assembling it by hand.

### The e2e stack

The hermetic e2e suite (`server/frontend/tests/e2e/`) targets the demo stack:

```sh
docker compose -f docker-compose.demo.yaml up -d   # frontend at http://localhost:8080
```

It comes preloaded with the published demo dataset and login `demo@mascope.app` /
`mascope-demo` (first start downloads ~150 MB). Point the suite elsewhere with
`MASCOPE_E2E_BASE_URL` / `MASCOPE_E2E_API_URL` / `MASCOPE_E2E_EMAIL` /
`MASCOPE_E2E_PASSWORD`. The upload spec needs a demo raw file
(`MASCOPE_E2E_RAW_FILE`; defaults to the local bundle cache under
`.runtime/demo/`, skips if none found).

### Writing and debugging tests

- Auth is handled once in `tests/e2e/setup/auth.setup.js` (API login → storage state).
  Seed further state through the `api` and `scratch` fixtures in
  `tests/e2e/fixtures/index.js`, not by clicking through the UI. The `scratch`
  fixture provides a per-test workspace + dataset and cleans up after itself.
- Prefer `getByLabel` / `getByRole` locators; add `data-testid` only where no
  accessible handle exists.
- e2e runs keep a trace on failure: `npx playwright show-trace test-results/<...>/trace.zip`.
  Debug a single test with `npm run test:only -- "<name>"` or `test:headed` / `test:trace`.
- Unit tests live in `server/frontend/tests/unit/`, mirroring `src/` paths
  (`tests/unit/lib/chem.spec.js` covers `src/lib/chem.js`).

## Where work is tracked

Roadmap work is planned in Linear (the Mascope team, key `MAS`); defects and
findings live here as GitHub issues. The split:

- **A bug or a review finding goes to a GitHub issue.** It is the public,
  code-anchored record: the repro, the file paths, and the PR that closes it
  with `Fixes #N`. Review agents file here.
- **A step of a plan is a Linear issue** in the plan's project, written as a
  self-contained brief (Context, Task with file paths, Where, Verify, Size).
  If the step also fixes a filed GitHub issue, the brief opens with the GitHub
  link and the PR says both `Fixes #N` and `Fixes MAS-N`, so both close on
  merge.
- **A GitHub issue a plan will close is attached to the Linear project, not
  copied.** It carries the `linear` label here, so `is:open -label:linear` is
  the backlog no plan owns.
- **A decision the owner must make is a Linear issue** labelled *Decision*, in
  the project it blocks. A line marked *call for the plan owner* in a brief is
  such a decision, not a task.
- **A plan starts as a design note in `docs/dev`** and a Linear project that
  links it. The note stays the record; Linear tracks the work and its
  progress.
- **A note's header says where it stands** (`docs/dev/README.md` has the
  fields). It starts `design`, tracked in its Linear project; it is
  `building` once that project has issues, and `built` when the last step is
  Done and what a user or operator meets of it is described in `docs/user` or
  `docs/maintaining.md`. `retired` means deleted, with a pointer in the note
  that superseded it. When a header changes, run
  `uv run python tooling/notes.py index`, which writes the README's table;
  `uv run python tooling/notes.py check` fails a note without the header, a
  `design` or `building` note tracked in `closed` or `none`, and a table that
  disagrees with the headers.
- **A gate is a `blockedBy`, never a sentence.** A prerequisite written only
  in a brief or a note is one nobody sees close. An issue gets `agent-ready`
  only when every prerequisite it names is a filed issue it is blocked by.
- **Branch names and PR bodies link the two.** A branch named from the Linear
  issue (`mas-NN-...`) or `Fixes MAS-NN` in the PR body moves the Linear issue
  by itself. GitHub Issues Sync and the bulk importer stay off.

GitHub labels are areas (`backend`, `frontend`, `library`, `cli`, `agent`,
`sdk`, `security`, `docs`, `ci`, `ops`) and flags (`matching`, `perf`,
`debt`, `design`, `test`, `blocked`, `linear`); the issue type (Bug, Task,
Feature) carries the kind. Milestones are not used.

## Conventions

- Conventional Commits (`type(scope): description`); ASCII-only commit messages,
  no Co-Authored-By trailers.
- **Rebase PR branches, never merge into them** - a PR should stay a linear
  series of commits on top of `develop`. When a branch conflicts,
  `git fetch origin develop && git rebase origin/develop`, resolve the
  conflicts, and force-push with `--force-with-lease`. A branch that is merely
  behind needs no rebase: `develop` merges through a merge queue, which tests
  each PR on the current `develop` plus the PRs queued ahead of it and
  rebases it on when they pass, so "Merge when ready" (or `gh pr merge <n>`)
  adds the PR to the queue rather than merging it. Do not merge `develop`
  into a PR branch - no "Merge branch 'develop' into ..." commits. If one was
  already made, `git reset --hard <pre-merge-commit>` and rebase instead;
  comparing `git rev-parse HEAD^{tree}` against the merge's tree confirms the
  conflict resolution survived unchanged.
- **A changelog entry is a file in `changelog.d/`, never an edit to
  `CHANGELOG.md`** - name it `<branch>.<section>.md` (`/` in the branch, and
  anything but letters, digits, `.`, `-` and `_`, written as `-`;
  `<section>` one of `added`, `changed`, `deprecated`, `removed`,
  `performance`, `fixed`, `security`) and write the entry in it exactly as
  `CHANGELOG.md` shows one: a `- **Bold lead.**` bullet, its continuation
  lines indented two spaces, no heading. When every PR appended to the same
  `[Unreleased]` section, each merge left every other open PR with an entry
  conflicting on GitHub, which merges without the repository's merge
  drivers; a file of its own touches no line another PR does. `CHANGELOG.md`
  changes only when a release is cut, by
  `uv run python tooling/changelog.py compile X.Y.Z`. The "Lint and format"
  check runs `tooling/changelog.py check` and fails a PR that writes under
  `[Unreleased]` or adds a fragment that would not compile. A branch that
  still has an entry there, from before the fragments, moves it once after
  rebasing onto develop. Resolve a `CHANGELOG.md` conflict **keeping both
  sides** (taking develop's side alone drops the branch's entry) and finish
  the rebase, which may also go through with no conflict at all. Then, if
  `tooling/changelog.py check` flags `[Unreleased]`, run
  `uv run python tooling/changelog.py extract` (it leaves out the entries
  develop already has as fragments) and fold the result into the commit that
  added the entry with `git commit --fixup` and an autosquash rebase, so
  every commit still passes. "A branch with an entry in `CHANGELOG.md`" in
  `changelog.d/README.md` has the exact commands.
- **A security fix files its entry under `security`, never `fixed`** -
  `changelog.d/<branch>.security.md`. That fragment is the one mark of a
  security-relevant fix: the monitoring host's check
  (`tooling/monitoring/security-fix-distance.py`) reads it from the moment
  the fix merges and reports each production deployment that does not run
  it yet. A security fix filed as `fixed` is one that check never sees. A
  fix is security-relevant when it closes a way to read, change or reach
  what an account or a visitor should not: an access check, a session or
  authentication flaw, an exposed secret or file, an injection.
- **Anonymize commit messages and PR descriptions** - this repository is public,
  so text pushed to GitHub must never contain real instrument names or IDs,
  customer names, internal or customer server hostnames, tailnet/LAN addresses,
  or raw-data file names that identify a site. Describe them generically
  instead ("a customer Orbitrap instrument", "a production server", "the LAN
  agent host") or use neutral placeholders ("server A", "instrument X"). The
  same applies to issue comments, code comments, and committed test data.
- **Docs are part of done.** A change in behaviour that a user or an operator
  meets updates its page in the same PR: `docs/user/how-it-works/` for what the
  app does, `docs/maintaining.md` for running and operating it, or the library's
  README. A design note in `docs/dev` does not count: it records the plan, not
  what shipped. A how-it-works page carries the literature references the
  method rests on, mirrored from the design note and the code comments, so a
  reader can check the method without reading either. Write it for its
  reader, a scientist using the app who has not read the PR: correct the
  passage the change makes wrong rather than appending a paragraph that
  describes the change, and leave out history, implementation detail and
  edge cases no user meets. A change no user can see needs no user-docs
  text, and the Docs line says so. "Writing for the reader" in
  `docs/dev/developer_guide.md` has the rules, which cover the help popovers
  and the tooltips too. The PR's `## Docs`
  section names the page it updated, or says why none is needed, or links the
  follow-up issue filed for it; a user- or operator-facing change with no
  Docs line is a review finding.
- **No screenshots in the user docs.** A screenshot goes stale with nothing
  to flag it when the UI changes, and it shows only one of the docs' light
  and dark themes. Say where a control is in words, naming it in bold as the
  app labels it, and draw a diagram as a `mermaid` fence. "User docs in dev"
  in `docs/dev/developer_guide.md` has the rest of the rules for writing them.
- **Lint Python before committing** - CI's "Lint and format" job runs
  `ruff check .` and `ruff format --check .` and fails the PR on any violation.
  Run `uv run ruff check --fix . && uv run ruff format .` before you commit.
- **The assignment packages' shape may not get worse.** The "Lint and
  format" job runs `tooling/structure.py check` over the backend's
  `peak_assignments` package and `mascope_tools/composition`: no new import
  cycle and none that takes in another module, no more imports of the
  package made inside a function, no module over 1,500 lines growing by more
  than 2 % and none crossing it, no function over 100 lines growing and none
  crossing it. A reading that got better passes, and the PR leaves the
  baseline alone: `structure.py tighten` locks gains in on develop, from the
  `Structure tighten` workflow. A PR touches the baseline only to make a
  reading worse: it runs `uv run python tooling/structure.py baseline`, commits
  `tooling/structure_baseline.json`, and says why under a `## Structure`
  heading in its body. `structure.py measure` prints the readings.
- **Dependency licences are gated**, both ecosystems - CI fails if any package
  declares a licence outside the allowlist in `tooling/check-licenses.py`,
  including non-SPDX free text such as "SEE LICENSE IN LICENSE.md". It checks
  whole lockfiles, not the PR's diff, so a pre-existing violation stays red
  until it is dealt with. Run it locally:

  ```sh
  uv run python tooling/check-licenses.py       # npm + Python
  ```

  The npm half reads `server/frontend/package-lock.json` directly and needs no
  install. The Python half reads the *installed* distributions, because
  `uv.lock` records no licence metadata at all - so it needs
  `uv sync --all-groups` first, and anything the lockfile names that is not
  installed is reported rather than skipped. A nightly audit
  (`licence-audit.yaml`) re-checks the npm lockfile of both develop and master,
  but the Python half only on master: auditing it means installing the tree,
  which runs its build backends, and the audit will not do that for another
  branch. develop's Python tree is covered by the per-PR gate alone.

  The File Agent's lockfile, `agents/file/uv.lock`, is checked on its own: it
  is another uv project with another environment, and the check has to run in
  that one. CI does it on Windows, where the agent is built and where the
  packages its lockfile names for Windows are installed to be read:

  ```sh
  uv sync --all-groups --directory agents/file
  uv run --no-sync --directory agents/file python ../../tooling/check-licenses.py agent
  ```

  PyInstaller is in that lockfile and is GPL. It is cleared by its whole name
  and for that lockfile alone (`PYTHON_SCOPED` in the script, which says why),
  and GPL is on no allowlist: a GPL package anywhere else is still a finding,
  PyInstaller in the root lockfile included.

  If it fails on something you added, read the actual licence - widening the
  allowlist to get green is the one response that defeats the check.
- CI (`.github/workflows/tests.yaml`) runs the "Lint and format" (ruff) job plus
  backend pytest, library pytest, CLI pytest, File Agent pytest, frontend unit,
  the dependency licence check, and the demo-stack e2e suite on every PR; releases are gated on
  `tooling/smoke-test.sh`.
- **A docs-only PR skips backend pytest and the e2e suite.** When every file a
  PR changes is under `docs/` or ends in `.md`, the "Changed paths" job in
  `tests.yaml` skips `test` and `End-to-end tests (demo stack)`; a job skipped
  that way passes its required check, and every other job still runs. So a
  backend or e2e test must not read a doc: one that did would go unrun on the
  very PR that changes the doc. A test that has to read one belongs in a suite
  that always runs, as the CLI tests read `docs/maintaining.md`.
- **A scheduled workflow that goes red files a GitHub issue.** The four
  nightlies (`reproducibility.yaml`, `benchmark.yaml`, `sdk-compat.yaml`,
  `licence-audit.yaml`) end in a `report` job that opens, or comments on, the
  one open issue labelled `ci` titled `Nightly CI: <workflow> is red`, with
  the run link and the jobs that failed (`.github/actions/nightly-failure-issue`).
  Nothing closes it but the fixing PR's `Fixes #N` or a person, so a green
  night cannot hide a break; triage picks the issue up like any other. A
  dispatched or pull-request run files nothing. A schedule runs master's copy
  of a workflow, so a change to these files reaches master in the same step
  as develop.
- The golden-dataset reproducibility check
  (`.github/workflows/reproducibility.yaml`) is required on PRs into `master`
  but does not run on PRs into `develop`. If a change can move the pipeline's
  output (raw reading, peak detection, calibration, matching), dispatch it on
  your branch before merging:
  `gh workflow run reproducibility.yaml --ref <branch>`. When the numbers move
  on purpose, the goldens need a new demo bundle (`docs/demo_dataset.md`).
