`ULTRA TRACE MASCOPE - DESIGN DOC - TOKEN KINDS`

# Token kinds: Upload, Read-only, Read-write

- **Status:** design
- **As of:** 2027-01-01
- **Tracked in:** [Access control by construction](https://linear.app/ultra-trace/project/access-control-by-construction-aa49a9d8a998)
  (Linear, P-MAS-29: the Upload kind is MAS-1829, Read-only and Read-write are MAS-1798; the
  questions of section 9 are the decisions MAS-1966 to MAS-1969)
- **What:** The three kinds of access token a user sees, which service gets which, how the server holds a token to its kind, and what happens to the tokens that exist.

Status: **design, nothing built** (2027-01-01). Routes, counts and file names were read on
`develop` at `e3c6322dc`. The owner chose the three kinds in MAS-1816 and asked for this note
before Read-only and Read-write are built. Where the text says "recommended", the owner has not
decided yet.

## 1. The three kinds

These are the words the Settings pane and the user docs would use.

| Kind | What it can do |
|---|---|
| **Upload** | Sends an instrument's files to Mascope and checks that they arrived. It opens nothing else. |
| **Read-only** | Reads the data you can see in Mascope and computes with it. It cannot add, change or delete anything. |
| **Read-write** | Also adds, changes and deletes data, as far as your role allows. |

A kind only narrows. A token still acts as its user, so a Read-write token of someone who may
only view a workspace changes nothing there.

Today every token is what the table calls Read-write, over the routes that take a token at all,
and the app does not say so.

## 2. Which service gets which kind

A token is minted for one of seven service names (`ALLOWED_SERVICES` in
`api/new/auth/access_token/config.py`).

| Service | In the app | Kind | Why |
|---|---|---|---|
| `mascope_sdk` | Jupyter Notebooks | Read-only or Read-write, the user picks | Most notebooks only read; some organise data or publish results |
| `ai-agent` | AI Agent | Read-only or Read-write, the user picks | The same routes as a notebook; its `apply` step needs writes |
| `file-agent` | File Agent | Upload | It watches a folder and sends files |
| `instrument-agent` | Instrument Agent | Upload | The File Agent inside an instrument control program; it makes the same calls |
| `file-converter` | not shown | none | Internal, see below |
| `tof-agent` | TOF Agent | none of its own | It is being removed, see below |
| `export-agent` | CSV Export Agent | none of its own | It is being removed, see below |

**`file-converter` needs no kind.** No user mints it: the mint route refuses the name. The server
makes one for each upload or peak computation, hands it to the converter with the work, and the
converter writes the results back with it. A kind is a word for a user, and no user meets this
token. It can still be bounded: it calls seven operations (`file_converter/api.py`), so it fits the
route table of MAS-1829 as a row of its own.

**`export-agent` is not an Upload token.** It reads data out, so Read-only is the kind it would
need. The owner decided in MAS-305 to retire the service, and no client for it is in this
repository, so no kind is built for it. MAS-308 removes it together with `tof-agent`, whose
client is not in the repository either, so its route list cannot be read from code.

**Until they are removed, both are shown as Read-write**, because that is what the server lets
them do. A label states what is enforced, never what is intended. For the same reason the word
Upload appears in the app only once MAS-1829 has shipped.

## 3. How each kind is enforced

Every bearer request passes `get_enabled_backends` (`api/new/auth/backend.py`). It resolves the
token's service, device and age, checks that the route takes tokens, and checks that the route
takes this service. Both checks below go there, so no route and no client has a part in them.

```mermaid
flowchart TD
  A[Request with a token] --> B{Route takes tokens?}
  B -- no --> X[Refused, 401]
  B -- yes --> C{Service has a route list?}
  C -- yes --> D{Route on the list?}
  D -- no --> X
  D -- yes --> OK[The user's role decides]
  C -- no --> E{Token is Read-only?}
  E -- no --> OK
  E -- yes --> F{Route changes state?}
  F -- no --> OK
  F -- yes --> Y[Refused, 403 with a code]
```

### 3.1 Upload: a list of routes

MAS-1829 builds one table from service name to routes. The File Agent and its SDK helpers
(`mascope_sdk/_agents.py`, `agents/file/src/mascope_file_agent/`) call seven operations with the
token:

- `GET /api/version`, for what the server supports;
- `GET /api/sample/files`, for the setup check and for whether an uploaded file was registered;
- `POST /api/auth/devices/token`, to renew the token;
- `POST /api/sample/files/upload/tus/`, and `HEAD`, `PATCH` and `DELETE` on
  `/api/sample/files/upload/tus/{uuid}`, for the resumable upload.

Pairing itself carries no token, and the acquisition record travels in the upload's metadata.
MAS-1829 owns the final list, older agents included.

### 3.2 Read-only: each route says whether it changes state

The HTTP verb does not answer the question, in either direction. Of the 120 operations that take
a token, 60 use a verb that changes state by convention (47 `POST`, 7 `PATCH`, 6 `DELETE`) and 60
do not (58 `GET`, one `HEAD`, one `OPTIONS`):

| | Changes state | Does not | Total |
|---|---|---|---|
| `POST`, `PATCH`, `DELETE` | 45 | 15 | 60 |
| `GET`, `HEAD`, `OPTIONS` | 1 | 59 | 60 |
| **Total** | **46** | **74** | **120** |

**What counts as changing state.** A route changes state when another user, or the same user
later, can read something different because of it: a row, a verdict, a file, a credential. A value
the server derives from stored data and keeps to save time does not count, and neither does a
temporary file made for the caller.

**The 15 queries sent as `POST`:**

- search and lookup: `/api/samples/search`, `/api/samples/facets`, `/api/cheminfo/mz/query`;
- series: `/api/match/records/ion/series`, `/api/batch-peaks/records/series`,
  `/api/sample/files/{sample_file_id}/peaks/timeseries`,
  `/api/samples/{sample_item_id}/peaks/timeseries` and its `/compute`;
- match previews: `/api/match/aggregate/batch/{sample_batch_id}`,
  `/api/match/aggregate/sample/{sample_item_id}` and its `/compound` and `/compounds`;
- fits: `/api/peak-assignments/sample/{sample_item_id}/fit/aggregate` and `/fit/visualize`;
- export: `/api/batch-peaks/batch/{sample_batch_id}/export`.

Four of them leave something behind that the definition allows. The sample's `timeseries`, its
`/compute` and `/fit/visualize` keep a computed time series in the sample's peak store. The export
writes a CSV to the caller's temporary files. A Read-only token needs them: the example notebook
`05_peaks_by_stage.ipynb` calls `/compute`.

**The `GET` that changes state** is `/api/datasets/acquisition`: it creates the year's acquisition
dataset when there is none.

**The declaration.** `@api_route` gains an argument, `changes_state`, and a route with
`token_access` must pass it. Leaving it out raises at import, as a malformed `token_access` does
today in `_token_access_settings`. So a new token route cannot be open to Read-only tokens by
omission. The six tus operations come from a library and are stamped by hand in
`sample_files_routes.py`; they get the second stamp in the same loop. The endpoint carries the
value as an attribute, and the token check reads it.

Three tests keep the declaration honest:

- `test_token_access_coverage.py` pins the value for every token route, as it pins `token_access`.
- A `PATCH` or `DELETE` declared as changing nothing fails, and so does a `GET` declared as
  changing state unless it is on a short list with a reason.
- On `develop` all 15 queries ask for the guest role and no more. A route declared as changing
  nothing that asks for a higher role fails. This is a cross-check, not the rule.

Two approaches were rejected. Refusing by verb needs an exception list kept away from the routes,
and misses the `GET` above. Deriving the answer from the role a route asks for works today by
coincidence, and some routes check the role inside the handler.

### 3.3 What is stored

One column on `access_token`: `read_only`, a boolean that is never null. The kind is derived in
one function: a service with a route list is Upload, a token marked `read_only` is Read-only, and
any other is Read-write. Storing the word instead would let a row disagree with the table.

- **A kind never changes.** To change it, the user generates another token.
  `resolve_token_context` caches what it reads about a token because those columns are written
  once; `read_only` joins them under the same rule.
- **It is written in the same `UPDATE` that names the service.** A token without a service name is
  refused, so no token is usable before its kind is set.
- **The column's default is true.** A mint that forgets the argument makes a token that can do too
  little. The device and converter mints pass false.

### 3.4 The refusal

A Read-only token on a route that changes state gets a **403** whose detail carries the code
`token_read_only`. It is raised as a `CodedHTTPException`, since a plain `HTTPException` loses the
code. A 401 would be wrong: the SDK adds "Please check your API token" to it, and this token is
valid. MAS-1829 refuses with 401 a route outside a service's list, as a narrowed route does today.
The two differ on purpose: here the user has a way forward.

## 4. Defaults

Two separate choices, each a question in section 9:

- **A new personal token** (MAS-1966): Read-only is recommended. Of the eleven SDK example
  notebooks, one sends a write that Read-only refuses, `11_assignment_round_trip.ipynb`.
- **The AI agent's token** (MAS-1967): Read-only is recommended, with Read-write generated on
  purpose by those who use `apply`. The server makes the refusal, so it holds whatever the
  agent's own code does.

## 5. Tokens that already exist

The server keeps only a digest of each token and no record of what it was used for. It cannot
tell a token that writes from one that only reads.

**The migration** adds the column and writes one value per row:

| Existing token | `read_only` | What changes for its holder |
|---|---|---|
| `mascope_sdk` | false (recommended) | Nothing: it stays Read-write until it expires or is replaced |
| `ai-agent` | true (recommended) | It goes on reading. Its next write is refused; an upgraded AI layer says what to do |
| `file-agent`, `instrument-agent` | false | Nothing here; MAS-1829's list makes it Upload |
| `tof-agent`, `export-agent`, `file-converter` | false | Nothing |

The `ai-agent` row goes further than the triage of MAS-1816, which recommended keeping personal
tokens as they are so that no notebook breaks. An AI token is no notebook's, and a token lives
360 days, so leaving them would put off the change by up to a year. MAS-1968 asks.

**An AI layer that was not upgraded gives the wrong reason.** Today's `mascope-ai` turns every 403
into "access denied", drops the server's sentence, and tells the user to ask a workspace admin for
a role they may already have. It is installed on the user's own computer, so upgrading the server
does not upgrade it. The fix therefore ships first (step 3 of section 8), and the changelog entry
of the migration tells AI agent users to upgrade `mascope-sdk` and `mascope-ai`, and to generate a
Read-write token if they use `apply`.

**Downgrading deletes the read-only tokens.** The older release does not know the column and would
accept them for every write. Their holders generate new ones, and the migration's docstring says
so.

**How a user finds out.** The Settings pane lists their tokens with the kind of each (section 6).
There is no such list today: the pane lists paired machines only, and no route returns a user's
personal tokens. The changelog entry and the SDK docs page say it too.

## 6. Where the user sees the kind

- **Settings, API Access Tokens, when generating.** The service list stays. For **Jupyter
  Notebooks** and **AI Agent** a second choice appears, **Read-only** or **Read-write**, with the
  sentence of section 1 under it. The new token is shown with its kind.
- **Settings, the list.** A new list, **Your tokens**: service, kind, when it was made, when it
  expires, and **Revoke**. It needs a route that returns these fields and never the token, and one
  that revokes a single token. **Paired machines** shows **Upload** on each File Agent and
  Instrument Agent.
- **The Pair an agent dialog.** It says today "Approving creates an access token for the agent".
  For the two agents above it would say "Approving creates an Upload token for the agent", with
  the sentence of section 1.
- **The SDK.** A new `ReadOnlyTokenError`, raised on the code `token_read_only`:

  > Refused to move dataset '...': this token is Read-only. Generate a Read-write token in
  > Mascope under Settings, API Access Tokens.

  It is a subclass of `PermissionDeniedError`, so existing handlers catch it. It needs a message
  of its own, because that error names the role the user lacks, and here the role is not the
  reason. The SDK's write helper rebuilds a `PermissionDeniedError` to name the object
  (`resources/_base.py`), and must keep the subclass. An SDK that predates it first says that the
  write needs a role, and then quotes the server's sentence, so that sentence must name the fix.
- **The AI toolkit.** `mascope_ai/errors.py` turns a `PermissionDeniedError` into "access denied"
  with a role. It gets a case for this error, so the agent tells the user what to generate. A
  toolkit that predates it gives the wrong reason (section 5).
- **The user docs.** In `docs/user/sdk/getting-started.md`, "Generate an API token" explains the
  choice, and "A token for an AI agent" no longer says the token can do everything. In
  `docs/user/sdk/index.md`, "What a token may change" applies to Read-write tokens. In
  `docs/user/instruments/index.md`, the pairing steps name the Upload kind. The access-token
  section of `docs/authorization.md` describes all three.

## 7. What this leaves open

- **Anything finer than three kinds**: a token for one workspace, a token that may save matches
  but not delete, a lifetime the user picks. The declaration of section 3.2 would carry a finer
  split. Nobody has asked for one.
- **MAS-333**, which refuses an agent token that is not bound to a paired device. It is about who
  holds a token, and this note about what the token opens. The two are independent and both apply.
- **The in-app agent** of [`ai_layer.md`](ai_layer.md), phase 4, which needs short-lived tokens of
  its own. It would mint them Read-only through the same column.
- **Sockets.** A service token opens the `/tof-agent` namespace and the file converter's events.
  Neither Read-only service has a namespace, so the kind is not checked there. MAS-555 makes the
  decision one path for REST and sockets; the kind belongs in it.

## 8. The build steps

In order, each one PR:

1. **The Upload list** (MAS-1829, filed). Independent of everything below.
2. **The declaration.** `changes_state` on every token route, with the three tests of section
   3.2. Nothing a user meets changes. `token_writes.json` can then leave out the queries, which
   its comment says it lists only because the check cannot tell them from writes. The check reads
   the published OpenAPI document, so the value has to be published there. Size S to M.
3. **The SDK and the AI layer.** `ReadOnlyTokenError` and the toolkit's case for it. Both react
   only to the code `token_read_only`, which no server sends yet, so nothing changes until step 4.
   The user docs say what leaves the deployment when an AI agent is used. Size S.
4. **The server** (MAS-1798). The column and its migration, the refusal, an optional kind on the
   mint route, and the routes that list and revoke a user's tokens. A mint that names no kind
   still makes a Read-write token, so the pane keeps working until the next step. The demo
   seeder's fixed tokens are written as Read-write, because the SDK's contract tests write with
   one. `libraries/ai/README.md` and [`ai_layer.md`](ai_layer.md) say that the token is the gate,
   which is true from here on. The callers listed below start to name the kind. Changelog under
   `security`, with the advice to upgrade of section 5. Size M.
5. **The app.** The kind choice, the **Your tokens** list, the pairing dialog, the default of
   MAS-1966 and MAS-1967, and the docs pages of section 6. The mint route now requires the kind
   for the two services that have a choice. Size M.

Step 3 comes before step 4 because the first Read-only tokens may be ones nobody generated: with
the recommended answer to MAS-1968, the migration of step 4 makes every existing AI Agent token
Read-only. A release that carries step 4 must carry step 3 too.

**Callers that mint without a kind.** Besides the Settings pane, these post only `service_name`
for one of the two services, and would fail at step 5. Step 4 makes each name its kind:

| Caller | Service | Kind |
|---|---|---|
| `tooling/assignment_bench/bench.py` (`token`; no CI job runs it) | `mascope_sdk` | Read-write, as today |
| `security/pentest/test_40_authorization.py` | `mascope_sdk` | Read-write, so that only the gate it tests can refuse the call |
| `libraries/sdk/tests/test_contract.py` | `mascope_sdk` | Read-write: it tests that a guest's role refuses the write |
| `libraries/ai/tests/test_ai_plans_contract.py` | `ai-agent` | Read-write: it applies plans |
| `libraries/ai/tests/test_ai_safety_contract.py` | `ai-agent` | Read-write, so that only the toolkit can be what blocks a write |
| `libraries/ai/tests/golden_transcripts/matrix/matrix_row.py`, two calls | `ai-agent` | The same in both: the second call exists to end the first one's token |
| Backend tests: `test_ai_agent_token.py`, `test_token_renewal.py`, and the unit tests that build an `AccessTokenRequest` | both | As each test needs |

The pen test also runs against deployments older than step 4. Those ignore the extra field,
because `AccessTokenRequest` does not forbid unknown ones, so naming the kind is safe there. The bench and `test_46_device_identity.py` also mint `file-agent` tokens, which have no
choice and need no kind.

**What MAS-1798's brief must change:**

- It becomes step 4 alone. Steps 2, 3 and 5 are filed as issues of their own, and steps 2 and 3
  block it.
- Its item 2, the AI layer's default, moves to step 5. Its item 4, the user docs, moves to step 3.
  Its item 3, the AI layer's own pages, stays.
- Its item 1 names the declaration of step 2 as the source, and the 403 with its code.
- It gains the migration's values, the downgrade, the token list and revoke routes, the demo
  seeder, the callers above, and the changelog's advice to upgrade.
- Its older text counts 59 state-changing operations. The list holds 60 now, and 45 of them
  change state.
- The dependency on MAS-1781, which is about `toolkit.py`, moves to step 3.

## 9. Questions for the owner

Each is a Linear issue labelled *Decision* that blocks MAS-1798.

1. **What is a new personal token unless the user asks otherwise?** (MAS-1966)
   1. Read-only unless the user picks Read-write. **Recommended.**
   2. Read-write unless the user picks Read-only.
   3. No default: the user picks before the button works.
2. **Which kinds can an AI agent's token be?** (MAS-1967)
   1. Read-only by default, Read-write on purpose. **Recommended.**
   2. Read-only only. The toolkit's `apply` then works for nobody.
   3. The same default as a personal token.
3. **What happens to the tokens that exist?** (MAS-1968)
   1. All stay Read-write until they expire or are replaced.
   2. Notebook tokens stay Read-write, AI Agent tokens become Read-only. **Recommended.** An agent
      whose `mascope-ai` was not upgraded gives the wrong reason for the refusal (section 5).
   3. All become Read-only. Every notebook that writes stops on the day of the upgrade.
4. **May a user hold a Read-only and a Read-write token at once?** (MAS-1969) Today **Regenerate**
   deletes the user's token of that service, so making one kind would stop the other.
   1. One of each kind per service. **Recommended.**
   2. One per service, as today.
   3. As many as the user wants, each with a name.

## 10. Related

- [`access_control_by_construction.md`](access_control_by_construction.md), section 2, step 4: the
  plan this note details.
- [`ai_layer.md`](ai_layer.md), section 7: why each write was opened to tokens one route at a time.
- [`device_identity_plan.md`](device_identity_plan.md): pairing, device tokens and their renewal.
