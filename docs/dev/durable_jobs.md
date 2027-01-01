# Durable jobs: processing off the API workers

- **Status:** design
- **As of:** 2027-01-01
- **Tracked in:** [Durable jobs: processing off the API workers](https://linear.app/ultra-trace/project/durable-jobs-processing-off-the-api-workers-3f906860b0c7)
  (Linear, P-MAS-31, filed 2027-01-01: MAS-1839 measures, MAS-1840 and MAS-1842 stand alone,
  MAS-1843 writes the design, MAS-1849, MAS-1862 and MAS-1863 build it; the two decisions are
  MAS-1820 and MAS-1821)
- **What:** Why processing, rematch and assignment runs might leave the API workers for a job table drained by a worker process, what has to be measured and decided first, and the two fixes that do not wait for that.

Status: **design, nothing built and nothing measured** (2027-01-01). Code anchors were read on
`develop` at `faf1fba94`. This note says why and in what order. It does not yet say how: the
design sections are step 3, and they wait for a measurement and two decisions.

The same wish has been declined twice for want of a measurement: GitHub #714 ("design future
architecture for scalability") and GitHub #1098 ("background jobs using Celery and Redis"), both
closed on 2026-12-01. The first was told that no measurement tied a general slowdown to the
application server, and to reopen with a number; the second, that nothing measured asked for a
task queue. So this note's first step is that measurement, and its first decision is whether
the work is wanted at all.

## 1. How it works today

- **Long work is an asyncio task in an API worker.** An uploaded file's processing is launched
  with `asyncio.create_task(auto_process_sample_file(...))`
  (`api/controllers/sample/files/process/service.py`). Rematch, calibration apply and assignment
  runs are tasks of the same kind.
- **The limit is per worker.** `_auto_process_gate` is a semaphore of 3 in each worker, so a
  deployment processes up to three files times its worker count, on whichever workers took the
  requests.
- **Recovery runs when the server starts.** `app/startup.py` resets batches stuck in
  `processing`, assignment runs left `running` and files interrupted mid-processing, in the main
  process before any worker spawns. `db/admin/sample_file/reset_interrupted_processing.py` says
  of an interrupted file that nothing resumes the run afterwards.
- **Conversion is already elsewhere.** The `file_converter` service converts instrument files in
  a process of its own with a process pool. The shape exists.

## 2. What that costs

Read from the code and from filed issues. None of it was measured for this note; section 3's
first step does that.

- **A worker that dies strands its work.** The startup resets do not run when one worker is
  replaced. A batch whose rematch died stays `processing`, and a rematch refuses such a batch
  even when forced (GitHub #4244). Assignment runs have the same defect (GitHub #3626, open):
  only the startup reaper releases a run today. MAS-1275, in progress, adds a sweep that probes
  the run's Postgres advisory claim (`api/new/peak_assignments/admission.py`), and MAS-1751
  decides what a live run does when it loses its claim. Neither is on `develop` yet.
- **A restart fails what it cannot finish.** A graceful stop drains in-flight pipelines for up
  to 60 s (`AUTO_PROCESS_DRAIN_TIMEOUT_S` in `process/service.py`). What the drain does not
  finish, and everything in flight when the workers are killed, is marked failed at the next
  start for a person to process again.
- **CPU work shares the event loop with requests.** GitHub #3509 and #3468 are the two filed
  cases; MAS-1161 is the second one's record in Linear. MAS-947 measured it for assignment runs
  and took the worst of it out: after it, with five runs at once, no live read was slower than
  0.56 s (MAS-1161). That number belongs on the decision MAS-1820.
- **Connections are scarce.** The comment above `_DB_SEMAPHORE_PERMITS` in `db/__init__.py`
  explains that a signed-in request holds two pooled connections, so admission is
  `min(pool_size, max_overflow)`: three on production values. Several assignment runs on one
  worker exhaust the pool (GitHub #4164).
- **Some routes open a raw file themselves.** Conversion runs in the converter, but a few reads
  of instrument files happen in an API worker. As a matter of layering, a file from outside is
  better parsed in a process that serves no requests.

## 3. The plan

1. **Measure** (MAS-1839). Event-loop lag and a bystander request's latency while a file
   processes, a batch rematches, a large aggregation runs and a sample is assigned; what a
   killed worker and a restart leave behind; how many connections each holds. On an instance
   with production pool sizes, with one worker and with the shipped count. The numbers go into
   this note as a "Measured" section and onto the decision below.
2. **A batch left `processing` by a dead worker is released without a restart** (MAS-1840,
   GitHub #4244, after MAS-1275). It uses MAS-1275's claim and sweep once they are built, not
   a second mechanism. It stands alone: it is wanted whether or not a job model follows.
3. **Decide, then design** (MAS-1820, MAS-1821, then MAS-1843). If a job model is wanted, this
   note gains its design: what a job is, the claim and its lease, what a second run of a job
   must find, how progress reaches the browser from a process that serves no sockets, one
   deployment-wide limit, what a restart resumes, and the rollout.
4. **Auto-processing becomes the first job kind** (MAS-1849).
5. **Rematch and calibration apply, then assignment runs** (MAS-1862). Assignment runs go last:
   they already have run rows, a claim, a cancel and a reaper, and the assignment bench drives
   them through the API.
6. **One pooled connection per request** (MAS-1842). End the auth transaction once the user is
   loaded, so a request holds one connection and the admission semaphore can be re-derived or
   removed. It stands alone and waits for nothing above.
7. **Uploaded files are opened only in the job worker** (MAS-1863), with a structural test that
   fails when a module under `api/` imports a reader's file-opening entry point.

Steps 4 and 5 are stubs until step 3 rewrites their briefs.

## 4. Decisions for the owner

- **MAS-1820. Is a job model wanted, and when?** Blocked by the measurement. The options are:
  no, the sweeps are enough; yes, after 2.0; yes, before it. No recommendation until the numbers
  are in. If requests stall for seconds beside a processing file, the recommendation is "after
  2.0".
- **MAS-1821. Where jobs live and who drains them.** A table in Postgres claimed with
  `FOR UPDATE SKIP LOCKED` and a lease, or a library on the Redis already deployed; a new
  service from the backend image, or the file converter grown. The recommendation is a Postgres
  table, so a job's state commits with the rows it changes, and a new service, so the
  converter's sizing stays its own.

## 5. Related

- [`ingest_routing_and_splitting.md`](ingest_routing_and_splitting.md): what auto-processing
  does to a file, stage by stage.
- [`assignment_performance.md`](assignment_performance.md): where an assignment run spends its
  time, and the event-loop measurements.
- [`quality_gates.md`](quality_gates.md), step 2: splitting `_auto_process_sample_file` into its
  stages (MAS-1846), which a job per stage would build on.
