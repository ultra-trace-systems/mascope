# Quality gates beyond the assignment package

- **Status:** design
- **As of:** 2027-01-01
- **Tracked in:** [Quality gates beyond the assignment package](https://linear.app/ultra-trace/project/quality-gates-beyond-the-assignment-package-48da5cfb43db)
  (Linear, P-MAS-30, filed 2027-01-01: the steps are MAS-1831, MAS-1846, MAS-1847, MAS-1833
  to MAS-1836 and MAS-1838; the three decisions are MAS-1817 to MAS-1819)
- **What:** Widening the checks that already work: the structure check over processing, calibration, match and the frontend, more ruff rule families, a type checker on a narrow core, and two ESLint rule sets.

Status: **design, nothing built** (2027-01-01). Numbers were read on `develop` at `faf1fba94`
unless a line says *survey*, which marks a count from the 2027-01-01 review that was not read a
second time.

## 1. Why

Between 2026-10-01 and 2027-01-01 `develop` took about 2,400 commits, two thirds of them from
the agent loop, and the tree grew from about 1,900 tracked files to 3,400. A reviewer reads a
pull request; nobody reads the tree. A check in CI is the review that keeps pace.

**The structure check works where it applies.** `tooling/structure.py check` holds two packages,
the backend's `api/new/peak_assignments` and `mascope_tools/composition`, to "no worse than the
baseline": no new import cycle, no more function-level imports, no module over 1,500 lines
growing by more than 2 %, no function over 100 lines growing. The check landed in late November
2026 (MAS-1078), and MAS-1079 took the assignment package's last import cycle out at the same
time. In the six weeks of heavy work since, none has come back. Outside the two packages nothing
is held, and over three months the largest files grew like this:

| File (`server/backend/src/mascope_backend/`) | Lines on 2026-10-01 | Lines now |
|---|---|---|
| `api/controllers/sample/files/process/service.py` | 2,205 | 3,857 |
| `api/controllers/calibration/lib/calibration_mz_fit.py` | 1,311 | 3,329 |
| `api/controllers/calibration/calibration_controller.py` | 1,537 | 2,322 |
| `db/models.py` | 2,851 | 4,462 |

`_auto_process_sample_file`, every file's path into the app, is one function of 737 lines.
`re_process_sample_files` beside it is 557.

**Static analysis is thin.** Ruff selects `I, F, E, W`. With
`--select B,ASYNC,DTZ,PLE,RUF006,RUF012,S110 --ignore B008` it reports 989 findings over the
repository, tests included. The twelve largest rules:

| Rule | Count | Rule | Count |
|---|---|---|---|
| `B905` zip without `strict=` | 443 | `DTZ005` `datetime.now()` without tz | 22 |
| `DTZ001` datetime without tzinfo | 188 | `B018` useless expression | 18 |
| `RUF012` mutable class default | 97 | `B007` unused loop variable | 18 |
| `B904` raise without `from` | 61 | `ASYNC109` timeout argument | 11 |
| `ASYNC240` blocking path call in async | 34 | `B017` assert raises `Exception` | 10 |
| `B023` function uses loop variable | 32 | `ASYNC230` blocking open in async | 9 |

Ten smaller rules make up the other 46: `DTZ006` 8, `DTZ007` 8, `S110` 8, `DTZ011` 6, `B028` 5,
`B006` 4, `PLE2502` 3, `ASYNC110` 2, `DTZ901` 1 and `PLE0604` 1.

Three rules (`B905`, `DTZ001`, `RUF012`) make up three quarters of the 989 and are the least
likely to find a bug. The rest is about 260 findings, some of which will be real: a loop
variable captured by a closure, a blocking file call on the event loop.

No type checker runs. The SDK ships a `py.typed` marker, so its users' checkers trust
annotations that nothing has checked.

**The frontend has no ratchet.** `server/frontend/src` is 233 JavaScript and 165 Vue files with
no TypeScript; `jsconfig.json` sets a path alias and nothing else; ESLint runs
`pluginVue.configs['flat/essential']`, the smallest Vue set.
`lib/panes/PanePeakAssign/card/useAssignmentCard.js` is 2,645 lines in one exported function,
and `lib/dialogs/DialogTargetCollectionOp.vue` is 1,996.
[`frontend_design_system.md`](frontend_design_system.md) says an icon-only button always has an
`aria-label`; 47 of 75 had none (*survey*).

**Declared support is wider than what is tested.** The SDK, AI and viz packages declare
`requires-python = ">=3.10"`; every CI job that runs tests uses 3.12.

## 2. The plan

Each step is a Linear issue with its own brief. Steps without a stated blocker can start in any
order.

1. **The structure check watches three more packages** (MAS-1831):
   `api/controllers/sample/files/process`, `api/controllers/calibration` and
   `api/controllers/match`. Today's readings become the ceiling. MAS-1406 asks the same for the
   socket and API packages and can follow with a one-line change.
2. **Split along seams that are already marked**, each after step 1 so the split is held:
   - `_auto_process_sample_file` into one function per stage over an explicit run state
     (MAS-1846). Its twelve stages are already named by comments.
   - `calibration_mz_fit.py` into its base handler, its TOF and Orbitrap handlers and its report
     functions (MAS-1847).

   Neither changes behaviour, and both dispatch the reproducibility workflow before merging.
3. **Ruff: the `B` rules bar `B905`, with `ASYNC`, `PLE`, `S110` and `RUF006`** (MAS-1833), in
   two pull requests. `B905`, `DTZ` and `RUF012` are left out with their counts written beside
   the `select` list, and the first pull request says what their non-test hits are.
4. **A type checker on a narrow core** (MAS-1834, after the decision MAS-1817): the SDK first,
   then `db/retry.py`, `api/lib` and `json_safe.py`. The scope is a path list that only grows,
   not a whole-repository target.
5. **The frontend:**
   - `checkJs` over `src/api` and `src/lib/store`, the two folders that carry the API's shape
     (MAS-1835);
   - ESLint's `vue/no-v-html` and the accessibility rules, and a label on every icon-only button
     (MAS-1836);
   - a size ratchet for files (MAS-1838, after the decision MAS-1818).

Already filed and related: MAS-1109 (split the five longest functions of the assignment
package, GitHub #3407) and MAS-1110 (hold the package to its stated layers, GitHub #3408).

## 3. What a contributor meets

A step that adds a check also adds its line to `CLAUDE.md`'s conventions, beside the ruff and
structure bullets, so the command to run before committing is in one place. A check that needs a
new job step changes `.github/workflows/tests.yaml`, which a person pushes.

A pull request is never asked to fix what it did not touch: every check here either starts from
a baseline of today's readings or is switched on with its existing findings fixed in the same
change.

## 4. Decisions for the owner

- **MAS-1817.** Which type checker, and over which paths. The recommendation is pyright in basic
  mode on a path list, SDK first.
- **MAS-1818.** Whether the frontend's size ratchet lives in `tooling/structure.py` or in
  ESLint. The recommendation is `structure.py`: ESLint has no baseline, and hand-edited
  overrides are the collision MAS-1162 removed from the backend's check.
- **MAS-1819.** Whether the SDK, AI and viz packages are tested on Python 3.10 or their floor is
  raised to 3.12. The recommendation is to test on the floor.
