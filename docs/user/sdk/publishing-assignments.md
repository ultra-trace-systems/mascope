# Publishing an assignment run

An engine outside Mascope can read a sample's peaks through the SDK, assign
them, and publish the result back as an assignment run. An imported run is
stored and shown like a run Mascope computed: the run selector lists it under
the name of the engine that produced it, the sample's ledger shows its rows,
and the batch ledger takes the sample's peaks from it. This page says what a
client must send and what the server does with it. How a run is read, and what
the ledger shows of an imported one, is under
[Assignment runs](../how-it-works/peak-assignment.md#assignment-runs); an
engine that works on the batch as a whole publishes through the batch-level
import instead
([Importing an engine's batch result](../how-it-works/peak-assignment.md#importing-an-engines-batch-result)).

The operation is `POST /api/peak-assignments/sample/{sample_item_id}/runs/import`.
The SDK wraps it as `mascope.peak_assignments.import_run` (below); another
client calls it with an API token the way
[Calling the API directly](index.md#calling-the-api-directly) describes. The
server refuses an import in these cases:

| Case | Answer |
|---|---|
| The caller is not an **editor** in the sample's workspace | 403 |
| Peak assignment is switched off on the server | 403 |
| The sample is a blank, on which an in-app run is refused too | 422 |
| Another run on the sample has not finished | 409, naming the run |

## From the SDK

`import_run` takes the rows as a DataFrame, one row per peak, with the fields
of [A row](#a-row) as columns. It follows the rest of this page for you: it
chooses the `import_id`, splits the rows into requests that fit the server's
limits, continues from the row count the server reports, and returns the new
run's id.

```python
run_id = mascope.peak_assignments.import_run(
    sample_id,
    rows,
    engine="my-engine",
    engine_version="0.3.1",
    tier_bands={"assigned": 0.75, "candidate": 0.45},
    calibration={"method": "none"},
)
```

- It checks the frame before it sends anything, and raises
  `ImportValidationError` naming the column and the rows at fault: a missing
  required field, a value that is not one of a field's allowed values, two
  rows for one peak, an owner that is not a row of the frame, or a NaN in
  `sample_peak_mz` or `sample_peak_intensity`. A NaN anywhere else is sent as
  null.
- Where the frame has a `tier` column, it also refuses a row that states a
  tier its `fit_score` alone is too low for, because the evidence the server
  sets the tier from is never higher than the fit score ([Tiers](#tiers)).
  The server finds any other disagreement.
- An `adduct` column of notations (`[M+H]+`) fills in
  `ionization_mechanism_id` where a row has none. The id is that of the one
  mechanism the server lists under exactly that notation, and null where
  there is not exactly one.
- A frame read with `get()` can be imported as it is. Its `tier` is not sent,
  and the server derives each row's tier again; where the frame has no
  `engine_tier`, its `tier` is sent as `engine_tier`. Its `level` is sent as
  `engine_level` in the same way, because an import cannot set a row's own
  level. Owner links are sent from `iso_child` rows only.
- The first request and the last are each sent once. If the answer to either
  is lost, the error says where to look for the run. A request that is
  refused because another request on the sample is still being applied
  ([One request at a time per sample](#one-request-at-a-time-per-sample)) is
  sent again after a pause.
- If the server refuses a request after the run was created, or a request
  between the first and the last gets no answer on any try, the run is
  deleted before the error is raised, so no run is left in status
  `importing`. `abandon_import(sample_id, run_id)` deletes a run that a lost
  answer to the first or the last request left behind.
- A frame with far fewer rows than the sample's latest completed run is
  published with a warning, for the reason under
  [What an import replaces](#what-an-import-replaces-and-what-it-keeps).

The tutorial notebook `11_assignment_round_trip.ipynb` shows the whole round
trip on one sample: it reads the peaks, assigns them with a small engine,
imports the run, reads it back and compares it with Mascope's own run on the
sample.

## The request

| Field | Meaning |
|---|---|
| `engine` | The engine's name, which the run selector shows. `mascope`, `mascope-copy` and `batch` are reserved for the server's own runs and refused in any capitalisation (422). Name the engine, not the build: the server keeps runs per engine name ([What an import replaces](#what-an-import-replaces-and-what-it-keeps)) |
| `engine_version` | The engine's version string |
| `tier_bands` | The `assigned` and `candidate` thresholds the engine tiered with, on the evidence scale ([Tiers](#tiers)). The key `identified` is accepted as another name for `assigned` |
| `calibration` | What the engine calibrated against, as JSON in a layout of the engine's choosing. Mascope does not require the sample's m/z calibration to be verified for an import, so it records this declaration instead, and the run selector labels the run from it. An engine that calibrated nothing says so here |
| `scoring_width` | Optional: the mass-error width the engine scored at, as `sigma_ppm` and `sigma_source`, and optionally the centre it corrected by, as `mu_ppm` and `mu_source`. The run listing returns them under those names. The SDK's `import_run` does not send this field |
| `config` | The engine's run configuration, as JSON. The server stores it unchanged and never reads it |
| `rows` | The assignment rows ([A row](#a-row)) |
| `chunk` | Where this request belongs in the import ([One import, one or more requests](#one-import-one-or-more-requests)). Required even when the import is a single request |

`engine`, `engine_version` and `chunk` are required on every request.
`tier_bands` and `calibration` are required on the request that creates the
run, and `scoring_width` and `config` are read from that request only.

| Limit | Value | A request over it |
|---|---|---|
| `config`, `calibration` | 64 KB each | 422 |
| Rows in one request | 1000 | 422 |
| Size of one request | 5 MB | 413 |

Every response reports the row limit as `max_rows_per_request`. Size the
requests from that value rather than from a fixed number.

### A row

A row has the fields of a ledger record as the API returns one, without the
ones the server sets itself: it assigns `peak_assignment_id`,
`peak_assignment_run_id` and `sample_item_id`, and leaves the calibrated
confidence columns empty. `sample_peak_id`, `sample_peak_mz`,
`sample_peak_intensity` and `role` are required, and every other field is
optional.

| Field | Meaning |
|---|---|
| `sample_peak_id` | The peak, which must exist in the sample. The whole import may hold at most one row per peak |
| `sample_peak_mz`, `sample_peak_intensity`, `sample_peak_tof` | The peak as the engine observed it. The intensity must be the quantity Mascope's own engine uses for the instrument: **peak height for an Orbitrap file, peak area for a TOF file**. It weights the sample's vote in the batch ledger, and the server cannot detect the wrong quantity |
| `role` | `M0`, `iso_child`, `reagent`, `artifact` or `unassigned` |
| `assigned_formula`, `ion_formula`, `isotope_label`, `isotope_formula` | What the engine assigned |
| `ionization_mechanism_id` | The id of the row's adduct in the server's list of mechanisms ([Ionization mechanisms](#ionization-mechanisms)). It may be left out, since an engine names adducts by notation. A supplied id must exist on this server and have the sample's polarity (422 otherwise); it need not be a mechanism of the sample's ionization mode |
| `source` | What decided the row: `database` (the target library), `untargeted` (the formula search), `manual` (a person), `reagent` (the peak is an ion of the ionization source itself) or `artifact` (the peak is an instrument side lobe) |
| `fit_score`, `mz_error_ppm`, `abundance_error` | The engine's measurement. `fit_score` is between 0 and 1, and is stored and returned exactly as supplied |
| `tier` | The row's tier. Better left out, so that the server derives it ([Tiers](#tiers)) |
| `engine_tier` | The tier the engine itself concluded, where its own rules put the peak in another tier than the bands would. Stored as supplied and checked only to be one of the four tiers. Nothing is ranked by it |
| `engine_level` | The identification level the engine itself stated, on the level scale of the reference engine, Peaky (scale version 0.13): `5a`, `5b`, `4a` to `4c`, `3a` to `3d` or `2a` to `2c`, or one of the scale's two values that are not a level, `reagent` (a reagent ion) and `NA` (not assessed on the instrument class). Anything else is a 422, including `1`: level 1 is a confirmed structure, which only a person claims, in review. Stored as supplied and never translated to Mascope's own scale. Nothing is ranked by it. It is returned beside the row's own `level`, which an import never sets. The app shows only the codes Mascope's own scale has |
| `target_compound_id`, `target_ion_id` | For a `database` row, the library compound and ion it names. A supplied id must exist on this server |
| `owner_sample_peak_id` | For an `iso_child` row, the `sample_peak_id` of its owner row in this import. The server replaces it with the owner's assignment id when the import completes. An owner that is not in the import is a 422, and so is an owner that is itself an `iso_child` |
| `alternatives`, `provenance` | The detail the peak inspector shows: the alternatives the engine considered, and how it scored the row. Some keys of `provenance` are reserved ([Reserved provenance keys](#reserved-provenance-keys)) |

### Tiers

The server sets a row's tier from its **evidence**: the `fit_score`
multiplied by the chemical plausibility of `assigned_formula`, a factor of at
most 1 that the server computes from the formula. It compares the evidence
with the run's `tier_bands`. At or above the `assigned` threshold the row is
`assigned`, at or above the `candidate` threshold it is `candidate`, and
below that it is `below_assignability`.

- A row that states no `tier` gets the tier the server derives.
- A row that states a `tier` must state that same tier. A disagreement is a
  422 naming the evidence and the fit score it came from.
- A row with no `fit_score` or no `assigned_formula` has no evidence. It may
  be `unassigned` or `below_assignability`, the two tiers Mascope's own
  engine writes without a score.

Stating the tier gains nothing, and an engine that states it has to
reproduce this server's plausibility rules exactly or have its import
refused. That is why the field is better left out.

An engine whose own rules put a peak in a lower tier than its evidence alone
gives records that tier in `engine_tier`. Reading the ledger with the
`tier_disagrees` filter returns the rows where `engine_tier` and `tier`
differ. With the ledger's **Engine tier and level** view option on, the tier
chips count and filter by the engine's tier, and the **Tier** and **Level**
cells show the engine's tier and level as a second chip. The engine's
identification level goes in `engine_level`: `get()` returns it, and the peak
inspector shows it next to Mascope's level. A batch-level import takes the
same two fields, and a free-text `engine_claim` beside them
([Importing an engine's batch result](../how-it-works/peak-assignment.md#importing-an-engines-batch-result)).

### Ionization mechanisms

`mascope.ionization.list()` lists every adduct this server can name, whether
it came with Mascope or was added by a user. It does not say which ionization
channels to search: an engine that searches every mechanism in the list
searches far more channels than its ion source produces. Choose the channels
from the engine's own knowledge of the chemistry, and use the list to look up
the id of the adduct a row found.

### Reserved provenance keys

The app reads some keys at the top level of a row's `provenance` and shows
them as Mascope's own judgement, so the server does not store what an import
sends under them:

| Top-level key of `provenance` | What the server does |
|---|---|
| `p_correct`, `calibration`, `corroboration`, `identification_level` | Removes the key before it stores the row |
| `evidence`, `plausibility` | Replaces the value with the one it computes itself. These are the two numbers the row's tier was set from |

A request that carries these keys is accepted all the same. Keep the engine's
own numbers under another key: `provenance.engine_provenance` is the
convention, and the server stores it unchanged.

As a result, an imported row's calibrated P(correct) is always empty in the
ledger. A batch peak's P(correct) is computed only from the samples whose
rows Mascope calibrated, so it is empty where only imported rows support the
peak.

## One import, one or more requests

The ledger of a sample with many peaks, with alternatives and provenance, is
tens of thousands of rows, so an import may be sent in several requests:

1. The first request has no `chunk.run_id`, has `chunk.index` 0, and carries
   a `chunk.import_id` that the client chooses and that is unique per sample.
   The server creates the run in status `importing` and returns its id.
2. Each later request carries that `run_id` and the same `import_id`, and
   sets `chunk.index` to the number of rows the server has accepted so far,
   which the previous response reported as `rows`. The index is a row
   **offset**, not a count of requests.
3. The request with `chunk.complete: true` finishes the import. The server
   checks the rows as a whole, links each `iso_child` row to its owner, sets
   the run to `completed` and updates the batch ledger from it. For a short
   ledger this may be the first and only request.

Every accepted request is answered with the standard list envelope, and the
import's state is the one record in `data[0]`:

| Field of `data[0]` | Meaning |
|---|---|
| `peak_assignment_run_id` | The run |
| `run_status` | `importing` or `completed` |
| `rows` | The rows the run holds so far, which is the next request's `chunk.index` |
| `max_rows_per_request` | The most rows one request may carry |

Read the run's state from `data[0].run_status`: the envelope's own `status` is
the literal `"success"` on every accepted request.

### Sending a request again

A client sends a request again when it times out, and a request that timed
out may still have reached the server. So every request of an import can be
sent again safely:

| Request sent again | What the server does |
|---|---|
| The first request, with the same `import_id` | Answers with the run it already created for that `import_id`, and creates no second run. This is why `import_id` is required |
| The request that brought the run to its current row count | Applies nothing, and reports that row count again |
| A request whose `chunk.index` is ahead of the row count, or inside rows already applied | Refuses it with a 409. Continue from the last `rows` the server reported |
| The last request, after the run was completed | Answers with the original success, and does not update the batch ledger a second time |

### One request at a time per sample

The server applies one request per sample at a time. A request that arrives
while another on the same sample is still being applied is refused with a 409
whose `detail.code` is `assignment_claim_held`. Nothing of it was applied,
and the same request is accepted once the other has finished. A request sent
again after a timeout gets this answer while its first attempt is still being
applied: wait, and send the same request again.

Starting an in-app run (`POST /api/peak-assignments/sample/{id}/assign`) can
be refused for the same reason, for example just after a run reaches
`completed`, while the batch ledger is still being updated from it. That 409
has its own code: `detail.code` is `assignment_in_flight`,
`peak_assignment_run_id` is null and `claim_held` is `true`. It started
nothing; send it again after a pause, as the SDK's `assign` does. A 409 from
this operation that names a run has no `claim_held`, and means that the run
is still in progress.

The body of any other 409 is a message for a person, so do not parse it. Read
the state from the API instead: the run listing
(`GET /api/peak-assignments/sample/{id}/runs`, which lists runs of every
status) has the unfinished run and its id, and the last response the client
received has the accepted row count.

### An import left unfinished

A run left in status `importing` blocks every later import and in-app run on
its sample. A client that still has the run id can go on sending rows. A
client that does not deletes the run:
`DELETE /api/peak-assignments/sample/{sample_item_id}/runs/{run_id}` removes
an `importing` run with the rows it holds, for an editor of the workspace. A
`completed` run cannot be deleted this way; it is removed only when the
server deletes old runs (below). If the client does neither, the server's
nightly cleanup deletes an `importing` run older than 24 hours.

## What an import replaces, and what it keeps

**An import adds a run and changes no other.** It always creates a new run,
and leaves in-app runs and earlier imports as they are. The ledger shows the
latest completed run by default, whatever engine produced it, so a new import
is what a reader sees unless they pick another run. The run selector names
each run's engine.

**Old runs are deleted per engine.** Each night the server keeps the two
newest completed runs per sample *and engine*, and deletes that engine's
older ones. An engine that publishes again therefore pushes out its own older
runs, never Mascope's. Across all engines a sample keeps at most twelve runs,
not counting the runs of Mascope's own engine. To make a published run the
latest one again, publish it again. The batch ledger still says which engine
read each batch peak's samples after the run is deleted: `member_engines` on
its rows counts them per engine.

**A partial import is allowed, and the batch ledger then holds only its rows
for the sample.** A run may cover some of the sample's peaks, and the ledger
shows the rows the run has. The batch ledger, though, takes everything it
holds of a sample from that sample's latest completed run: publishing twenty
rows of interest on a sample of thirty thousand peaks removes that sample's
other peaks from the batch ledger, and can remove batch peaks that only this
sample supported. Publish a row for every peak where the batch ledger
matters.

**The calibration is recorded, not checked.** Mascope refuses an in-app run
on a sample whose m/z calibration is not verified. An import is not held to
that, since the engine calibrated on its own, and the run selector shows the
`calibration` the request declared. The batch ledger corrects each sample by
one mass offset before it groups the samples' peaks, and computes that offset
from the run's own `mz_error_ppm` values, so for an imported run the offset
is relative to the engine's calibration.

**Verdicts on imported rows stay out of the confidence calibration.** You can
verify an imported assignment, and the verdict is kept, listed and shown. It
is not used for the instrument-wide confidence calibration, which is fitted
on in-app runs only, so an imported engine's scores cannot change the
P(correct) shown for other assignments.
