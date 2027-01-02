# Access control by construction

- **Status:** building
- **As of:** 2027-01-01
- **Tracked in:** [Access control by construction](https://linear.app/ultra-trace/project/access-control-by-construction-aa49a9d8a998)
  (Linear, P-MAS-29, filed 2027-01-01: the steps are MAS-1826, MAS-1845, MAS-1827, MAS-1829 and
  MAS-1830, with MAS-555 for the socket half; the three decisions are MAS-1814 to MAS-1816)
- **What:** How a missing access check becomes a failing test instead of a review finding: one registry from id kind to check, a test that walks every route against it, checks that travel with the id's type, and tokens narrowed per service.

Status: **building** (2027-01-02): step 4 is built, the others are not. Code anchors were read on `develop` at
`faf1fba94`. This note is about the shape of the access checks, not about any one route. Single
findings are fixed one at a time in the Linear project *Release 2.0 and the security campaign*
and are not described here.

## 1. Why

Mascope's access model is in [`docs/authorization.md`](../authorization.md): a global role per
account, and workspace membership that decides which data the account reads and writes. The
model is sound. What this note is about is how a route states that it follows it.

**A check is expressed several ways.** The object checks live in
`server/backend/src/mascope_backend/api/new/workspaces/dependencies.py`, the global-role
dependencies beside it in `api/new/auth/dependencies.py`:

- a global-role dependency on the route (`guest_user`, `editor_user`, `admin_user`,
  `owner_user`);
- a path dependency made by `require_workspace_role`, `require_dataset_role`,
  `require_batch_role` or `require_sample_role`;
- a `check_*` call in the handler or its controller (`check_batch_access`,
  `check_sample_file_instrument_access`, their `_bulk` forms and a dozen siblings);
- a query filtered by the caller's scope (`workspace_scope_for_user`,
  `where_collection_visible`);
- a fetch followed by a check of what was fetched.

A path id is covered by a dependency declared on the route. An id inside a request body is
covered by a call in the handler. Both are correct; only the first can be read off the route's
signature by a test.

**No test asks the structural question.** `server/backend/tests/unit/api/routes/` already walks
every route the app registers, five times: that each renders through `@api_route`
(`test_api_route_coverage.py`), sits behind the password gate, declares its token access as
`security/pentest/token_writes.json` lists it, uses the right verb for a side effect, and reads
no binding's provenance from its caller. The fifth, `test_binding_provenance_is_no_input.py`,
already walks every request model a route reads into, which is the walk step 1 needs. None
asks whether each object id a route takes is covered by a check. The assessment suite
(`security/pentest`) probes a fixed list of cross-workspace cases by path id and by socket room.

**A token is as wide as its user.** `docs/authorization.md` says so, and
`token_writes.json` lists the 59 state-changing operations a token may call. A route opts in
with `@api_route(token_access=True)` (112 routes) or names the services it takes,
`token_access=("file-converter",)` (one route, the rematch of a single sample). So the default for a service's token is
everything its user may do. A File Agent's device token is kept on an instrument PC and needs a
handful of routes: pairing, the resumable upload, the acquisition record.

**Two models meet at the instrument.** Instrument configurations and ionization modes are shared
reference data under the global role; an instrument's raw files are guarded by its instrument
workspace. Between them sit values computed from the files and keyed by instrument name. The
compound library is likewise global while target collections belong to a workspace. Where the
line runs is a product decision (section 4), and once taken it should be one sentence a reviewer
can apply to a new route.

**REST and sockets decide a bearer token separately.** `authenticate_socket_connection`
(`socket/auth/service.py`) and the REST dependencies repeat the service and device checks, and
the `/file-converter` namespace has a check of its own (GitHub #1846).

## 2. The plan

In order. Each step is a Linear issue with its own brief.

1. **A registry and a route-walk test** (MAS-1826). One module maps each id kind a request can
   carry (`workspace_id`, `dataset_id`, `sample_batch_id`, `sample_item_id`, `sample_file_id`,
   `target_collection_id`, `instrument`, `filename`) to the dependencies and checks that cover
   it. A test walks the app's routes and, for every path parameter and request-model field with
   a registered name, finds the covering check. It first runs as a report; what it finds is
   filed privately and fixed; it lands as a gate whose exception list holds only routes that
   need no check, each with its reason.
2. **The check travels with the id's type** (MAS-1845, after step 1). An annotated type per id
   kind in the request models, and one route-level dependency that runs the registry's check for
   every guarded field. The mechanism is proposed and tried on one route family first; the
   others follow as their own issues.
3. **A rule moved from call sites into the file library's helper** (MAS-1827). Its brief is in
   the issue; this note gains the detail when the step has shipped.
4. **A route allowlist per token service** (MAS-1829, after the decision MAS-1816). Built: one
   table from service name to the routes its tokens may call, `SERVICE_ROUTES` in
   `api/new/auth/access_token/service_routes.py`, read by the auth selector and by
   `test_token_access_coverage.py`. A File Agent's token reaches the upload routes and nothing
   else. A read-only scope for personal and AI tokens is the other half of that decision.
5. **One bearer-token decision for REST and sockets** (MAS-555, GitHub #1846). Already filed in
   the security campaign; listed here because it is the same consolidation. MAS-308 removes the
   `tof-agent` namespace, one of the three it names.
6. **More classes of case in the assessment suite** (MAS-1830), parametrised over the registry
   of step 1 so a new route is probed without a new test. The classes are listed in the issue.

## 3. What this does not do

- It does not change the access model or any role's rights. Steps 1 to 3 and 5 make existing
  rules harder to get wrong; only steps 4 and the decisions below change what a credential can
  do.
- It does not replace the per-finding fixes. Those stay in the security campaign, each with a
  `security` changelog fragment so `tooling/monitoring/security-fix-distance.py` sees it.
- Release-path trust (who may publish an image or a wheel) is a separate issue, MAS-1797.

## 4. Decisions for the owner

Each is a Linear issue labelled *Decision* in the project.

- **MAS-1814.** Whether data derived from an instrument's files (fitted instrument functions,
  calibration state) follows the instrument workspace as the files do, or stays shared reference
  data with that said plainly in `docs/authorization.md`. The recommendation is a split by
  origin: what a person typed stays shared, what is computed from files is guarded like the
  files.
- **MAS-1815.** Whether the compound library stays writable by every global editor when the
  collections that use a compound belong to workspaces. The recommendation is that a write
  follows the collections that hold the compound.
- **MAS-1816.** Whether tokens are narrowed by a read-only flag, by a route allowlist per
  service, or both. The recommendation is both, the device allowlist first.

## 5. Related

- [`device_identity_plan.md`](device_identity_plan.md): pairing and device tokens, and MAS-333,
  which refuses a non-device token on the agent scopes.
- [`ai_layer.md`](ai_layer.md), section 7: why each token write was opened one route at a time.
- `security/pentest/README.md` for the assessment suite, and `tooling/monitoring/README.md`,
  section 10, for how it runs against staging on a schedule.
